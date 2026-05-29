# pip install sentence-transformers scikit-learn pandas joblib

#Voici un script Python complet qui :
#Lit un fichier CSV avec des colonnes query, title, description, label.
#Transforme les label numériques (0–10) en classes : hors_sujet, moyen, pertinent.
#Génère des embeddings avec sentence-transformers.
#Entraîne un classifieur (Random Forest) et le sauvegarde avec le modèle d'embedding.
#Fournit une fonction predict_class(...) pour charger et utiliser le modèle facilement.
#Tu peux modifier le chemin du fichier CSV (DATA_PATH) et du modèle (MODEL_PATH) selon ton environnement.

#Dans le fichier CSV généré (articles_dataset.csv), la colonne label attend une valeur numérique comprise entre 0 et 10, qui sert de score de pertinence pour l’article vis-à-vis de la requête (query).
#
#🎯 À quoi correspond ce score ?
#Valeur	Signification	Classe attribuée ensuite
#   0–3	Hors sujet	hors_sujet
#   4–6	Moyennement pertinent	moyen
#   7–10	Pertinent pour un décideur IT	pertinent

import csv
import os
import re
import unicodedata
import pandas as pd
import joblib
import json
from termcolor import colored

from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import classification_report
from sentence_transformers import SentenceTransformer

from buzz_weekly_crew.models import ArticleFeed
from buzz_weekly_crew.enum import RelevanceClass
from buzz_weekly_crew.tools import tools_article_item

# === LABEL MAPPING ===
def map_label_to_class(score: int) -> RelevanceClass:
    if score >= 7:
        return RelevanceClass.PERTINENT
    elif score >= 4:
        return RelevanceClass.MOYEN
    else:
        return RelevanceClass.HORS_SUJET

# === NETTOYAGE NOM DE FICHIER ===
import hashlib
import unicodedata
import re

embedder_global = None
embedding_model = None

def init_embedder(model_name="all-MiniLM-L6-v2"):
    global embedder_global, embedder_model_name
    if embedder_global is None or embedder_model_name != model_name:
        embedder_global = SentenceTransformer(model_name)
        embedder_model_name = model_name

def safe_filename(text: str, max_length: int = 80) -> str:
    # Normalisation unicode → ASCII
    text_ascii = unicodedata.normalize('NFKD', text).encode('ASCII', 'ignore').decode('ASCII')
    # Nettoyage
    text_clean = re.sub(r'[^\w\-_]+', '_', text_ascii.strip().lower())
    # Hash court pour garantir unicité
    hash_suffix = hashlib.md5(text_clean.encode('utf-8')).hexdigest()[:8]

    # Tronquer si trop long
    if len(text_clean) > max_length - 9:  # 9 = 1 séparateur + 8 caractères de hash
        text_clean = text_clean[:max_length - 9]

    return f"{text_clean}_{hash_suffix}"

# === MODEL TRAINING FUNCTION PER QUERY ===
def train_models_by_query(model_dir: str, embedding_model="all-MiniLM-L6-v2") -> str:

    os.makedirs(model_dir, exist_ok=True)

    global embedder_global, embedder_model_name
    init_embedder()

    # Vérifie si l'embedder global correspond au modèle demandé
    if embedder_global is None or embedder_model_name != embedding_model:
        print(f"[⚠️ ] Rechargement de l'embedder avec le modèle {embedding_model}")
        embedder_global = SentenceTransformer(embedding_model)
        
    result_log = []

    all_files = [f for f in os.listdir(model_dir) if f.endswith("_dataset.csv")]

    for file in all_files:
        print(f" Processing file  : {file}")

        query_name = file.replace("_dataset.csv", "")
        file_path = os.path.join(model_dir, file)
        df = pd.read_csv(file_path)

        if df.shape[0] < 2:
            print(f"⚠️ Trop peu de données pour entraîner : {file}")
            result_log.append(f"⚠️ Trop peu de données pour entraîner : {file}")
            continue

        df["class"] = df["label"].apply(map_label_to_class)
        df["full_text"] = df.apply(lambda row: f"[QUERY] {row['query']} [TITLE] {row['title']} [DESC] {row['description']}", axis=1)

        X = embedder_global.encode(df["full_text"].tolist(), show_progress_bar=False)
        y = df["class"]

        try:
            # Shuffle = True, indispensable car on tri le fichier par label pour plus de lisibilité
            # Ainsi, même si le CSV est trié pour la lisibilité humaine, le modèle apprend sur un échantillon équilibré.
            # Stratifier par classe - stratify=y → Cela garantit que toutes les classes sont présentes dans les deux ensembles (utile quand tu as peu d'exemples).
            X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42, shuffle=True)
        except ValueError:
            result_log.append(f"❌ Erreur split (échantillon trop petit) pour : {file}")
            print(f"❌ Erreur split (échantillon trop petit) pour : {file}")
            continue

        clf = RandomForestClassifier(n_estimators=100, random_state=42)

        #print(df["label"].value_counts())

        clf.fit(X_train, y_train)

        model_file = os.path.join(model_dir, f"{query_name}_model.pkl")

        # On ne sauvegarde aussi l'embedding model dans le fichier
        #joblib.dump((clf, embedder), model_path)

        joblib.dump(clf, model_file, compress=3)
        y_pred = clf.predict(X_test)
        report = classification_report(y_test, y_pred, output_dict=False)
        result_log.append(f"✅ Modèle entraîné : {file} → {model_file}\n{report}")

    return "\n\n".join(result_log)

