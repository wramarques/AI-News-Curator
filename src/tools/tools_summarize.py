#!/usr/bin/env python3
"""
Outils de traitement intelligent et de résumé de contenu.
Centralise toutes les fonctions de summarisation et d'optimisation de contenu.
"""

import time
import os
from typing import Optional, Dict, Any
from buzz_weekly_crew.tools import tools_litellm
from tools.logging_utils import (
    create_hash_logger, log_preprocessing_start, log_preprocessing_decision,
    log_preprocessing_result, log_preprocessing_error
)


def get_size_thresholds() -> Dict[str, int]:
    """
    Récupère les seuils de taille depuis les variables d'environnement.
    
    Returns:
        Dict avec les seuils pour title, description, content
    """
    return {
        "title_threshold": int(os.getenv("TITLE_SIZE_THRESHOLD", "500")),
        "description_threshold": int(os.getenv("DESCRIPTION_SIZE_THRESHOLD", "1000")), 
        "content_threshold": int(os.getenv("CONTENT_SIZE_THRESHOLD", "3000")),
        "fallback_threshold": int(os.getenv("FALLBACK_SIZE_THRESHOLD", "5000"))
    }


def get_target_sizes() -> Dict[str, int]:
    """
    Récupère les tailles cibles après traitement depuis les variables d'environnement.
    
    Returns:
        Dict avec les tailles cibles pour title, description, content
    """
    return {
        "title_target": int(os.getenv("TITLE_TARGET_SIZE", "150")),
        "description_target": int(os.getenv("DESCRIPTION_TARGET_SIZE", "800")),
        "content_target": int(os.getenv("CONTENT_TARGET_SIZE", "1500"))
    }


def print_current_configuration():
    """
    Affiche la configuration actuelle des seuils et tailles cibles.
    Utile pour debug et validation.
    """
    thresholds = get_size_thresholds()
    targets = get_target_sizes()
    
    print("🔧 Configuration actuelle du prétraitement:")
    print("   📐 Seuils de déclenchement:")
    print(f"      • Titre: {thresholds['title_threshold']} chars")
    print(f"      • Description: {thresholds['description_threshold']} chars") 
    print(f"      • Contenu: {thresholds['content_threshold']} chars")
    print(f"      • Fallback: {thresholds['fallback_threshold']} chars")
    print("   🎯 Tailles cibles:")
    print(f"      • Titre: {targets['title_target']} chars")
    print(f"      • Description: {targets['description_target']} chars")
    print(f"      • Contenu: {targets['content_target']} chars")


def get_default_model_from_env() -> str:
    """
    Récupère le modèle par défaut depuis les variables d'environnement.
    
    Returns:
        Nom du modèle sans préfixe provider
    """
    # Essayer d'abord LOCAL_MODEL_NAME
    local_model = os.getenv("LOCAL_MODEL_NAME", "")
    if local_model:
        # Retirer le préfixe ollama/ si présent
        if local_model.startswith("ollama/"):
            return local_model.replace("ollama/", "")
        return local_model
    
    # Fallback sur MODEL si LOCAL_MODEL_NAME n'existe pas
    model = os.getenv("MODEL", "")
    if model:
        if model.startswith("ollama/"):
            return model.replace("ollama/", "")
        return model
    
    # Dernier fallback
    return "gemma3:1b"


