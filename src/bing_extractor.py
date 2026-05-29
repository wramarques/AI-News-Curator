import requests
from bs4 import BeautifulSoup
from apscheduler.schedulers.background import BackgroundScheduler
import time
from datetime import datetime, timedelta, timezone
import json
import os

from termcolor import colored
from tools.unified_logging import log_emoji, log_section_start, log_section_end

from urllib.parse import quote_plus,urlencode

from buzz_weekly_crew.models import ArticleFeed
from buzz_weekly_crew.tools import tools_project
from buzz_weekly_crew.tools.browser_tools import extraire_nom_site
# Import le module et les fonctions en dehors de la class
from buzz_weekly_crew.tools import browser_tools as BrowserTools
from buzz_weekly_crew.tools import tools_ner as NERTools
from buzz_weekly_crew.tools import common_tools
from buzz_weekly_crew.tools import tools_time
from buzz_weekly_crew.tools import tools_news_extractor
from buzz_weekly_crew.tools import tools_litellm
from buzz_weekly_crew.tools import tools_classifier
from buzz_weekly_crew.tools import tools_feedback
from buzz_weekly_crew.tools import tools_browser_botasaurus as BrowserToolsBotasaurus
from buzz_weekly_crew.enum import RelevanceClass

import hashlib
# Import des class
from buzz_weekly_crew.tools.browser_tools import BrowserTools
from buzz_weekly_crew.tools.tools_browser_botasaurus import BrowserToolsBotasaurus
from buzz_weekly_crew.tools import tools_litellm
from buzz_weekly_crew.tools.browser_pool import get_browser_instance
from pathlib import Path
from scrapers.job_store import job_store
from scrapers.pg_log_handler import get_current_job_id

from dotenv import load_dotenv
load_dotenv()

from enum import Enum
class Search_Period_Bing(Enum):
    TOOUT_MOMENT = ""
    VINGT_QUATRE_HEURES = "7"
    SEPT_JOURS = "8"
    TRENTE_JOURS = "9"    

#config_path="buzz_weekly_crew/config"
CONFIG_PATH_FILE=Path(os.getenv('CONFIG_PATH_FILE', '') )
CONFIG_ROOT_CREW=Path(os.getenv('CONFIG_ROOT_CREW', '') )
CONFIG_FILTER_OUT_PATH_FILE=Path(os.getenv('CONFIG_FILTER_OUT_PATH_FILE', '') )


def _cancel_requested() -> bool:
    job_id = get_current_job_id()
    return bool(job_id and job_store.is_cancel_requested(job_id))

from datetime import datetime, timedelta

import re
from datetime import datetime, timedelta, timezone
from bs4 import BeautifulSoup

def build_bing_news_search_url(query: str, delta_days: int) -> str:
    base_url = "https://www.bing.com/news/search"

    #filters = f'interval="{delta_days}" sortbydate="1"'
    filters = f'interval%3d"{delta_days}"'

    # Paramètres à encoder
    params = {
        "q": query,
        "qft": filters,
        "form": "YFNR"
    }

    # Construction de l'URL finale avec encodage propre
    query_string = urlencode(params, quote_via=quote_plus)
    #return f"{base_url}?{query_string}"
    #return "https://www.bing.com/news/search?q=tr%c3%a9sorerie+entreprise&qft=interval%3d%228%22&form=PTFTNR"
    return f"https://www.bing.com/news/search?q={query}&qft=sortbydate%3d%221%22+interval%3d%228%22&form=YFNR"

#def build_exact_bing_news_url(query: str, delta_days: int) -> str:
#    base_url = "https://www.bing.com/news/search"
#
#    # Encodage de la requête, forcer en minuscules (pour %c3%a9)
#    encoded_query = quote_plus(query).replace('%', '%').lower()
#
#    # Force la recherche à être resreinte à la france
#    encoded_query = encoded_query + " location:fr"
#
#    # Encodage manuel du qft avec %3d en minuscules
#    qft = f"interval%3d%22{delta_days}%22+sortbydate%3d%221%22"
#
#    return f"{base_url}?q={encoded_query}&qft={qft}&form=PTFTNR"