# === PREDICTION FUNCTION ===
# Le modèle d'embedding peut être incorporé au fichier → Taille explose : 89Mo par fichier.
# On le sépare et on gère la coresspondance de modele à l'entrainement et au prédict

def predict_class(query: str, title: str, description: str, model_dir: str = "", embedding_model="all-MiniLM-L6-v2") -> RelevanceClass:

    global embedder_global, embedder_model_name
    init_embedder()
    # Vérifie si l'embedder global correspond au modèle demandé
    if embedder_global is None or embedder_model_name != embedding_model:
        print(f"[⚠️\u00A0] Rechargement de l'embedder avec le modèle {embedding_model}")
        embedder_global = SentenceTransformer(embedding_model)    

    print(f"___________________________________________") 
    query_name = safe_filename(query)
    model_path = os.path.join(model_dir, f"{query_name}_model.pkl")

    if not os.path.exists(model_path):
        #raise FileNotFoundError(f"Modèle spécifique à la query '{query}' non trouvé : {model_file}")
        print(f"[⚠️\u00A0] Modèle spécifique à la query '{query}' non trouvé : {model_path}. Alimenter le fichier d'exemples → retour en Inconnu")
        return RelevanceClass.INCONNU

    print(f"[⚠️\u00A0] Chargement du modèle spécifique à la query '{query}' - model_path: {model_path}")

    clf = joblib.load(model_path)

    text = f"[QUERY] {query} [TITLE] {title} [DESC] {description}"
    print(f"\nQuery : {text},\n")

    embedding = embedder_global.encode([text])
    prediction = clf.predict(embedding)[0]

    color="green"
    if(RelevanceClass(prediction) != RelevanceClass.PERTINENT ):
        color="red"
    print(colored(f"[📊\u00A0] Résulat pour la query : {query} → {RelevanceClass(prediction)}\n", color=color))

    return RelevanceClass(prediction)

def normalize_text_merge(text: str) -> str:
    if not isinstance(text, str):
        return ""
    text = unicodedata.normalize('NFKD', text).encode('ASCII', 'ignore').decode('ASCII')
    #text = text.lower()
    text = re.sub(r'\s+', ' ', text)  # espaces multiples → un seul espace
    return text.strip()

import unicodedata

def normalize_text(text) -> str:
    return unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii").strip().lower().replace("\n", " ").replace("\r", " ").replace("  ", " ")

def remove_existing_hash_rows(sub_df, existing_df):
    key_cols = ["hash"]

    merged = sub_df.merge(
        existing_df[key_cols].drop_duplicates(),
        on=key_cols,
        how="left",
        indicator=True
    )

    remaining_rows=merged[merged["_merge"] == "left_only"].drop(columns=["_merge"])
    return remaining_rows

def is_subset_hash(sub_df, existing_df):
    key_cols = ["hash"]

    merged = sub_df.merge(
        existing_df[key_cols].drop_duplicates(),
        on=key_cols,
        how="left",
        indicator=True
    )

    # Toutes les lignes sont-elles trouvées ?
    return merged["_merge"].eq("both").all()

def remove_existing_rows(sub_df, existing_df):
    key_cols = ["query", "title", "description"]

    # Text normalization
    for col in key_cols:
        sub_df[col] = sub_df[col].apply(normalize_text_merge)
        existing_df[col] = existing_df[col].apply(normalize_text_merge)

    merged = sub_df.merge(
        existing_df[key_cols].drop_duplicates(),
        on=key_cols,
        how="left",
        indicator=True
    )

    return merged[merged["_merge"] == "left_only"].drop(columns=["_merge"])

