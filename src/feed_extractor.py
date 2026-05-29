import requests
from bs4 import BeautifulSoup
from apscheduler.schedulers.background import BackgroundScheduler
import time
from datetime import datetime, timedelta, timezone
import json
import os
import re
from bs4 import BeautifulSoup

from tqdm import tqdm
import hashlib
from pathlib import Path

import buzz_weekly_crew.tools.tools_feed_extractor as FeedExtractorTools

# Import du système de logging hiérarchique unifié
from tools.unified_logging import log_emoji, log_section_start, log_section_end
from buzz_weekly_crew.tools import tools_time

from dotenv import load_dotenv
load_dotenv()

from pathlib import Path

def run_parallel():
    """ 
    Fonction principale pour exécuter le script en parallèle.
    Elle charge la configuration des sites à partir d'un fichier JSON et exécute la fonction run_site pour chaque site.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    start_dt = datetime.now()
    start_ts = time.time()
    
    log_section_start("🚀", "Exécution parallèle des extracteurs de flux", "parallel_execution")
    log_emoji("⏰", f"Début à {start_dt.strftime('%H:%M:%S')}")

    CONFIG_PATH_FILE=Path(os.getenv('CONFIG_PATH_FILE', '') )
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
                log_emoji("❌", f"Erreur pour {futures[future]['blog_name']}: {e}")

    end_dt = datetime.now()
    end_ts = time.time()
    elapsed = end_ts - start_ts

    log_emoji("⏰", f"Fin à {end_dt.strftime('%H:%M:%S')}")
    log_emoji("⏱️", f"Durée totale : {tools_time.format_hms(elapsed)}")
    log_section_end("parallel_execution")

def run_site(site):
    log_section_start("🏢", f"Traitement du site {site['blog_name']}", "site_processing")
    
    if(not site['status'] ):
        log_emoji("❌", f"Le site {site['blog_name']} n'est pas activé dans le fichier de configuration.")
        log_section_end("site_processing")
        return

    os.makedirs(site['cache_feeds_dir'], exist_ok=True)    
    log_emoji("📂", f"Répertoire cache initialisé: {site['cache_feeds_dir']}")

    log_section_start("📡", "Extraction des flux RSS", "feeds_extraction")
    
    result_json = FeedExtractorTools.get_articles_feeds_extractor(
        rss_feeds=site['rss_feeds'],
        articles_extract_by_feed=int(site['number_of_articles_extract_from_each_feed']),
        delta_days=int(site['delta_days']),
        local_model_name=site['local_model_name'],
        local_model_max_token=int(site['local_model_max_token']),
        local_api_base=site['local_api_base'],
        cache_dir=site['cache_dir'],
        cache_hash_sent_dir=site['cache_hash_sent_dir'],
        cache_news_dir=site['cache_news_dir'],
        cache_feeds_dir=site['cache_feeds_dir'],
        cache_classifier_dir=site['cache_classifier_dir'],
        cache_article_item_dir= site['cache_news_dir']
    )

    log_section_end("feeds_extraction")
    log_section_end("site_processing")
    log_emoji("✅", f"Fin du traitement du site {site['blog_name']}")
    return result_json

# Planification de l'exécution du script
schedule=True
minutesSchedule=60*1 # Temps global 38min

if __name__ == "__main__":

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
        # Si le script n'est pas exécuté en tant que tâche planifiée, on l'exécute directement
        #run_parallel()

        if True:
            CONFIG_PATH_FILE=Path(os.getenv('CONFIG_PATH_FILE', '') )

            with CONFIG_PATH_FILE.open("r", encoding="utf-8") as f:
                config = json.load(f)

            #site = config["sites"][0]
            #run_site(site=site)
            for site in config["sites"]:
                if(site["status"]):
                    run_site(site=site)