def scrape_bing_news(query, search_period : Search_Period_Bing, delta_days=2, filter_out=None, site=None, browser_tool=None):
    """
            Récupération des articles de la recherche Bing
            On exclut les articles déjà traités
            On exclut les articles dont les domaines sont dans le filtre de la config
            On exclut les articles trop vieux (delta_days)
    """
    # Format de l'URL avec tri par date
    base_url = "https://www.bing.com/news/search"
    encoded_query = query
    #encoded_query = encoded_query + " location:fr"

    log_section_start("🔍", f"Recherche Bing : '{encoded_query}'", "bing_search")

    encoded_query= quote_plus(encoded_query).replace('%', '%').lower()

    qft = f"sortbydate%3d%221%22+interval%3d%22{search_period.value}%22"

    search_url=f"{base_url}?q={encoded_query}&qft={qft}&form=YFNR"

    log_emoji("🌐", f"URL de recherche : {search_url}")

    # Si un browser_tool est fourni (déjà acquis par l'appelant), on le réutilise
    # pour éviter une double acquisition du sémaphore du pool.
    if browser_tool is not None:
        response = browser_tool.get_content_from_url_selenium(search_url)
    else:
        site_config = {'blog_code': site.get('blog_code', 'BING') if site else 'BING_SEARCH', 'blog_name': 'Bing Search'}
        with get_browser_instance(site_config) as _browser:
            response = _browser.get_content_from_url_selenium(search_url)

    # Scrap en mode classique
    #headers = {
    #    "User-Agent": "Mozilla/5.0"
    #}
    #response = requests.get(search_url, headers=headers)
    #soup = BeautifulSoup(response.text, 'html.parser')

    soup = BeautifulSoup(response, 'html.parser')

    articles = []

    #Parcourir les articles trouvés dans la page de résultats de Bing
    for item in soup.select('div.news-card'):
        title_el = item.select_one('a.title')
        if not title_el:
            continue
        title = title_el.text.strip()
        url = title_el['href']

        description = ""
        snippet_el = item.select_one('div.snippet')
        if snippet_el:
            description = snippet_el.get_text(strip=True)

        filter_out_sites = filter_out.get("filter_out_sites", [])

        excludeURl = False
        if common_tools.should_exclude_url(url, filter_out_sites):
            log_emoji("❌", f"URL exclue (domaine filtré) : {url}")
            excludeURl = True

        # Vérifier la pertinence de l'URL par rapport à la requête
        # On utilise le modèle local pour évaluer la pertinence de l'URL
        if( False and not excludeURl and site is not None and 'local_model_name' in site and 'local_api_base' in site):
            score_url_relevance = tools_litellm.score_url_relevance(url=url, 
                                                                    title=title,
                                                                    description=description,
                                                                    query=query, 
                                                                    model_name=site['local_model_name'], 
                                                                    base_url=site['local_api_base'], 
                                                                    persona_target=site['persona_target']
                                                                    )

            print(f" score_url_relevance={score_url_relevance} pour query : {query} pour l'url : {url}")

            if score_url_relevance!="A" and score_url_relevance!="B" :
                log_emoji("❌", f"URL exclue (score faible {score_url_relevance}) : {url}")
                excludeURl = True  
            else:
                log_emoji("✅", f"URL autorisée : {url} - query {query}")

        publish_date = tools_time.extract_relative_date_bing(item).isoformat()

        if(not excludeURl):

            classifer_status= tools_classifier.predict_class(query=query, title= title, description=description, model_dir=site["cache_classifier_dir"])

            if(classifer_status!= RelevanceClass.PERTINENT and classifer_status!= RelevanceClass.INCONNU ):
                log_emoji("❌", "URL exclue (classifier non-pertinent)")
            else :

                if(BrowserTools.date_diff_exceeds_rss(publish_date,delta_days)):
                    articles.append({
                        "title": title,
                        "url": url,
                        "description": description,
                        "publish_date": publish_date,
                        "source_name": "bingsearch",
                        "source_query": query
                    })
                else: 
                    log_emoji("❌", f"URL exclue (trop ancienne {publish_date}) : {url}")

    log_emoji("📊", f"{len(articles)} articles trouvés pour '{query}'")
    log_section_end("bing_search")
    return articles

