# pip install serpapi google-search-results

# ######################
# Serp API
# https://serpapi.com/
# 100 credits gratuits par mois
# Pas d'achat de crédits, abonnement mensuel (75$ par mois poour 5000 requêtes)
# 0.015 € /requête
# Dans les fonctionnalités: pas de limite de date sur la recherche
# ######################

import requests
from bs4 import BeautifulSoup
from apscheduler.schedulers.background import BackgroundScheduler
import time
from datetime import datetime, timedelta, timezone
import json
import os

from urllib.parse import quote_plus,urlencode

from buzz_weekly_crew.models import ArticleFeed
from buzz_weekly_crew.tools import tools_project
from buzz_weekly_crew.tools import browser_tools as BrowserTools
from buzz_weekly_crew.tools.browser_tools import extraire_nom_site
from buzz_weekly_crew.tools import tools_ner as NERTools
from buzz_weekly_crew.tools import common_tools
from buzz_weekly_crew.tools import tools_time
from buzz_weekly_crew.tools import tools_news_extractor

import hashlib

from buzz_weekly_crew.tools.browser_tools import BrowserTools
from buzz_weekly_crew.tools import tools_litellm
from pathlib import Path
from serpapi import GoogleSearch
from tools.unified_logging import log_emoji, log_section_start, log_section_end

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

def _apply_preprocessing_for_serp_extraction(articleFeed: ArticleFeed) -> ArticleFeed:
    """
    Applique le prétraitement intelligent avant la sauvegarde dans le cache.
    
    Args:
        articleFeed: L'article à prétraiter
        
    Returns:
        ArticleFeed: L'article prétraité
    """
    try:
        from tools.tools_summarize import preprocess_article_for_crew, get_size_thresholds
        
        # Récupérer les seuils depuis les variables d'environnement
        thresholds = get_size_thresholds()
        
        # Vérifier si un traitement intelligent est nécessaire
        needs_processing = (
            len(str(articleFeed.title or "")) > thresholds["title_threshold"] or
            len(str(articleFeed.description or "")) > thresholds["description_threshold"] or 
            len(str(articleFeed.content or "")) > thresholds["content_threshold"]
        )
        
        if needs_processing:
            log_emoji("🚀", f"Prétraitement intelligent SERP API pour: {articleFeed.title[:50]}...")
            articleFeed = preprocess_article_for_crew(
                article=articleFeed,
                enable_intelligent_processing=True
            )
        else:
            log_emoji("📝", "Contenu court, pas de prétraitement nécessaire")
            
    except Exception as e:
        log_emoji("⚠️", f"Erreur prétraitement SERP API, conserve original: {e}")
    
    return articleFeed
CONFIG_FILTER_OUT_PATH_FILE=Path(os.getenv('CONFIG_FILTER_OUT_PATH_FILE', '') )

def serpapi_googlenews_scrap(query, search_period : Search_Period_Bing, delta_days=2, filter_out=None, serp_api_key=None):
    """
            On exclut les articles déjà traités
            On exclut les articles dont les domaines sont dans le filtre de la config
            On exclut les articles trop vieux (delta_days)
    """

    params = {
    "engine": "google_news",
    "gl": "fr",
    "hl": "fr",
    "q": query,
    "api_key": serp_api_key,
    "no_cache": False,  # Pas de cache pour ne pas décompter du crédit SerpAPI
    "num": 10,  # Nombre de résultats à récupérer
    }

    search = GoogleSearch(params)
    results = search.get_dict()
    news_results = results["news_results"]

    articles = []

    for news in news_results:
        position = news.get('position')
        title = news.get('title')
        description = news.get('snippet','')
        source = news.get('source', {})
        source_title = source.get('title')
        source_name = source.get('name')
        authors = source.get('authors', [])
        url = news.get('link')
        date_serp = news.get('date')

        filter_out_sites = filter_out.get("filter_out_sites", [])

        excludeURl = False
        if common_tools.should_exclude_url(url, filter_out_sites):
            log_emoji("❌", f"URL à exclure (domaine dans le filtre de config) : {url}")
            excludeURl = True
        else:
            log_emoji("✅", f"URL autorisée : {url}")

        publish_date = tools_time.date_to_iso(date_str=date_serp, include_timezone=True)

        if(BrowserTools.date_diff_exceeds_rss(publish_date,delta_days) and not excludeURl):
            articles.append({
                "title": title,
                "url": url,
                "description": description,
                "publish_date": publish_date,
                "source_name": "bingsearch",
                "source_query": query
            })
        else: 
            log_emoji("❌", f"URL exclue car trop ancienne {publish_date} pour {url}")

        log_emoji("📋", "______________________________")

    return articles

