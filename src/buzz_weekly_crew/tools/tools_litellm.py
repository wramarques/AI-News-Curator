from buzz_weekly_crew.tools  import tools_chunks
import litellm
import re
import json
import os
import requests

# Timeout global pour les appels LLM locaux (Ollama) — évite les blocages infinis
_LITELLM_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "120"))

# ── Paramètres de filtrage par batch (configurables via .env) ─────────────────
# Taille minimale d'un paragraphe pour être considéré (filtrer nav/séparateurs)
_FILTER_MIN_PARA_CHARS = int(os.getenv("FILTER_MIN_PARA_CHARS", "50"))
# Taille max d'un chunk (accumulation de paragraphes) envoyé numéroté au batch
_FILTER_CHUNK_SIZE = int(os.getenv("FILTER_CHUNK_SIZE", "800"))
# Nombre max de chars de chunks par appel Ollama (batch filtering)
# Si 0 : calculé automatiquement depuis la fenêtre du modèle
_FILTER_BATCH_CHARS = int(os.getenv("FILTER_BATCH_CHARS", "0"))
# Ratio chars/token estimé pour convertir la fenêtre token → chars
_CHARS_PER_TOKEN = float(os.getenv("FILTER_CHARS_PER_TOKEN", "4.0"))
# Fraction de la fenêtre utilisée pour le contenu batch (reste = prompt + réponse)
_FILTER_WINDOW_FRACTION = float(os.getenv("FILTER_WINDOW_FRACTION", "0.15"))


# Cache des fenêtres de contexte par modèle (évite les appels répétés)
_model_context_cache: dict = {}


def get_model_context_window(model_name: str, base_url: str) -> int:
    """
    Récupère la taille de la fenêtre de contexte du modèle via l'API Ollama.

    Interroge GET {base_url}/api/show pour lire `model_info.*context_length`.
    En cas d'échec, retourne la valeur de LOCAL_MODEL_MAX_TOKEN ou 4096.

    Les résultats sont mis en cache pour éviter les appels répétés.
    """
    cache_key = (model_name, base_url)
    if cache_key in _model_context_cache:
        return _model_context_cache[cache_key]

    # Nettoyer le préfixe provider (ollama/gemma3:1b → gemma3:1b)
    clean_name = model_name
    for prefix in ("ollama/", "openai/", "anthropic/"):
        if clean_name.startswith(prefix):
            clean_name = clean_name[len(prefix):]
            break

    fallback = int(os.getenv("LOCAL_MODEL_MAX_TOKEN", "4096"))

    try:
        resp = requests.post(
            f"{base_url}/api/show",
            json={"name": clean_name},
            timeout=5,
        )
        resp.raise_for_status()
        model_info = resp.json().get("model_info", {})
        # La clé ressemble à "gemma3.context_length" ou "llama.context_length"
        for key, val in model_info.items():
            if "context_length" in key and isinstance(val, int):
                _model_context_cache[cache_key] = val
                return val
    except Exception as e:
        print(f"[⚠️] get_model_context_window({clean_name}): {e} — fallback {fallback}")

    _model_context_cache[cache_key] = fallback
    return fallback


def _build_chunks(paragraphs: list, min_para_chars: int, chunk_size: int) -> list:
    """
    Construit des chunks de taille ~chunk_size en accumulant des paragraphes.

    - Filtre les paragraphes < min_para_chars (nav, séparateurs, mots isolés)
    - Accumule jusqu'à chunk_size chars, puis ouvre un nouveau chunk
    """
    chunks = []
    current = []
    current_len = 0

    for p in paragraphs:
        if len(p) < min_para_chars:
            continue
        if current_len + len(p) > chunk_size and current:
            chunks.append(" ".join(current))
            current = []
            current_len = 0
        current.append(p)
        current_len += len(p)

    if current:
        chunks.append(" ".join(current))

    return chunks