def run_parallel():

    start_dt = datetime.now()
    start_ts = time.time()
    print(f"✅ Début du run_parallel Bing à {start_dt.strftime('%H:%M:%S')}")

    from concurrent.futures import ThreadPoolExecutor, as_completed
    
    with CONFIG_PATH_FILE.open("r", encoding="utf-8") as f:
        config = json.load(f)

    results = []
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = {executor.submit(run_site, site): site for site in config["sites"]}

        for future in as_completed(futures):
            try:
                result = future.result()
                results.append(result)
            except Exception as e:
                log_emoji("❌", f"Bing Extractor Run Parallel : Erreur pour {futures[future]}: {e}", "extractor")

    end_dt = datetime.now()
    end_ts = time.time()
    elapsed = end_ts - start_ts
    print(f"____________________________________")
    print(f"✅ Début du run_parallel Bing_extractor à {start_dt.strftime('%H:%M:%S')}")
    print(f"✅ Fin du run_parallel Bing_extractor à {end_dt.strftime('%H:%M:%S')}")
    print(f"⏱ Durée totale : {tools_time.format_hms(elapsed)}")


def _apply_preprocessing_for_bing_extraction(articleFeed):
    """
    Applique le prétraitement intelligent pour les extractions Bing avant sauvegarde cache.
    """
    
    try:
        from tools.tools_summarize import preprocess_article_for_crew, get_size_thresholds
        
        # Récupérer les seuils depuis les variables d'environnement
        thresholds = get_size_thresholds()
        log_emoji("🔧", f"Seuils configurés: {thresholds}")
        
        # Vérifier si un traitement intelligent est nécessaire
        title_size = len(str(articleFeed.title or ""))
        desc_size = len(str(articleFeed.description or ""))
        content_size = len(str(articleFeed.content or ""))
        
        needs_processing = (
            title_size > thresholds["title_threshold"] or
            desc_size > thresholds["description_threshold"] or 
            content_size > thresholds["content_threshold"]
        )
        
        log_emoji("📊", f"Tailles actuelles - Title: {title_size}, Desc: {desc_size}, Content: {content_size}")
        
        if needs_processing:
            log_emoji("🚀", f"Début prétraitement intelligent pour: {articleFeed.title[:50]}...")
            
            # Appliquer le prétraitement intelligent
            try:
                processed_article = preprocess_article_for_crew(
                    article=articleFeed,
                    enable_intelligent_processing=True
                )
                final_content_size = len(str(processed_article.content or ''))
                log_emoji("✅", f"Prétraitement réussi - Content: {content_size} → {final_content_size}")
                return processed_article
            except Exception as preprocess_error:
                log_emoji("❌", f"Erreur prétraitement: {preprocess_error}")
                return articleFeed
        else:
            log_emoji("📝", "Contenu court, pas de prétraitement nécessaire")
            return articleFeed
            
    except Exception as e:
        log_emoji("⚠️", f"Erreur prétraitement Bing: {e}")
        return articleFeed