def generate_row(article : ArticleFeed=None, label_value: int =-1):

    if( label_value!=-1):
        row = {
            "label": label_value,
            "query": normalize_text_merge(article.source_query).strip(),
            "title": normalize_text_merge(article.title),
            "description": normalize_text_merge(article.description),
            "hash": article.hash
        }
    else:

        row = {
            "query": normalize_text_merge(article.source_query).strip(),
            "title": normalize_text_merge(article.title),
            "description": normalize_text_merge(article.description),
            "hash": article.hash
        }

    return row

def existe_row_in_data(cache_classifier_dir :str ="", article : ArticleFeed=None) -> bool:

    rows_to_add=0
    relevanceClass = RelevanceClass.HORS_SUJET 

    try:
        row = generate_row(article=article)

        rows=[]
        rows.append(row)

        sub_df = pd.DataFrame(rows)

        filename = f"{safe_filename(article.source_query.strip())}_dataset.csv"
        print(colored(f"[🔍\u00A0] Check in file {filename} ","yellow"))        

        file_path = os.path.join(cache_classifier_dir, filename)

        if os.path.exists(file_path):
            existing_df = pd.read_csv(file_path)

            sub_df_filtered = remove_existing_hash_rows(sub_df, existing_df)
            rows_to_add=len(sub_df_filtered)

            if(rows_to_add>0):
                print(colored(f"[❓\u00A0] Row do not exist in data {filename}, can add it ","red"))        
            else:
                print(colored(f"[🔍\u00A0] Row exist in data {filename}","green"))
                # Récupération du 1er élément de match
                for i, row in sub_df.iterrows():
                    hash_value = row["hash"]
                    match = existing_df.loc[existing_df["hash"] == hash_value].head(1)
                    if not match.empty:
                        existing_row = match.iloc[0]
                        print(f"✔️ Match trouvé : {existing_row['query']} - {existing_row['title']}  ")

                #existing_row=  existing_df.loc[existing_df["hash"] == sub_df["hash"] ].head(1)
                # Convertion du np.int64 en int natif pour la valeur de label
                relevanceClass = map_label_to_class(int(existing_row['label']))
        else:
            rows_to_add =1
            print(colored(f"[❓\u00A0] File {file_path} do not exist - row can be added ","green"))        
    except Exception as e:
        print(f"⚠️ Erreur  : {e}")
        
    return rows_to_add, relevanceClass

def add_user_moderation(cache_article_item:str="", cache_classifier_dir: str="", article_hash:str="", add_or_exclude: str='1'):
    article= tools_article_item.load_article_item_from_hash(cache_dir=cache_article_item, article_hash=article_hash)
    add_data(
            cache_classifier_dir=cache_classifier_dir,
             article=article,
             interactive_mode= False,
             add_or_exclude=add_or_exclude
             )

def add_data(cache_classifier_dir: str ="", article : ArticleFeed=None, interactive_mode : bool =True, add_or_exclude: str ='1') -> RelevanceClass:

    print(colored(f" ____________________ ","yellow"))
    print(colored(f" - add_data ","yellow"))
    print(colored(f" - interactive_mode = {interactive_mode} ","yellow"))
    print(colored(f" - Query: {article.source_query} ","yellow"))
    print(colored(f" ~~~~~~~~~~~~~~~~~~~~","yellow"))
    print(colored(f" - Title: {article.title} ","yellow"))    
    print(colored(f" - Description: {article.description} ","yellow"))        
    print(colored(f" - Url: {article.link} ","yellow"))        
    print(colored(f" ~~~~~~~~~~~~~~~~~~~~","yellow"))

    add_new=False
    ret= RelevanceClass.HORS_SUJET

    try:
        rows_to_add, ret = existe_row_in_data(cache_classifier_dir=cache_classifier_dir, article=article)
        if (rows_to_add==0):
                print(colored(f" - Bypass, Url: {article.link} already in file ","green"))        
        else:
            ret= RelevanceClass.HORS_SUJET

            # Mode interactif ou valeur récupérée dans le paramètre
            if interactive_mode:
                add_or_exclude = input("Add (1) or exclude (0) ? ")

            label_value=11
            if (add_or_exclude=='1'):
                label_value =10
                ret = RelevanceClass.PERTINENT
                print(colored(f" - add row as PERTINENT ","green"))

            elif (add_or_exclude=='0'):
                label_value =0
                ret = RelevanceClass.HORS_SUJET
                print(colored(f" - add row as  HORS_SUJET ","red"))         
            else:   
                label_value=11
                ret = RelevanceClass.INCONNU
                print(colored(f" - add row as INCONNU ","yellow"))         

            row = generate_row(article=article, label_value=label_value)
            rows=[]
            rows.append(row)

            sub_df = pd.DataFrame(rows)
            filename = f"{safe_filename(article.source_query.strip())}_dataset.csv"
            file_path = os.path.join(cache_classifier_dir, filename)

            if os.path.exists(file_path):
                print(f"[⏫\u00A0] Load file for adding row {file_path}")

                existing_df = pd.read_csv(file_path)

                sub_df_filtered = remove_existing_hash_rows(sub_df, existing_df)
                print(f"[➕\u00A0] Row added : {len(sub_df_filtered)}")
                if(len(sub_df_filtered)>0):
                    add_new=True        
                merged_df = pd.concat([existing_df, sub_df_filtered], ignore_index=True)
            else:
                print(f"[⭐️\u00A0] File is empty → initialize for {file_path}")
                merged_df = sub_df

            merged_df = merged_df.sort_values(by="label", ascending=True)
            merged_df.to_csv(file_path, index=False, quoting=csv.QUOTE_ALL)
            print(f"✅ Total {len(merged_df)} rows saved for: '{article.source_query}' in file → {filename}")

    except Exception as e:
        print(f"⚠️ Erreur  : {e}")

    return ret, add_new

