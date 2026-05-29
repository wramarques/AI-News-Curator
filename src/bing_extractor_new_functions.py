# Utilitaire pour envoyer les logs au dashboard via HTTP
import requests
import os
from dotenv import load_dotenv
load_dotenv()
LOG_SERVER_URL = os.getenv("LOG_SERVER_URL", "http://localhost:8002")

def send_app_log(log, url=None, site_id=None, query=None):
    """Envoie un log au serveur de logs via HTTP POST"""
    if url is None:
        url = LOG_SERVER_URL
    
    # Format attendu par le backend: {"log": {...}, "url": ..., "site_id": ..., "query": ...}
    payload = {
        "log": log,
        "url": url,
        "site_id": site_id or "default",
        "query": query or "default"
    }
    
    try:
        requests.post(f"{url}/emit_app_log", json=payload, timeout=2)
    except Exception as e:
        print(f"Erreur envoi log HTTP: {e}")
import sys
print(f">>> DEBUT SCRIPT BING_EXTRACTOR_NEW_FUNCTIONS | sys.executable: {sys.executable}")

# Bloc de test direct emit_app_log
from tools.unified_logging import emit_app_log
import asyncio
print(">>> TEST SEND_APP_LOG")
try:
    send_app_log({"timestamp": "NOW", "level": "INFO", "message": "TEST LOG DIRECT"})
    print(">>> SEND_APP_LOG called")
except Exception as e:
    print(">>> SEND_APP_LOG ERROR:", e)
"""
Version refactorisée de la fonction run_site pour bing_extractor.py avec Browser Pool Manager
"""

import os
import json
import hashlib
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from dotenv import load_dotenv
from apscheduler.schedulers.background import BackgroundScheduler

# Import des modèles et outils
from buzz_weekly_crew.models import ArticleFeed
from buzz_weekly_crew.tools import tools_project
from buzz_weekly_crew.tools import tools_news_extractor
from buzz_weekly_crew.tools import tools_feedback
from buzz_weekly_crew.tools import tools_ner as NERTools
from buzz_weekly_crew.tools.browser_tools import BrowserTools, extraire_nom_site

# Import du système de logging unifié
from tools.unified_logging import log_emoji, log_section_start, log_section_end
from buzz_weekly_crew.tools.tools_browser_botasaurus import BrowserToolsBotasaurus
from tools.tools_summarize import preprocess_article_for_crew
from buzz_weekly_crew.tools.browser_pool import get_browser_instance

# Import des modules du bing_extractor
from bing_extractor import scrape_bing_news, Search_Period_Bing

# Import des outils de débogage
from tools.tools_debug import format_elapsed_time

# Import du système de logging unifié
from tools.unified_logging import get_extractor_logger, get_preprocessing_logger, log_emoji

# Configuration
load_dotenv()
CONFIG_PATH_FILE = Path(os.getenv('CONFIG_PATH_FILE', ''))
CONFIG_FILTER_OUT_PATH_FILE = Path(os.getenv('CONFIG_FILTER_OUT_PATH_FILE', ''))

# Configuration du planificateur
ENABLE_SCHEDULER = os.getenv('ENABLE_SCHEDULER', 'true').lower() == 'true'
SCHEDULER_MINUTES = int(os.getenv('SCHEDULER_MINUTES', '90'))  # Intervalle en minutes