def run_site(site):
    """Version thread-safe avec Browser Pool Manager."""
    
    log_section_start("🏢", f"Traitement du site {site['blog_name']}", "site_processing")
    
    if site['status'] == False:
        log_emoji("❌", f"Le site {site['blog_name']} est désactivé dans la configuration.")
        log_section_end("site_processing")
        return

    matching_filter_out = tools_news_extractor.get_filter_out_config(site, CONFIG_FILTER_OUT_PATH_FILE)

    PROJECT_ROOT = tools_project.find_project_root()
    site['cache_dir'] = str( PROJECT_ROOT / site['cache_dir'])
    site['cache_generated_dir'] =  str( PROJECT_ROOT / site['cache_generated_dir'])
    site['cache_news_dir'] =  str( PROJECT_ROOT / site['cache_news_dir'])        

    local_model_name = site['local_model_name']
    local_model_max_token= site['local_model_max_token']
    local_api_base= site['local_api_base']

    os.makedirs(site['cache_news_dir'], exist_ok=True)

    splitQuery = site['revelant_news_topics'].split(",")

    # Configuration pour le pool de navigateurs
    site_config = {'blog_code': site.get('blog_code', 'BING'), 'blog_name': site.get('blog_name', 'Bing Extractor')}
    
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
                if _cancel_requested():
                    log_emoji("🛑", "Annulation demandée, arrêt du traitement Bing")
                    break

                log_section_start("🔍", f"Traitement de la requête '{query.strip()}'", "query_processing")

                # Récupération des articles de la recherche Bing des dernières 24 heures.
                bing_results = scrape_bing_news(query, search_period=Search_Period_Bing.SEPT_JOURS, delta_days=site['delta_days'], filter_out=matching_filter_out, site=site, browser_tool=browser_tool)

                log_emoji("📊", f"{len(bing_results)} articles trouvés à traiter")
                
                for bing_result in bing_results:
                    if _cancel_requested():
                        log_emoji("🛑", "Annulation demandée, arrêt de la boucle articles Bing")
                        break

                    log_section_start("📄", f"Article: {bing_result['title'][:50]}...", "article_processing")

                    # Compute unique hash based on link
                    hash_key = hashlib.md5(bing_result['url'].encode("utf-8")).hexdigest()
                    cache_file_path = os.path.join(site['cache_news_dir'], f"{hash_key}.json")

                    try:
                        # 🔄 NOUVELLE LOGIQUE : Toujours traiter, puis vérifier si sauvegarde nécessaire
                        should_process = True
                        if os.path.exists(cache_file_path):
                            # Vérifier si le fichier existant a un contenu prétraité
                            try:
                                with open(cache_file_path, "r", encoding="utf-8") as existing_file:
                                    existing_data = json.load(existing_file)
                                    existing_content_size = len(str(existing_data.get('content', '')))
                                    existing_raw_size = len(str(existing_data.get('raw_content', '')))
                                    content_threshold = int(os.getenv('CONTENT_SIZE_THRESHOLD', '3000'))
                                    
                                    # Si le contenu existant est prétraité ET dans les seuils, on skip
                                    if (existing_content_size <= content_threshold and 
                                        existing_data.get('content') != existing_data.get('raw_content')):
                                        log_emoji("⏩", f"Article déjà en cache avec contenu prétraité ({existing_content_size} chars)")
                                        should_process = False
                                    else:
                                        log_emoji("🔄", f"Article en cache mais contenu NON prétraité ({existing_content_size} chars), retraitement nécessaire")
                            except Exception as e:
                                log_emoji("⚠️", f"Erreur lecture cache existant: {e}, retraitement...", "extractor")
                        
                        if not should_process:
                            log_section_end("article_processing")
                            continue
                            
                        log_emoji("�", f"Traitement pour requête '{query}'")
                        log_emoji("🔗", f"URL: {bing_result['url']}")
                        log_emoji("📄", f"Description: {bing_result['description'][:100]}...")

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
                            log_emoji("❌", f"Article trop vieux : {bing_result['title']}")
                            log_section_end("article_processing")
                            continue

                        # Extraction du contenu de base
                        content, _ = browser_tool.read_website(articleFeed.link, articleFeed.publish_date)

                        if not ("access denied" in content.lower() or "error" in content.lower() or "radware" in content.lower() or "captcha" in content.lower()):
                            articleFeed.content = content
                            articleFeed.raw_content = content

                        # Processus de récupération du contenu via Selenium
                        # On passe browser_tool (déjà acquis) pour éviter une double acquisition du sémaphore
                        # articleFeed=None déclenche la branche "ancien appel" dans getSeleniumContent
                        tools_news_extractor.getSeleniumContent(
                            browser_tool,
                            articleFeed,
                            None,
                            local_model_name,
                            local_model_max_token,
                            local_api_base
                        )

                        # Processus de calcul des NER via Hugging Face
                        if articleFeed is not None and len(articleFeed.content) > 0:
                                tokenizer, model, ner_pipeline = NERTools.get_ner_tokenizer_model_pipeline()

                                # On extrait les entités nommées du contenu
                                ner_hf_json_object = NERTools.getNERFromContent(articleFeed, tokenizer, model, ner_pipeline, min_score_threshold=0.99)

                                # Libération des objets pour libérer la mémoire du GPU
                                del ner_pipeline
                                del model
                                del tokenizer
                                
                                for ner_elmt in ner_hf_json_object:
                                    if ner_elmt['entity_group'] == "PERSON":
                                        articleFeed.persons.append(ner_elmt['word'])
                                    elif ner_elmt['entity_group'] == "ORG":
                                        articleFeed.companies.append(ner_elmt['word'])
                                    elif ner_elmt['entity_group'] == "MISC":
                                        articleFeed.topics.append(ner_elmt['word'])

                                # ✨ PRÉTRAITEMENT INTELLIGENT AVANT SAUVEGARDE CACHE
                                log_section_start("🛠️", "Prétraitement du contenu", "preprocessing")
                                articleFeed = _apply_preprocessing_for_bing_extraction(articleFeed)
                                log_section_end("preprocessing")

                                # Sérialisation des feedback
                                log_section_start("🔄", "Sérialisation des feedbacks", "feedback_serialization")
                                articleFeed.accept = tools_feedback.serialize_feedback(cache_article_item_dir=site['cache_news_dir'], cache_classifier_dir=site['cache_classifier_dir'], articleFeed=articleFeed, add_or_exclude="1")
                                articleFeed.reject = tools_feedback.serialize_feedback(cache_article_item_dir=site['cache_news_dir'], cache_classifier_dir=site['cache_classifier_dir'], articleFeed=articleFeed, add_or_exclude="0")
                                log_section_end("feedback_serialization")
              
                                # Sauvegarde finale
                                log_section_start("💾", "Sauvegarde finale", "final_save")
                            
                                # Validation et sauvegarde finale
                                dumped_data = articleFeed.model_dump()
                                final_content_size = len(str(dumped_data.get('content', '')))
                            
                                log_emoji("📊", f"Contenu final: {final_content_size} chars")
                            
                                # Sauvegarde du fichier JSON
                                with open(cache_file_path, "w", encoding="utf-8") as jsonFile:
                                    json.dump(dumped_data, jsonFile, indent=4, ensure_ascii=False)
                            
                                log_emoji("✅", f"Sauvegarde terminée: {os.path.basename(cache_file_path)}")
                                log_section_end("final_save")

                        log_section_end("article_processing")
                        print("_____________________________")
                    except Exception as e:
                        log_emoji("❌", f"Erreur lors du traitement de l'article : {e}")
                        log_section_end("article_processing")
                        continue

                log_section_end("query_processing")
                
        finally:
            # Fermer Botasaurus manuellement (le browser_tool se ferme automatiquement via le context manager)
            browser_tool_botasaurus.close()

    log_section_end("site_processing")
    log_emoji("✅", f"Fin du traitement du site {site['blog_name']}")