def chat(system_prompt, prompt_text, model_name, model_window_size):
    # Defensive normalization: ensure model_name is a string and model_window_size is an int when possible
    if not isinstance(model_name, str):
        try:
            model_name = str(model_name)
            print(f"[⚠️] Normalized model_name to string: {model_name}")
        except Exception:
            print(f"[⚠️] Could not normalize model_name ({type(model_name)}) to string")

    if model_window_size is not None and not isinstance(model_window_size, int):
        try:
            model_window_size = int(model_window_size)
        except Exception:
            # keep as-is if conversion fails
            pass
    chunks = tools_chunks.split_text(prompt_text, model_window_size)

    results = []
    loop=0
    for chunk in chunks:

        #if (loop>0):
        #    system_prompt = system_prompt +f"""\nTo help you keep an overall understanding of the context and use the right tone and vocabulary, here is the paragraph of text previously treated (for context purpose) : {results[loop]}"""

        messages = [
                    { "content": system_prompt, "role": "system" },
                    { "content": chunk, "role": "user" }
                    ]

        response  = litellm.completion(model=model_name, messages=messages, request_timeout=_LITELLM_TIMEOUT)
        results.append(response['choices'][0]['message']['content'])
        loop = loop +1

    result = ' '.join(results)
    return result

def litellm_translate_text(text, model_name, model_window_size):
    # Defensive normalization
    if not isinstance(model_name, str):
        try:
            model_name = str(model_name)
            print(f"[⚠️] Normalized model_name to string: {model_name}")
        except Exception:
            print(f"[⚠️] Could not normalize model_name ({type(model_name)}) to string")

    if model_window_size is not None and not isinstance(model_window_size, int):
        try:
            model_window_size = int(model_window_size)
        except Exception:
            pass
    chunks = tools_chunks.split_text(text, model_window_size)

    translations = []
    loop=0
    for chunk in chunks:

        system_prompt = f"""You are a professional translator working on a text that needs to be translated into French. 
        Return only the French translation without other mention like 'Part of text to process:'  \n"""
        if (loop>0):
            system_prompt = system_prompt +"""\nTo help you keep an overall understanding of the context and use the right tone and vocabulary, here is the paragraph of text previously translated (for context purpose) : {translations[loop]}"""

        messages = [
                    { "content": system_prompt, "role": "system" },
                    { "content": "Part of text to process: "+ chunk,"role": "user" }
                    ]

        response  = litellm.completion(model=model_name, messages=messages, request_timeout=_LITELLM_TIMEOUT)
        translations.append(response['choices'][0]['message']['content'].replace("Part of text to process: ", ""))
        loop = loop +1

    result = ' '.join(translations)
    return result

def extract_main_topic(text: str, model_name :str, model_window_size: str, base_url: str) -> str:

    try:
        # Debug pour voir les valeurs reçues
        print(f"[🔍] extract_main_topic called with:")
        print(f"  - model_name: {model_name} (type: {type(model_name)})")
        print(f"  - model_window_size: {model_window_size} (type: {type(model_window_size)})")
        print(f"  - base_url: {base_url} (type: {type(base_url)})")
        
        # Defensive normalization: litellm expects a string model identifier
        if not isinstance(model_name, str):
            try:
                model_name = str(model_name)
                print(f"[⚠️] extract_main_topic: Normalized model_name to string: {model_name}")
            except Exception:
                print(f"[⚠️] extract_main_topic: Could not normalize model_name ({type(model_name)}) to string")

        # Ensure model_window_size is an int when provided
        if model_window_size is not None and not isinstance(model_window_size, int):
            try:
                model_window_size = int(model_window_size)
            except Exception:
                pass
        system_prompt ="""Tu es un expert en rédaction de contenu. \n
        Tu dois analyser le texte brut extrait d’un site web et déterminer le sujet principal de l’article. """
        
        prompt = f"""Tu es un assistant de traitement de texte web.

        Voici un texte brut extrait d’une page web (entre backticks) :

        `{text[:3000]}`

        Objectif : identifier le **sujet principal** du texte. Résume-le en **une seule ligne** (10 mots max), **sans introduction, sans justification, sans titre, sans balise**.

        ❌ Tu ne dois pas écrire de phrases comme "Sujet principal :", "Voici le sujet :", ou "Le thème est...".
        ✅ Tu dois répondre uniquement par le thème, comme par exemple :
        - Sensibilisation à la cybersécurité
        - Marketing sur TikTok
        - Règlementation IA en entreprise

        Si le texte est vide ou sans thème évident, réponds uniquement : "Inconnu"
        Ta réponse ne doit contenir que le thème.

        Réponse uniquement :"""

        messages = [
                { "content": system_prompt, "role": "system" },
                { "content": prompt, "role": "user" }
            ]

        response  = litellm.completion(
                model=model_name,
                messages= messages,
                base_url=base_url,
                request_timeout=_LITELLM_TIMEOUT
                )

        main_subject=response['choices'][0]['message']['content'].strip()

        return main_subject
    except Exception as e: 
        print(f"litellm extract_main_topic : An error occurred : {e}")
        return  ""