def run_site_new(site):
    # Démarrer le chronométrage du traitement du site
    start_time = time.time()
    site_name = site.get('blog_name', 'Site inconnu')
    
    thread_id = site.get('blog_code', 'BING')
    site_id = thread_id
    log_section_start("🏢", f"Traitement site: {site_name}", "site_processing")
    send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": f"Début du traitement du site: {site_name}", "thread_id": thread_id}, site_id=site_id)

    if False:
        # Test url individuelle (code de debug conservé)
        articleFeed= ArticleFeed(
                                title="Test",
                                link="https://www.lemondeinformatique.fr/actualites/lire-schneider-electric-mise-sur-l-eau-de-mer-pour-refroidir-les-gpu-a-sines-96802.html",
                                description='Test',
                                publish_date="",
                                content="",
                                hash='Test',
                                site_name='Test',
                                persons=[],
                                companies=[],
                                topics=[]
                                )

        content, publish_date_fromContent = BrowserTools.read_website(articleFeed.link)

    if site['status'] == False:
        send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": f"Le site {site['blog_name']} est désactivé dans la configuration.", "thread_id": thread_id}, site_id=site_id)
        return

    # Début du traitement principal du site
    send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": f"Début extraction Bing pour site: {site['blog_name']}", "thread_id": thread_id}, site_id=site_id)

    matching_filter_out = tools_news_extractor.get_filter_out_config(site, CONFIG_FILTER_OUT_PATH_FILE)

    PROJECT_ROOT = tools_project.find_project_root()
    site['cache_dir'] = str( PROJECT_ROOT / site['cache_dir'])
    site['cache_generated_dir'] =  str( PROJECT_ROOT / site['cache_generated_dir'])
    site['cache_news_dir'] =  str( PROJECT_ROOT / site['cache_news_dir'])        

    local_model_name = site['local_model_name']
    local_model_max_token= site['local_model_max_token']
    local_api_base= site['local_api_base']
    # Defensive normalization of model configuration (prevent passing ints as model identifiers)
    try:
        if not isinstance(local_model_name, str):
            local_model_name = str(local_model_name)
            send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "WARNING", "message": f"Normalized local_model_name to string: {local_model_name}", "thread_id": thread_id})
    except Exception:
        pass
    try:
        if local_model_max_token is not None and not isinstance(local_model_max_token, int):
            local_model_max_token = int(local_model_max_token)
    except Exception:
        pass

    os.makedirs(site['cache_news_dir'], exist_ok=True)

    splitQuery = site['revelant_news_topics'].split(",")

    # Configuration pour le pool de navigateurs
    site_config = {'blog_code': site.get('blog_code', 'BING'), 'blog_name': site.get('blog_name', 'Bing Extractor')}
    
    # Diagnostic du browser pool
    from buzz_weekly_crew.tools.browser_pool import browser_pool
    browser_pool.log_pool_status()
    
    # Utiliser le pool de navigateurs thread-safe pour toute la session
    with get_browser_instance(site_config) as browser_tool:
        # Processus de récupération du contenu via Selenium (Botasaurus garde son ancien système)
        browser_tool_botasaurus = BrowserToolsBotasaurus(
            site=site, 
            headless=False, 
            wait_for_complete_page_load=True, 
            reuse_driver=True
        )

        try:
            for query in splitQuery:
                send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": f"Traitement requête: {query}", "thread_id": thread_id}, site_id=site_id, query=query)

                # Récupération des articles de la recherche Bing des dernières 24 heures.
                bing_results = scrape_bing_news(query, search_period=Search_Period_Bing.SEPT_JOURS, delta_days=site['delta_days'], filter_out=matching_filter_out, site=site, browser_tool=browser_tool)

                send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": f"Résultats trouvés: {len(bing_results)} articles pour requête '{query}'", "thread_id": thread_id}, site_id=site_id, query=query)
                for bing_result in bing_results:

                    # Compute unique hash based on link
                    hash_key = hashlib.md5(bing_result['url'].encode("utf-8")).hexdigest()
                    cache_file_path = os.path.join(site['cache_news_dir'], f"{hash_key}.json")

                    try:
                        if not os.path.exists(cache_file_path):
                            send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": f"Traitement article: {bing_result['title'][:50]}...", "thread_id": thread_id}, site_id=site_id, query=query)
                            send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": bing_result['url'], "thread_id": thread_id}, site_id=site_id, query=query)
                            send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": bing_result['description'], "thread_id": thread_id}, site_id=site_id, query=query)

                            articleFeed = ArticleFeed(
                                title=bing_result['title'],
                                link=bing_result['url'],
                                description=bing_result['description'],
                                publish_date=bing_result['publish_date'],
                                content="",
                                hash=hash_key,
                                site_name=extraire_nom_site(bing_result['url']),
                                persons=[],
                                companies=[],
                                topics=[],
                                source_name=bing_result['source_name'],
                                source_query=bing_result['source_query']
                            )
                            
                            # Vérifier si l'article n'est pas trop vieux
                            if not BrowserTools.date_diff_exceeds_rss(articleFeed.publish_date, site['delta_days']):
                                log_emoji("❌", f"Article trop vieux : {bing_result['title']}", level="info", thread_id=thread_id)
                                continue

                            # Extraction du contenu de base
                            content, _ = browser_tool.read_website(articleFeed.link, articleFeed.publish_date)

                            if not ("access denied" in content.lower() or "error" in content.lower() or "radware" in content.lower() or "captcha" in content.lower()):
                                articleFeed.content = content
                                articleFeed.raw_content = content

                            # Debug pour voir les valeurs avant l'appel à getSeleniumContent
                            send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": "Avant getSeleniumContent:", "thread_id": thread_id}, site_id=site_id, query=query)
                            log_emoji("🔍", f"  - local_model_name: {local_model_name} (type: {type(local_model_name)})", level="info", thread_id=thread_id)
                            log_emoji("🔍", f"  - local_model_max_token: {local_model_max_token} (type: {type(local_model_max_token)})", level="info", thread_id=thread_id)
                            log_emoji("🔍", f"  - local_api_base: {local_api_base} (type: {type(local_api_base)})", level="info", thread_id=thread_id)
                            
                            # Processus de récupération du contenu via Selenium
                            # On passe browser_tool (déjà acquis) pour éviter une double acquisition du sémaphore
                            tools_news_extractor.getSeleniumContent(
                                browser_tool_or_site_config=browser_tool,
                                browser_tool_botasaurus_or_articleFeed=articleFeed,
                                articleFeed=None,
                                local_model_name=local_model_name,
                                local_model_max_token=local_model_max_token,
                                local_api_base=local_api_base
                            )
                            send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": "Après getSeleniumContent", "thread_id": thread_id}, site_id=site_id, query=query)

                            # Processus de calcul des NER via Hugging Face
                            if articleFeed is not None and len(articleFeed.content) > 0:
                                send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": "Début NER extraction", "thread_id": thread_id}, site_id=site_id, query=query)
                                tokenizer, model, ner_pipeline = NERTools.get_ner_tokenizer_model_pipeline()

                                # On extrait les entités nommées du contenu
                                ner_hf_json_object = NERTools.getNERFromContent(articleFeed, tokenizer, model, ner_pipeline, min_score_threshold=0.99)

                                # Libération des objets pour libérer la mémoire du GPU
                                del ner_pipeline
                                del model
                                del tokenizer
                                send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": "NER extraction terminée", "thread_id": thread_id}, site_id=site_id, query=query)
                                
                                for ner_elmt in ner_hf_json_object:
                                    if ner_elmt['entity_group'] == "PERSON":
                                        articleFeed.persons.append(ner_elmt['word'])
                                    elif ner_elmt['entity_group'] == "ORG":
                                        articleFeed.companies.append(ner_elmt['word'])
                                    elif ner_elmt['entity_group'] == "MISC":
                                        articleFeed.topics.append(ner_elmt['word'])

                            # ✨ PRÉTRAITEMENT INTELLIGENT AVANT SAUVEGARDE CACHE
                            content_threshold = int(os.getenv('CONTENT_SIZE_THRESHOLD', '3000'))
                            current_content_size = len(str(articleFeed.content or ''))
                            
                            if current_content_size > content_threshold:
                                log_section_start("�️", f"Prétraitement intelligent - Taille: {current_content_size} chars", "preprocessing")
                                try:
                                    articleFeed = preprocess_article_for_crew(
                                        article=articleFeed,
                                        enable_intelligent_processing=True
                                    )
                                    final_content_size = len(str(articleFeed.content or ''))
                                    reduction = current_content_size - final_content_size
                                    percent = (reduction / current_content_size) * 100 if current_content_size > 0 else 0
                                    
                                    # Log détaillé du succès
                                    log_emoji("✅", f"Prétraitement terminé: {current_content_size} → {final_content_size} chars (-{reduction} chars, {percent:.1f}%)", level="info", thread_id=thread_id)
                                    
                                except Exception as e:
                                    log_emoji("❌", f"Erreur prétraitement: {e}", level="error", thread_id=thread_id)
                                log_section_end("preprocessing")
                            else:
                                log_emoji("⏭️", f"Contenu OK, pas de prétraitement nécessaire ({current_content_size} <= {content_threshold})", level="info", thread_id=thread_id)

                            # Sérialisation des feedback
                            log_section_start("🔄", "Sérialisation des feedbacks", "feedback_serialization")
                            articleFeed.accept = tools_feedback.serialize_feedback(cache_article_item_dir=site['cache_news_dir'], cache_classifier_dir=site['cache_classifier_dir'], articleFeed=articleFeed, add_or_exclude="1")
                            articleFeed.reject = tools_feedback.serialize_feedback(cache_article_item_dir=site['cache_news_dir'], cache_classifier_dir=site['cache_classifier_dir'], articleFeed=articleFeed, add_or_exclude="0")
                            log_section_end("feedback_serialization")
              
                            # 💾 SAUVEGARDE du contenu prétraité
                            log_section_start("💾", "Sauvegarde finale", "final_save")
                            send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": "Sauvegarde finale en cours", "thread_id": thread_id}, site_id=site_id, query=query)
                            final_size = len(str(articleFeed.content or ''))
                            log_emoji("📏", f"Taille finale du contenu: {final_size} chars", level="info", thread_id=thread_id)
                            
                            with open(cache_file_path, "w", encoding="utf-8") as jsonFile:
                                json.dump(articleFeed.model_dump(), jsonFile, indent=4, ensure_ascii=False)
                                
                            log_emoji("✅", f"Fichier sauvegardé: {os.path.basename(cache_file_path)}", level="info", thread_id=thread_id)
                            log_section_end("final_save")
                        else:
                            send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": f"⏩ Article déjà en cache: {bing_result['title'][:50]}...", "thread_id": thread_id}, site_id=site_id, query=query)
                            log_emoji("⏩", f"Article déjà en cache, on le passe ({bing_result['url']})", level="info", thread_id=thread_id)

                        log_section_end("article_processing")  # Fermeture de la section article
                        log_emoji("📋", "_____________________________", level="info", thread_id=thread_id)
                    except Exception as e:
                        send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "ERROR", "message": f"Erreur lors de la lecture du fichier cache {cache_file_path} : {e}", "thread_id": thread_id}, site_id=site_id, query=query)
                        log_section_end("article_processing")  # Fermeture même en cas d'erreur
                        continue
                
                # Fin du traitement de cette query
                send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": f"✅ Query '{query}' terminée", "thread_id": thread_id}, site_id=site_id, query=query)

        finally:
            # Fermer Botasaurus manuellement (le browser_tool se ferme automatiquement via le context manager)
            browser_tool_botasaurus.close()
            send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": "Fin de la requête", "thread_id": thread_id}, site_id=site_id)

    send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": "Fin extraction Bing", "thread_id": thread_id}, site_id=site_id)
    
    # Calculer et afficher le temps de traitement
    end_time = time.time()
    elapsed_time = end_time - start_time
    time_str = format_elapsed_time(elapsed_time)
    
    send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "SUCCESS", "message": f"Fin du traitement du site {site_name} - Temps de traitement: {time_str} ({elapsed_time:.2f}s)", "thread_id": thread_id}, site_id=site_id)