def get_model_config(model_name: str, model_window_size: int, base_url: str) -> Dict[str, Any]:
    """
    Retourne la configuration optimale pour un modèle donné.
    Utilise des seuils fixes configurables via .env plutôt que basés sur la fenêtre du modèle,
    car on traite plusieurs contenus simultanément et la fenêtre du modèle serait trop grande.
    
    Args:
        model_name: Nom du modèle (ex: "llama3.2:3b")
        model_window_size: Taille de fenêtre du modèle
        base_url: URL de base de l'API
        
    Returns:
        Dictionnaire avec la configuration optimale
    """
    # Seuils configurables via .env avec valeurs par défaut raisonnables
    max_content_for_intelligent = int(os.getenv("MAX_CONTENT_FOR_INTELLIGENT", "5000"))  # 5ko par défaut
    max_summary_length = int(os.getenv("MAX_SUMMARY_LENGTH", "1000"))  # 1ko par défaut
    
    # Normalisation du nom du modèle pour LiteLLM
    normalized_model_name = model_name
    if model_name and not model_name.startswith(('ollama/', 'openai/', 'anthropic/', 'gpt-')):
        # Si le modèle n'a pas de préfixe provider et que base_url contient ollama
        if base_url and 'ollama' in base_url.lower():
            normalized_model_name = f"ollama/{model_name}"
        elif model_name.startswith('llama') or model_name.startswith('gemma'):
            normalized_model_name = f"ollama/{model_name}"
    
    config = {
        "model_name": normalized_model_name,
        "original_model_name": model_name,  # Garder l'original pour logs
        "model_window_size": model_window_size,
        "base_url": base_url,
        "max_summary_length": max_summary_length,
        "max_content_for_intelligent": max_content_for_intelligent,
    }
    
    # Ajustements spécifiques selon le modèle (optionnel, respecte les limites .env)
    if "3b" in model_name.lower():
        config["max_summary_length"] = min(800, config["max_summary_length"])
    elif "7b" in model_name.lower():
        config["max_summary_length"] = min(1500, config["max_summary_length"])
    
    return config


def intelligent_content_summarization(
    text: str, 
    title: str = "", 
    model_name: str = None,
    model_window_size: int = 8192,
    base_url: str = os.getenv("LOCAL_API_BASE", "http://localhost:11435 ")
) -> str:
    """
    Traitement intelligent de contenu en 3 étapes :
    1. Extraction du sujet principal à partir du titre
    2. Filtrage des paragraphes pertinents 
    3. Génération du résumé final
    
    Args:
        text: Texte à traiter
        title: Titre de l'article (pour contexte)
        model_name: Nom du modèle LLM
        model_window_size: Taille de fenêtre du modèle
        base_url: URL de base de l'API
        
    Returns:
        Texte résumé et optimisé
    """
    if not text or len(text) < 100:
        return text
    
    # Utiliser le modèle par défaut si non spécifié
    if model_name is None:
        model_name = get_default_model_from_env()
    
    config = get_model_config(model_name, model_window_size, base_url)
    
    try:
        print(f"[🧠] Démarrage traitement intelligent - Texte: {len(text)} chars, Titre: '{title}'")
        
        # Étape 1: Extraction du sujet principal
        print("[1/3] Extraction du sujet principal...")
        main_topic = tools_litellm.extract_main_topic(
            text=title or text[:500],  # Utiliser le titre ou les 500 premiers chars
            model_name=config["model_name"],  # Utiliser le modèle normalisé
            model_window_size=model_window_size,
            base_url=base_url
        )
        
        if not main_topic or main_topic=="Inconnu":
            print("[⚠️] Impossible d'extraire le sujet, fallback résumé direct")
            return tools_litellm.litellm_summarize_text(
                text, model_name=config["model_name"], 
                model_window_size=model_window_size, 
                base_url=base_url,
                nb_phrases=2
            )
        
        print(f"[✓] Sujet principal identifié: {main_topic}")
        
        # Étape 2: Filtrage des paragraphes pertinents
        print("[2/3] Filtrage des paragraphes pertinents...")
        
        # Diviser le texte en paragraphes (par ligne vide ou retour chariot)
        paragraphs = [p.strip() for p in text.split('\n') if p.strip()]
        if not paragraphs:
            # Si pas de séparation par \n, essayer par phrases
            paragraphs = [s.strip() for s in text.split('.') if len(s.strip()) > 20]
        
        if paragraphs:
            filtered_paragraphs = tools_litellm.filter_by_main_topic(
                paragraphs=paragraphs,
                topic=main_topic,
                model_name=config["model_name"],
                model_window_size=model_window_size,
                base_url=base_url
            )
            
            # Reconstituer le texte filtré
            filtered_text = '\n'.join(filtered_paragraphs) if filtered_paragraphs else text
        else:
            filtered_text = text
        
        if not filtered_text or len(filtered_text) < 50:
            print("[⚠️] Filtrage inefficace, utilisation du texte original")
            filtered_text = text
        else:
            print(f"[✓] Contenu filtré: {len(filtered_text)} chars (réduction: {((len(text) - len(filtered_text)) / len(text) * 100):.1f}%)")
        
        # Étape 3: Génération du résumé final
        print("[3/3] Génération du résumé final...")
        summary = tools_litellm.litellm_summarize_text(
            filtered_text,
            model_name=config["model_name"],
            model_window_size=model_window_size,
            base_url=base_url
        )
        
        if summary and "can't summarize" not in summary.lower():
            print(f"[🎯] Traitement intelligent terminé: {len(summary)} chars (réduction totale: {((len(text) - len(summary)) / len(text) * 100):.1f}%)")
            return summary
        else:
            print("[⚠️] Échec résumé final, retour au texte filtré")
            return filtered_text[:config["max_summary_length"]]
            
    except Exception as e:
        print(f"[❌] Erreur traitement intelligent: {e}")
        # Fallback vers résumé simple
        try:
            return tools_litellm.litellm_summarize_text(
                text, model_name=config["model_name"],
                model_window_size=model_window_size,
                base_url=base_url
            )
        except Exception as fallback_error:
            print(f"[❌] Erreur fallback: {fallback_error}")
            return text[:config["max_summary_length"]]