def filter_by_main_topic(paragraphs: list, topic: str, model_name: str, model_window_size: int, base_url: str) -> list:
    """
    Filtre les paragraphes pertinents pour un sujet donné via des appels Ollama batch.

    Algorithme :
    1. Filtrer les paragraphes trop courts (< FILTER_MIN_PARA_CHARS)
    2. Accumuler en chunks de ~FILTER_CHUNK_SIZE chars
    3. Grouper les chunks en batches dont la taille totale <= batch_chars
    4. Par batch : 1 seul appel Ollama avec liste numérotée → parse les indices retenus
    5. Retourner les chunks pertinents concaténés

    Réduit de N appels (1/paragraphe) à ~N/K appels (1/batch de K chunks).
    """
    try:
        # Normalisation model_name
        if not isinstance(model_name, str):
            model_name = str(model_name)

        # Détermination de la taille de batch
        if _FILTER_BATCH_CHARS > 0:
            batch_chars = _FILTER_BATCH_CHARS
        else:
            # Récupération automatique de la fenêtre du modèle
            context_tokens = get_model_context_window(model_name, base_url)
            context_chars = int(context_tokens * _CHARS_PER_TOKEN)
            batch_chars = int(context_chars * _FILTER_WINDOW_FRACTION)
            batch_chars = max(2000, min(batch_chars, 8000))  # bornes de sécurité

        print(f"[🔍] filter_by_main_topic: {len(paragraphs)} paragraphes | chunk={_FILTER_CHUNK_SIZE} | batch={batch_chars} chars")

        # Étape 1+2 : nettoyage + chunking
        chunks = _build_chunks(paragraphs, _FILTER_MIN_PARA_CHARS, _FILTER_CHUNK_SIZE)
        if not chunks:
            print("[⚠️] filter_by_main_topic: aucun chunk après nettoyage, retour paragraphes originaux")
            return paragraphs

        print(f"[📦] {len(paragraphs)} paragraphes → {len(chunks)} chunks (filtre <{_FILTER_MIN_PARA_CHARS} chars, groupe ~{_FILTER_CHUNK_SIZE} chars)")

        # Étape 3 : regroupement en batches
        batches = []
        current_batch = []
        current_batch_len = 0
        for i, chunk in enumerate(chunks):
            if current_batch and current_batch_len + len(chunk) > batch_chars:
                batches.append(current_batch)
                current_batch = []
                current_batch_len = 0
            current_batch.append((i, chunk))
            current_batch_len += len(chunk)
        if current_batch:
            batches.append(current_batch)

        print(f"[🚀] {len(chunks)} chunks → {len(batches)} appels Ollama (batch filtering)")

        system_prompt = (
            "Tu es un assistant de filtrage de contenu web. "
            "Tu identifies quels passages sont pertinents pour un sujet donné."
        )

        relevant_chunks = []

        # Étape 4 : un appel Ollama par batch
        for batch_idx, batch in enumerate(batches):
            numbered = "\n\n".join(
                f"[{local_i + 1}] {chunk}" for local_i, (_, chunk) in enumerate(batch)
            )
            prompt = (
                f"Sujet : \"{topic}\"\n\n"
                f"Voici {len(batch)} passages numerotes extraits d’un article web :\n\n"
                f"{numbered}\n\n"
                "Indique UNIQUEMENT les numeros des passages qui parlent du sujet, "
                "separes par des virgules.\n"
                "Si aucun passage n’est pertinent, reponds : AUCUN\n"
                "Reponds uniquement avec les numeros (ex: 1, 3, 5) ou AUCUN."
            )

            try:
                response = litellm.completion(
                    model=model_name,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": prompt},
                    ],
                    base_url=base_url,
                    request_timeout=_LITELLM_TIMEOUT,
                )
                answer = response["choices"][0]["message"]["content"].strip().upper()

                if "AUCUN" in answer:
                    print(f"[batch {batch_idx+1}/{len(batches)}] → 0 chunks retenus")
                    continue

                # Parser les indices (1-based locaux dans le batch)
                indices = {int(n) for n in re.findall(r"\d+", answer) if 1 <= int(n) <= len(batch)}
                selected = [batch[i - 1][1] for i in sorted(indices)]
                relevant_chunks.extend(selected)
                print(f"[batch {batch_idx+1}/{len(batches)}] → {len(selected)}/{len(batch)} chunks retenus")

            except Exception as e:
                print(f"[⚠️] filter_by_main_topic batch {batch_idx+1} erreur: {e} — batch conservé intégralement")
                relevant_chunks.extend(chunk for _, chunk in batch)

        print(f"[✅] Filtrage terminé: {len(relevant_chunks)}/{len(chunks)} chunks retenus")
        return relevant_chunks if relevant_chunks else chunks

    except Exception as e:
        print(f"litellm filter_by_main_topic: erreur globale: {e}")
        return paragraphs