# === EXTRACTION DES DONNÉES DEPUIS LES FICHIERS JSON ===
def extract_data_from_cache(cache_source_dir: str = "" , cache_classifier_dir :str =""):
    if not os.path.exists(cache_source_dir):
        print(f"[❌\u00A0] Le répertoire {cache_source_dir} n'existe pas.")
        return
    if not os.path.exists(cache_classifier_dir):
        print(f"[❌\u00A0] Répertoire {cache_classifier_dir} inexistant → création.")
        os.makedirs(cache_classifier_dir, exist_ok=True)

    all_data = []
    query_groups = {}

    for filename in os.listdir(cache_source_dir):
        if not filename.endswith(".json"):
            continue
        filepath = os.path.join(cache_source_dir, filename)
        with open(filepath, "r", encoding="utf-8") as f:
            try:
                raw_json = json.load(f)
                article = ArticleFeed(**raw_json)
                if article.source_name != "bingsearch":
                    continue
                row = {
                    "label": 11,
                    "query": normalize_text_merge(article.source_query).strip(),
                    "title": normalize_text_merge(article.title),
                    "description": normalize_text_merge(article.description)
                }

                # Vérification si la ligne existe déjà dans all_data
                if not any(
                    row["title"] == existing_row["title"] and
                    row["description"] == existing_row["description"]
                    for existing_row in all_data
                ):
                    # Si la ligne n'existe pas, on l'ajoute à all_data
                    all_data.append(row)
                    query_groups.setdefault(normalize_text_merge(row["query"]).strip(), []).append(row)

            except Exception as e:
                print(f"Erreur lecture {filename} : {e}")

    if not all_data:
        print("⚠️ Aucun article extrait.")
        return

    # === Fichier global trié ===
    global_df = pd.DataFrame(all_data)
    global_df = global_df.sort_values(by="query")
    file_path_global = os.path.join(cache_classifier_dir, "articles_all.csv")
    global_df.to_csv(file_path_global, index=False, quoting=csv.QUOTE_ALL)
    print(f"✅ Fichier global : {len(global_df)} articles enregistrés dans {file_path_global}")

    # === Fichier par requête ===
    for query, rows in query_groups.items():
        sub_df = pd.DataFrame(rows)
        filename = f"{safe_filename(query.strip())}_dataset.csv"
        file_path = os.path.join(cache_classifier_dir, filename)

        if os.path.exists(file_path):
            existing_df = pd.read_csv(file_path)

            sub_df_filtered = remove_existing_hash_rows(sub_df, existing_df)
            print(f"Lignes ajoutées : {len(sub_df_filtered)}")        
            merged_df = pd.concat([existing_df, sub_df_filtered], ignore_index=True)
        else:
            merged_df = sub_df

        merged_df = merged_df.sort_values(by="label", ascending=True)
        merged_df.to_csv(file_path, index=False, quoting=csv.QUOTE_ALL)
        print(f"✅ {len(merged_df)} lignes enregistrées pour '{query}' → {filename}")