def smart_field_size_reducer(
    text: str,
    field_name: str = "content",
    max_size: int = 2000,
    model_name: str = None,
    model_window_size: int = 8192,
    base_url: str = os.getenv("LOCAL_API_BASE", "http://localhost:11435 "),
    article_title: str = ""
) -> str:
    """
    Réduit intelligemment la taille d'un champ texte.
    Utilise le traitement intelligent pour les textes longs, sinon troncature simple.
    
    Args:
        text: Texte à réduire
        field_name: Nom du champ (pour logs)
        max_size: Taille maximale souhaitée
        model_name: Nom du modèle LLM
        model_window_size: Taille de fenêtre du modèle
        base_url: URL de base de l'API
        article_title: Titre de l'article pour le contexte (améliore l'extraction du sujet)
        
    Returns:
        Texte réduit
    """
    if not text or len(text) <= max_size:
        return text
    
    # Utiliser le modèle par défaut si non spécifié
    if model_name is None:
        model_name = get_default_model_from_env()
    
    config = get_model_config(model_name, model_window_size, base_url)
    
    print(f"[📏] Réduction {field_name}: {len(text)} → {max_size} chars max")
    
    # Pour les textes très longs, utiliser le traitement intelligent
    if len(text) > config["max_content_for_intelligent"]:
        try:
            print(f"[🧠] Réduction intelligente pour {field_name}")
            # Utiliser le titre de l'article si fourni, sinon extraire du début du texte
            effective_title = article_title if article_title else text[:100]
            
            reduced = intelligent_content_summarization(
                text=text,
                title=effective_title,
                model_name=config["model_name"],  # Utiliser le modèle normalisé
                model_window_size=model_window_size,
                base_url=base_url
            )
            
            # Si encore trop long après traitement intelligent, tronquer
            if len(reduced) > max_size:
                reduced = reduced[:max_size-3] + "..."
                
            print(f"[✓] {field_name} réduit intelligemment: {len(reduced)} chars")
            return reduced
            
        except Exception as e:
            print(f"[⚠️] Échec réduction intelligente de {field_name}: {e}")
    
    # Fallback: troncature simple avec points de suspension
    reduced = text[:max_size-3] + "..."
    print(f"[📐] {field_name} tronqué simplement: {len(reduced)} chars")
    return reduced