def litellm_summarize_text(text, model_name, model_window_size, base_url, nb_phrases :str ="5 à 10"):

    result = ' '
    try:

        # Defensive normalization
        if not isinstance(model_name, str):
            try:
                model_name = str(model_name)
                print(f"[⚠️] litellm_summarize_text: Normalized model_name to string: {model_name}")
            except Exception:
                print(f"[⚠️] litellm_summarize_text: Could not normalize model_name ({type(model_name)}) to string")

        model_window_size=2048

        chunks = tools_chunks.split_text(text, model_window_size)

        summaries = []
        loop=0
        response_summarized =""

        for chunk in chunks:
            cantResponde= f"I can't summarize this text"

            system_prompt = f"""Tu es un journaliste professionnel, expert en rédaction de résumés.

            Tu dois travailler à partir d’un texte brut extrait d’un site web. Résume uniquement le **contenu principal de l’article**, en **{nb_phrases} phrases** et uniquement en français.

            Supprime les éléments non pertinents comme les menus de navigation, les titres de rubriques, les balises HTML ou les mots isolés.
            Supprime aussi les contenus hors sujet, les phrases d’introduction et de conclusion, ainsi que les éléments de mise en forme comme les listes à puces ou numérotées.

            ⚠️ Ne donne **aucune explication**, **aucun raisonnement**, **aucune balise comme <think>**. Ne réfléchis pas à voix haute. Donne uniquement la réponse finale, sans étapes intermédiaires.

            Si tu ne peux pas résumer le texte, réponds uniquement : '{cantResponde}'

            Réponds uniquement selon ce format :

            Summary: résumé en français ici ou {cantResponde}
            """

            system_prompt = f"""
            Tu es un journaliste professionnel, expert en rédaction de résumés.

            Tu dois travailler à partir d’un texte brut extrait d’un site web. Résume uniquement le **contenu principal de l’article**, en **5 à 10 phrases maximum** en français.

            Ignore tous les éléments non pertinents comme :
            - Les menus, entêtes ou pieds de page
            - Les titres de rubriques ou de blocs liés (autres articles, suggestions, pub, RGPD)
            - Les balises HTML ou formats typographiques
            - Les phrases d’introduction génériques ou de conclusion
            - Le contenu hors sujet

            ❌ **Ne résume pas les articles de rebond ou contenus adjacents.**

            
            ⚠️ Ne donne **aucune explication**, **aucun raisonnement**, **aucune balise ou note interne**.
            Donne uniquement le résumé, sans étapes intermédiaires et uniquement en langue Française.

            Si tu ne peux pas résumer le texte (contenu vide, ou inutilisable), réponds uniquement : '{cantResponde}'

            Réponds uniquement selon ce format :

            Summary: résumé ici ou {cantResponde}

            Ex: Solving WordPress Security: What If We Just Didn't Trust Admins
            Summary: Sécurité WordPress : et si nous ne faisions pas confiance aux administrateurs
            """

            if (loop>0):
                system_prompt = system_prompt +"""\nTo help you keep an overall understanding of the context and use the right tone and vocabulary, here is the paragraph of text previously translated (for context purpose) : {translations[loop]}"""

            messages = [
                        { "content": system_prompt, "role": "system" },
                        { "content": chunk, "role": "user" }
                        ]

            response  = litellm.completion(
                    model=model_name,
                    messages=messages,
                    base_url=base_url,
                    request_timeout=_LITELLM_TIMEOUT
                    )

            response_summarized=response['choices'][0]['message']['content'].replace("Part of text to process: ", "")
            response_summarized=response_summarized.replace(f"{cantResponde}","").replace("Summary:","")

            if(len(response_summarized))>0:
                summaries.append(response_summarized)

            loop = loop +1

        summariesStr = ' '.join(summaries)

        # Translate the summarized text if it's not empty and if needed
        if(len(summariesStr))>0:

            # Test if the text is in French or English, just on a chunk of 10 words
            response_summarized_chunk= summariesStr.split(" ")
            if(len(response_summarized_chunk) >20):
                response_summarized_chunk=response_summarized_chunk[:20]
                response_summarized_chunk_txt=  ' '.join(response_summarized_chunk)
            else:
                response_summarized_chunk_txt=  response_summarized

            #system_prompt = f"""You are a language detection expert. Your task is to analyze the provided text and determine whether it is written in French or English. Your response must be exactly one of these two words, without any additional commentary: "FRENCH" or "ENGLISH". Use lexical, grammatical, and syntactical cues in the text to make your decision."""
            system_prompt="You are a language detection expert."
            user_prompt = f""" Your task is to analyze the provided text delimited by 3 backticks and determine whether it is written in French or English. \n
            Your response must be exactly one of these two words, without any additional commentary: FRENCH or ENGLISH \n

                        Please find below two examples :
            Input: "Cet article parle de AWS" 
            Response: FRENCH
            
            Input: "This article is about AWS" 
            Response : ENGLISH
            
            If you have are not confident in your result, return ENGLISH

            Use lexical, grammatical, and syntactical cues in the text to make your decision:  ```{response_summarized_chunk_txt}``` """

            messages = [
                        { "content": system_prompt, "role": "system" },
                        { "content": user_prompt, "role": "user" }
                        ]

            response  = litellm.completion(
                    model=model_name,
                    messages=messages,
                    base_url=base_url,
                    request_timeout=_LITELLM_TIMEOUT
                    )

            response_check_lanugage=response['choices'][0]['message']['content']
            if( not ("FRENCH" in response_check_lanugage)):     
                cantResponde="I can't translate this text"
                system_prompt = f"""You are a professional translator. \n
                Translate the provided text in French businness style and keep it relevant. \n
                Response only with translated text without other mention.
                If you can't translate content only return {cantResponde}
                   """
                messages = [
                            { "content": system_prompt, "role": "system" },
                            { "content": summariesStr, "role": "user" }
                            ]

                response  = litellm.completion(
                        model=model_name,
                        messages=messages,
                        base_url=base_url,
                        request_timeout=_LITELLM_TIMEOUT
                        )

                summariesStr=response['choices'][0]['message']['content'].replace(f"{cantResponde}","")

    except Exception as e: 
        print(f"litellm_summarize_text : An error occurred while summarizing the text: {e}")
        return  ""  

    return summariesStr