# Version refactorisée de la fonction run() avec Browser Pool
def run_new():
    # Chronométrage global pour tous les sites
    global_start_time = time.time()
    sites_processed = 0
    
    with CONFIG_PATH_FILE.open("r", encoding="utf-8") as f:
        config = json.load(f)

    with CONFIG_FILTER_OUT_PATH_FILE.open("r", encoding="utf-8") as f:
        configFilterOut = json.load(f)

    send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": "Traitement Global des Sites"}, site_id="global")
    send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": "Début du traitement de tous les sites actifs"}, site_id="global")

    # Plus besoin de browser_tool global, le pool gère tout
    for site in config["sites"]:
        if site.get('status', True):  # Vérifier que le site est activé
            run_site_new(site)
            sites_processed += 1
    
    # Afficher le temps total de traitement
    global_end_time = time.time()
    global_elapsed_time = global_end_time - global_start_time
    global_time_str = format_elapsed_time(global_elapsed_time)
    
    send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "SUCCESS", "message": f"Traitement terminé pour {sites_processed} sites - Temps total: {global_time_str} ({global_elapsed_time:.2f}s)"}, site_id="global")


def main():
    """Fonction principale pour tester le nouveau bing extractor."""
    from tools.unified_logging import UnifiedLogger
    
    print(">>> LOG_EMOJI TEST")
    send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": "Test Bing Extractor New Functions"})
    send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "INFO", "message": "=" * 50})
    
    # Nettoyage automatique des anciens logs
    try:
        UnifiedLogger.cleanup_old_logs()
    except Exception as e:
        send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "WARNING", "message": f"Erreur nettoyage logs: {e}"})
    
    try:
        run_new()
        send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "SUCCESS", "message": "Test terminé avec succès"})
    except Exception as e:
        send_app_log({"timestamp": time.strftime("%Y-%m-%d %H:%M:%S"), "level": "ERROR", "message": f"Erreur: {e}", "thread_id": "bing_extractor"})
        import traceback
        traceback.print_exc()