def clean_article_data_for_llm(article, purge_raw_content: bool = True, enable_intelligent_reduction: bool = True):
    """
    Nettoie et optimise les données d'un article pour les LLM.
    
    Champs traités intelligemment: content, description
    Champs exclus du traitement: accept, reject (préservés tels quels)
    Champs purgés: raw_content (vidé si purge_raw_content=True)
    
    Args:
        article: Instance d'ArticleFeed ou dictionnaire avec les données d'article
        purge_raw_content: Si True, vide le champ raw_content (recommandé)
        enable_intelligent_reduction: Si True, utilise la réduction intelligente
        
    Returns:
        Article nettoyé (copie) - ArticleFeed si entrée était ArticleFeed, dict sinon
    """
    from buzz_weekly_crew.models import ArticleFeed
    
    # Gérer les deux types d'entrée : dict ou objet ArticleFeed
    if isinstance(article, dict):
        # Si c'est déjà un dictionnaire, l'utiliser directement
        cleaned_data = article.copy()
    else:
        # Si c'est un objet ArticleFeed, utiliser model_dump()
        cleaned_data = article.model_dump()
    
    # Purge du raw_content (stratégie recommandée vs suppression)
    if purge_raw_content:
        cleaned_data["raw_content"] = ""
    
    # Réduction intelligente des champs volumineux
    if enable_intelligent_reduction:
        # Configuration par défaut (peut être personnalisée)
        # Utiliser le modèle défini dans .env
        default_model = get_default_model_from_env()
        default_config = get_model_config(default_model, 8192, os.getenv("LOCAL_API_BASE", "http://localhost:11435 "))
        
        model_config = {
            "model_name": default_config["model_name"],  # Modèle normalisé
            "model_window_size": 8192,
            "base_url": os.getenv("LOCAL_API_BASE", "http://localhost:11435 ")
        }
        
        # Champs à exclure du traitement intelligent (peu importe leur taille)
        excluded_fields = {"accept", "reject"}
        
        # Récupérer le titre pour le contexte
        article_title = cleaned_data.get("title", "")
        
        # Réduction du contenu principal si nécessaire
        if "content" in cleaned_data and "content" not in excluded_fields and len(str(cleaned_data["content"])) > 2000:
            try:
                cleaned_data["content"] = smart_field_size_reducer(
                    text=str(cleaned_data["content"]),
                    field_name="content",
                    max_size=2000,
                    article_title=article_title,
                    **model_config
                )
            except Exception as e:
                print(f"[⚠️] Erreur réduction content: {e}")
        
        # Réduction de la description si nécessaire
        if "description" in cleaned_data and "description" not in excluded_fields and len(str(cleaned_data["description"])) > 1000:
            try:
                cleaned_data["description"] = smart_field_size_reducer(
                    text=str(cleaned_data["description"]),
                    field_name="description", 
                    max_size=1000,
                    article_title=article_title,
                    **model_config
                )
            except Exception as e:
                print(f"[⚠️] Erreur réduction description: {e}")
        
        # Log des champs exclus s'ils sont volumineux
        for field in excluded_fields:
            if field in cleaned_data and len(str(cleaned_data[field])) > 2000:
                print(f"[ℹ️] Champ '{field}' volumineux ({len(str(cleaned_data[field]))} chars) mais exclu du traitement intelligent")
    
    # Retourner le même type que l'entrée
    if isinstance(article, dict):
        # Si l'entrée était un dict, retourner un dict
        return cleaned_data
    else:
        # Si l'entrée était un ArticleFeed, recréer une instance ArticleFeed
        return ArticleFeed(**cleaned_data)


def format_elapsed_time(start_time: float) -> str:
    """
    Formate le temps écoulé depuis start_time.
    
    Args:
        start_time: Temps de départ (time.time())
        
    Returns:
        Chaîne formatée du temps écoulé
    """
    elapsed = time.time() - start_time
    if elapsed < 60:
        return f"{elapsed:.1f}s"
    elif elapsed < 3600:
        return f"{elapsed/60:.1f}m"
    else:
        return f"{elapsed/3600:.1f}h"


def clean_html_from_text(text: str) -> str:
    """
    Nettoie le HTML d'un texte en ne gardant que le contenu textuel.
    
    Args:
        text: Texte pouvant contenir du HTML
        
    Returns:
        Texte nettoyé sans HTML
    """
    if not text or not isinstance(text, str):
        return str(text or "")
    
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(text, "html.parser")
        
        # Supprimer les scripts et styles
        for script in soup(["script", "style"]):
            script.decompose()
            
        # Extraire le texte en préservant la structure
        clean_text = soup.get_text(separator=" ", strip=True)
        
        # Nettoyer les espaces multiples
        import re
        clean_text = re.sub(r'\s+', ' ', clean_text).strip()
        
        return clean_text
        
    except Exception as e:
        print(f"[⚠️] Erreur nettoyage HTML: {e}")
        return str(text)