def clean_llm_json_response(text: str) -> str:
    # Supprime les balises ```json et ```
    text = re.sub(r"```json|```", "", text).strip()
    # Remplace les espaces non valides
    text = text.replace('\xa0', ' ').replace('\u202f', ' ').replace('\u2009', ' ')
    return text


def score_url_relevance(url: str, title:str, description:str, query: str, model_name :str, base_url: str, persona_target: str) -> dict:
    """
    Évalue la pertinence entre une URL et une requête utilisateur.
    Retourne un score sur 10 et une justification, au format dict.
    """

    prompt = f"""
Tu es un expert éditorial B2B dans le secteur des technologies de l'information.

Tu dois classer un article en fonction de sa pertinence pour un décideur IT en entreprise (DSI, architecte cloud, responsable infra, etc.).

### Public cible :
Responsable informatique, DSI, architecte cloud, chef de projet IT ou administrateur systèmes et réseaux. Ce persona lit Silicon.fr pour se tenir informé des tendances technologiques, réglementaires, ou opérationnelles. Il attend des contenus concrets, documentés, et utiles pour prendre des décisions.

### Choix possibles :
[A] Pertinent IT — sujet directement lié à un enjeu ou une solution IT utile à un décideur B2B.

[B] Faiblement IT — le sujet touche un acteur tech ou un mot-clé IT, mais sans contenu réellement utile au décideur.

[C] Générique ou stratégie — tendance vague, innovation générale, partenariat, mais pas IT métier.

[D] Grand public ou hors-sujet — lifestyle, people, RH, culture, mode, bourse, santé, etc.

[E] Impossible à déterminer avec les éléments fournis.

### Format de réponse :
Réponds uniquement avec la lettre correspondante (A, B, C, D ou E), sans aucun commentaire.

---

Exemple 1 :
Titre : "L'IA se répand dans les missions confiées aux freelances IT"
Description : "De plus en plus d’entreprises font appel à des freelances spécialisés IA pour des projets IT"
Requête : "tendances IT"
Réponse : A

---

Exemple 2 :
Titre : "Ce collier porté par Kate Middleton est la tendance à ne pas louper cet été"
Description : "Ce bijou repéré sur la duchesse de Cambridge est l’accessoire mode de l’été 2025"
Requête : "tendances IT"
Réponse : D

---

Exemple 3 :
Titre : "Bouygues s’allie à Polytechnique pour repérer les tendances de demain"
Description : "Le groupe de BTP, de télécoms et de télévision va signer un partenariat avec l’établissement..."
Requête : "tendances IT"
Réponse : C

---

Exemple 4 :
Titre : "Voici le prénom le plus recherché sur Google en 2025"
Description : "Voici l’appellation la plus cherchée sur Google en 2025 selon les données disponibles."
Requête : "tendances IT"
Réponse : D

---

Maintenant, classe ce cas :

Titre : {title}
Description : {description}
Requête : {query}
Réponse :
""".strip()

    response = litellm.completion(
        model=model_name,
        messages=[{"role": "user", "content": prompt}],
        base_url=base_url,
        request_timeout=_LITELLM_TIMEOUT
    )

    content = response["choices"][0]["message"]["content"]

    # 🔧 Nettoyage pour enlever les ```json ... ```
    result = clean_llm_json_response(content)

    return result