if __name__ == "__main__":

    if ENABLE_SCHEDULER:
        # Si le script est exécuté en tant que tâche planifiée, on utilise un planificateur
        # pour exécuter la fonction run_new() toutes les xx minutes (par exemple, toutes les 90 minutes)
        log_section_start("⏰", "Planificateur Bing Extractor", "scheduler")
        log_emoji("🕒", "Démarrage du planificateur...")
        log_emoji("📅", f"Prochaine exécution dans {SCHEDULER_MINUTES} minutes")
        
        # Fonction à exécuter toutes les xx minutes
        scheduler = BackgroundScheduler()

        # Force le 1er démarrage immédiatement
        scheduler.add_job(
            run_new,
            'interval',
            minutes=SCHEDULER_MINUTES,
            next_run_time=datetime.now()  # ✅ démarre immédiatement
        )        
        scheduler.start()
        
        log_emoji("✅", "Planificateur démarré. Appuyez sur Ctrl+C pour arrêter.")

        # Garder le script vivant (sinon il se termine)
        try:
            while True:
                time.sleep(2)
        except (KeyboardInterrupt, SystemExit):
            log_emoji("🛑", "Arrêt du planificateur...")
            scheduler.shutdown()
            log_emoji("✅", "Planificateur arrêté proprement.")
            log_section_end("scheduler")

    else:
        # Mode test/debug : exécution unique
        log_emoji("🔧", "Mode debug : exécution unique")
        main()