def preprocess_article_for_crew(article, enable_intelligent_processing: bool = True):
    """
    Prétraite un article en amont pour CrewAI en appliquant le traitement intelligent
    sur les champs volumineux et en conservant les versions raw.
    
    Args:
        article: Instance d'ArticleFeed ou dictionnaire
        enable_intelligent_processing: Si True, applique le traitement intelligent
        
    Returns:
        Article prétraité avec versions raw conservées
    """
    from buzz_weekly_crew.models import ArticleFeed
    
    # Gérer les deux types d'entrée
    if isinstance(article, dict):
        data = article.copy()
    else:
        data = article.model_dump()
    
    # Créer le logger avec hash pour traçabilité
    hash_id = data.get("hash", "no_hash")
    logger = create_hash_logger(hash_id)
    
    article_title = data.get("title", "Titre inconnu")
    content_size = len(str(data.get("content", "")))
    
    # Log du début de prétraitement
    log_preprocessing_start(logger, hash_id, article_title, content_size)
    
    # Étape 0: Nettoyage HTML automatique des champs textuels
    html_fields = ["title", "description", "content"]
    for field in html_fields:
        if field in data and data[field]:
            original_text = str(data[field])
            # Détecter si le champ contient du HTML (présence de balises)
            if '<' in original_text and '>' in original_text:
                cleaned_text = clean_html_from_text(original_text)
                if len(cleaned_text) != len(original_text):
                    logger.info(f"[🧹] HTML nettoyé dans {field}: {len(original_text)} → {len(cleaned_text)} chars")
                    print(f"[🧹] HTML nettoyé dans {field}: {len(original_text)} → {len(cleaned_text)} chars")
                    data[field] = cleaned_text
    
    if not enable_intelligent_processing:
        logger.info(f"[⏭️] Prétraitement intelligent DESACTIVE")
        return ArticleFeed(**data) if not isinstance(article, dict) else data
    
    # Configuration du modèle et des seuils
    model_name = get_default_model_from_env()
    config = get_model_config(model_name, 8192, os.getenv("LOCAL_API_BASE", "http://localhost:11435 "))
    thresholds = get_size_thresholds()
    targets = get_target_sizes()
    
    logger.info(f"[🔧] Configuration - Seuils: {thresholds}")
    logger.info(f"[🎯] Cibles: {targets}")
    
    print(f"[🧠] Prétraitement intelligent pour: {article_title[:50]}...")
    
    # 1. Conserver les versions originales (seuils pour conservation raw)
    raw_title_threshold = max(100, thresholds["title_threshold"] - 50)  # 50 chars de marge
    raw_desc_threshold = max(200, thresholds["description_threshold"] - 200)  # 200 chars de marge
    raw_content_threshold = max(500, thresholds["content_threshold"] - 500)  # 500 chars de marge
    
    if "title" in data and len(str(data["title"])) > raw_title_threshold:
        data["raw_title"] = str(data["title"])
    
    if "description" in data and len(str(data["description"])) > raw_desc_threshold:
        data["raw_description"] = str(data["description"])
        
    if "content" in data and len(str(data["content"])) > raw_content_threshold:
        data["raw_content"] = str(data["content"])
    
    # 2. Traiter intelligemment les champs si nécessaires
    
    # Traitement du titre
    title_size = len(str(data.get("title", "")))
    log_preprocessing_decision(logger, hash_id, 
                             title_size > thresholds["title_threshold"], 
                             thresholds["title_threshold"], title_size)
    
    if "title" in data and title_size > thresholds["title_threshold"]:
        try:
            original_size = title_size
            data["title"] = smart_field_size_reducer(
                text=str(data["title"]),
                field_name="title",
                max_size=targets["title_target"],
                model_name=config["model_name"],
                article_title=article_title
            )
            final_size = len(data["title"])
            log_preprocessing_result(logger, hash_id, original_size, final_size, "Réduction intelligente titre")
            print(f"   📝 Titre réduit: {final_size} chars (cible: {targets['title_target']})")
        except Exception as e:
            log_preprocessing_error(logger, hash_id, e, targets["title_target"])
            print(f"   ⚠️ Erreur réduction titre: {e}")
    
    # Traitement de la description
    desc_size = len(str(data.get("description", "")))
    log_preprocessing_decision(logger, hash_id, 
                             desc_size > thresholds["description_threshold"], 
                             thresholds["description_threshold"], desc_size)
    
    if "description" in data and desc_size > thresholds["description_threshold"]:
        try:
            original_size = desc_size
            data["description"] = smart_field_size_reducer(
                text=str(data["description"]),
                field_name="description",
                max_size=targets["description_target"],
                model_name=config["model_name"],
                article_title=article_title
            )
            final_size = len(data["description"])
            log_preprocessing_result(logger, hash_id, original_size, final_size, "Réduction intelligente description")
            print(f"   📝 Description réduite: {final_size} chars (cible: {targets['description_target']})")
        except Exception as e:
            log_preprocessing_error(logger, hash_id, e, targets["description_target"])
            print(f"   ⚠️ Erreur réduction description: {e}")
    
    # Traitement du contenu
    content_size_current = len(str(data.get("content", "")))
    log_preprocessing_decision(logger, hash_id, 
                             content_size_current > thresholds["content_threshold"], 
                             thresholds["content_threshold"], content_size_current)
    
    if "content" in data and content_size_current > thresholds["content_threshold"]:
        try:
            original_size = content_size_current
            data["content"] = smart_field_size_reducer(
                text=str(data["content"]),
                field_name="content",
                max_size=targets["content_target"],
                model_name=config["model_name"],
                article_title=article_title
            )
            final_size = len(data["content"])
            log_preprocessing_result(logger, hash_id, original_size, final_size, "Réduction intelligente contenu")
            print(f"   📝 Contenu réduit: {final_size} chars (cible: {targets['content_target']})")
        except Exception as e:
            log_preprocessing_error(logger, hash_id, e, targets["content_target"])
            print(f"   ⚠️ Erreur réduction contenu: {e}")
    
    logger.info(f"[✅] Prétraitement TERMINE")
    try:
        from tools.unified_logging import log_emoji
        log_emoji("✅", f"Prétraitement terminé pour: {article_title[:50]}...")
    except ImportError:
        print(f"[✅] Prétraitement terminé pour: {article_title[:50]}...")
    
    # Retourner le même type que l'entrée
    if isinstance(article, dict):
        return data
    else:
        return ArticleFeed(**data)