def run():
    """Version thread-safe sans instance globale de navigateur."""
    
    with CONFIG_PATH_FILE.open("r", encoding="utf-8") as f:
        config = json.load(f)

    with CONFIG_FILTER_OUT_PATH_FILE.open("r", encoding="utf-8") as f:
        configFilterOut = json.load(f)

    # Plus besoin de browser_tool global, le pool gère tout
    for site in config["sites"]:
        run_site(site)

# Planification de l'exécution du script
schedule=True
minutesSchedule=90 # Temps une itération 1h50

if __name__ == "__main__":
    # Le logging unifié est automatiquement initialisé
    
    if schedule:
        # Si le script est exécuté en tant que tâche planifiée, on utilise un planificateur
        # pour exécuter la fonction run() toutes les xx minutes (par exemple, toutes les 10 minutes)
        print("Démarrage du planificateur...")
        # Fonction à exécuter toutes les xx minutes
        scheduler = BackgroundScheduler()

        # Dans ce cas le job démarre ou bout de minutes
        #scheduler.add_job(run_parallel, 'interval', minutes=minutesSchedule)

        # Force le 1er démarrage immédiatement
        scheduler.add_job(
            run_parallel,
            'interval',
            minutes=minutesSchedule,
            next_run_time=datetime.now()  # ✅ démarre immédiatement
        )        
        scheduler.start()

        # Garder le script vivant (sinon il se termine)
        try:
            while True:
                time.sleep(2)
        except (KeyboardInterrupt, SystemExit):
            scheduler.shutdown()    

    else:
        #run()
        #run_parallel()
        CONFIG_PATH_FILE=Path(os.getenv('CONFIG_PATH_FILE', '') )

        with CONFIG_PATH_FILE.open("r", encoding="utf-8") as f:
            config = json.load(f)

        site = config["sites"][0]
        run_site(site=site)

        #for site in config["sites"]:
        #    if(site["status"]):
        #        run_site(site=site)