def run_parallel():

    start_dt = datetime.now()
    start_ts = time.time()
    log_section_start("🚀", "Extraction SERP API Parallel", "serp_parallel")
    log_emoji("✅", f"Début du run_parallel à {start_dt.strftime('%H:%M:%S')}")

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
                log_emoji("❌", f"SERP API Run Parallel : Erreur pour {futures[future]}: {e}")

    end_dt = datetime.now()
    end_ts = time.time()
    elapsed = end_ts - start_ts
    log_emoji("📊", "____________________________________")
    log_emoji("✅", f"Début du run_parallel serp_api_extractor à {start_dt.strftime('%H:%M:%S')}")
    log_emoji("✅", f"Fin du run_parallel à {end_dt.strftime('%H:%M:%S')}")
    log_emoji("⏱", f"Durée totale : {tools_time.format_hms(elapsed)}")
    log_section_end("serp_parallel")

def run_site(site):

    if site['status'] == False:
        log_emoji("❌", f"Le site {site['blog_name']} est désactivé dans la configuration.")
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

    # ▶️ Exemple
    splitQuery = site['revelant_news_topics'].split(",")

    # Processus de récupération du contenu via Selenium
    browser_tool = BrowserTools()  # ⬅️ Crée une instance avec son propre browser

    for query in splitQuery:

        # Récupération des articles de la recherche Bing des dernières 24 heures.
        # On exclut les articles déjà traités
        # On exclut les articles dont les domaines sont dans le filtre de la config
        # On exclut les articles trop vieux (delta_days)
        serpapi_results = serpapi_googlenews_scrap(query, search_period=Search_Period_Bing.SEPT_JOURS, delta_days=site['delta_days'], filter_out=matching_filter_out, serp_api_key=os.getenv('SERP_API_KEY', '') )

        log_section_start("🔍", f"Traitement des résultats pour {site['blog_name']}", "serp_results")
        for serpapi_result in serpapi_results:

            # Compute unique hash based on link
            hash_key = hashlib.md5(serpapi_result['url'].encode("utf-8")).hexdigest()

            cache_file_path = os.path.join(site['cache_news_dir'], f"{hash_key}.json")

            articleFeed=None
            # Vérifier si le cache existe pour cet article
            try:
                if not os.path.exists(cache_file_path):

                    log_emoji("🔍", f"For query {query} - Site {site['blog_name']}")
                    log_emoji("📰", serpapi_result['title'])
                    log_emoji("🔗", serpapi_result['url'])
                    log_emoji("📄", serpapi_result['description'])

                    articleFeed= ArticleFeed(
                        title=serpapi_result['title'],
                        link=serpapi_result['url'],
                        description=serpapi_result['description'],
                        publish_date=serpapi_result['publish_date'],
                        content="",
                        hash=hash_key,
                        site_name=extraire_nom_site(serpapi_result['url']),
                        persons=[],
                        companies=[],
                        topics=[],
                        source_name=serpapi_result['source_name'],
                        source_query=serpapi_result['source_query']
                        )
                    
                    # La date de publication est récupéréee directement à partir du scrap de la page Bing 
                    # Cela permet d'exclure directement les articles trop vieux sans avoir à extraitre le contenu
                    # Retour de la date de publication si possible de l'extraire du contenu sinon date actuelle pour passe le relais au scrap Selenium
                    content, _ =BrowserTools.read_website(articleFeed.link, articleFeed.publish_date)

                    if not BrowserTools.date_diff_exceeds_rss(articleFeed.publish_date, site['delta_days']):
                        log_emoji("❌", f"Article trop vieux : {serpapi_result['title']}")
                        continue

                    if not ("access denied" in content.lower() or "error" in content.lower() or "radware" in content.lower() or "captcha" in content.lower() ):
                        articleFeed.content = content
                        articleFeed.raw_content = content  # Pour le debug, conserver le contenu brut

                    # Processus de récupération du contenu via Selenium
                    tools_news_extractor.getSeleniumContent(browser_tool, articleFeed, local_model_name, local_model_max_token, local_api_base)        

                    # Processus de calcul des NER via Hugging Face
                    if( articleFeed is not None and len(articleFeed.content)>0):
                        tokenizer, model, ner_pipeline =NERTools.get_ner_tokenizer_model_pipeline()

                        # On extrait les entités nommées du contenu
                        ner_hf_json_object= NERTools.getNERFromContent(articleFeed, tokenizer, model, ner_pipeline, min_score_threshold=0.99)

                        # Libération des objets pour libérer la mémoire du GPU
                        del ner_pipeline
                        del model
                        del tokenizer

                        # Libération mémoire GPU si dispo
                        #if torch.cuda.is_available():
                        #    torch.cuda.empty_cache()
                        #    print("✅ Mémoire GPU libérée avec torch.cuda.empty_cache()")
                        #else:
                        #    print("ℹ️ GPU non disponible, aucune libération de mémoire CUDA nécessaire.")
                        
                        for ner_elmt in ner_hf_json_object:
                            if ner_elmt['entity_group'] == "PERSON":
                                articleFeed.persons.append(ner_elmt['word'])
                            elif ner_elmt['entity_group'] == "ORG":
                                articleFeed.companies.append(ner_elmt['word'])
                            elif ner_elmt['entity_group'] == "MISC":
                                articleFeed.topics.append(ner_elmt['word'])
                    
                    # ✨ Prétraitement intelligent avant sauvegarde cache
                    articleFeed = _apply_preprocessing_for_serp_extraction(articleFeed)
                    
                    # Sauvegarder dans le cache
                    with open(cache_file_path, "w", encoding="utf-8") as jsonFile:
                        json.dump(articleFeed.model_dump(), jsonFile, indent=4, ensure_ascii=False)
                else:
                    log_emoji("⏩", "Article déjà en cache, on le passe")

                log_emoji("📋", "_____________________________")
            except Exception as e:
                log_emoji("❌", f"Erreur lors de la lecture du fichier cache {cache_file_path} : {e}")
                continue

    browser_tool.close()

    log_section_end("serp_results")
    log_emoji("✅", "Fin du run_site")

def run():
    
    with CONFIG_PATH_FILE.open("r", encoding="utf-8") as f:
        config = json.load(f)

    with CONFIG_FILTER_OUT_PATH_FILE.open("r", encoding="utf-8") as f:
        configFilterOut = json.load(f)

    browser_tool = BrowserTools()  # ⬅️ Crée une instance avec son propre browser

    for site in config["sites"]:
        run_site(site)

    browser_tool.close()

# Planification de l'exécution du script
schedule=False
minutesSchedule=120 # Temps une itération 1h50

if __name__ == "__main__":

    if schedule:
        # Si le script est exécuté en tant que tâche planifiée, on utilise un planificateur
        # pour exécuter la fonction run() toutes les xx minutes (par exemple, toutes les 10 minutes)
        log_emoji("🚀", "Démarrage du planificateur...")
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

        #site = config["sites"][0]
        for site in config["sites"]:
            if(site["status"]):
                run_site(site=site)