def clean_article_data_for_crew_loading(article, purge_raw_fields: bool = True):
    """
    Nettoie les données d'article pour le chargement par CrewAI.
    Purge les champs raw volumineux pour optimiser la mémoire et les tokens.
    
    Args:
        article: Instance d'ArticleFeed ou dictionnaire (déjà prétraité)
        purge_raw_fields: Si True, vide les champs raw_* pour économiser les tokens
        
    Returns:
        Article nettoyé pour CrewAI
    """
    from buzz_weekly_crew.models import ArticleFeed
    
    # Gérer les deux types d'entrée
    if isinstance(article, dict):
        cleaned_data = article.copy()
    else:
        cleaned_data = article.model_dump()
    
    # Purger les champs raw pour le traitement CrewAI (économie de tokens)
    if purge_raw_fields:
        raw_fields_to_purge = ["raw_title", "raw_description", "raw_content"]
        
        for field in raw_fields_to_purge:
            if field in cleaned_data:
                original_size = len(str(cleaned_data[field]))
                cleaned_data[field] = ""  # Vider au lieu de supprimer (préserve structure)
                print(f"[🧹] Champ {field} purgé ({original_size} chars → 0)")
    
    # Retourner le même type que l'entrée
    if isinstance(article, dict):
        return cleaned_data
    else:
        return ArticleFeed(**cleaned_data)


def validate_and_repair_article_data(article_data: dict) -> dict:
    """
    Valide et répare les données d'un article.
    
    Args:
        article_data: Données de l'article sous forme de dictionnaire
        
    Returns:
        Dictionnaire validé et réparé
    """
    required_fields = {
        "title": "Titre non spécifié",
        "url": "https://example.com/no-url",
        "content": "",
        "description": "",
        "source_name": "unknown"
    }
    
    repaired_data = article_data.copy()
    
    # Ajouter les champs manquants avec des valeurs par défaut
    for field, default_value in required_fields.items():
        if field not in repaired_data or repaired_data[field] is None:
            repaired_data[field] = default_value
            print(f"[🔧] Champ {field} manquant, valeur par défaut ajoutée")
    
    # Nettoyer les champs texte
    for field in ["title", "content", "description"]:
        if field in repaired_data and isinstance(repaired_data[field], str):
            # Supprimer les caractères de contrôle et normaliser les espaces
            repaired_data[field] = " ".join(repaired_data[field].split())
    
    return repaired_data