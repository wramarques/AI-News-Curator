#!/usr/bin/env python

# conda create -n crewai python=3.12.9

# pip install crewai
# pip install python-dotenv
# pip install selenium webdriver-manager
# pip install apscheduler
# pip install feedparser

# pip install beautifulsoup4 lxml

# pip install google-api-python-client google-auth google-auth-oauthlib

# pip install markdown2
# pip install unidecode
# pip install termcolor
# pip install langchain
# pip install langchain_community
# pip install transformers

# pip install transformers

# Instalation pytorch
# Version de cuda
# nvcc --version
# Aller sur https://pytorch.org/get-started/locally/ et selectionner la bonne conifg pour avoir le pip adapté
# Voir sur cuda download pour installer la bonne version de cuda en conjonction avec celle de pytorch 
# pip3 install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128

# ⚠️ À placer TOUT EN HAUT de main.py
# Pour éviter les erreurs de compatibilité avec Litellm → suppression du paramètre "stop"
import buzz_weekly_crew.tools.patch_litellm  # adapte le chemin selon ton projet

import sys
import os
import json
from buzz_weekly_crew.tools import tools_project

import time
from datetime import datetime

from dotenv import load_dotenv
load_dotenv()

from pathlib import Path

# Import du système de logging hiérarchique unifié
from tools.unified_logging import log_emoji, log_section_start, log_section_end

# pip install apscheduler
from apscheduler.schedulers.background import BackgroundScheduler
import time

api_key = os.getenv('OPENAI_API_KEY')

# Pour la liste de flux RSS, pour une meilleure lisibilité dans le .env, on utilise une liste JSON
# que l'on charge en tant que liste Python puis on la transforme en chaîne de caractères pour l'environnement

# Afficher la clé API (ou un message si elle n'est pas définie)
if api_key:
    print(f"- API KEY exist")
else:
    print("La clé API n'est pas définie. Veuillez vérifier votre fichier .env.")

#print(f"- RSS_FEEDS={os.getenv('RSS_FEEDS', '')}")
#print(f"- MODEL={os.getenv("MODEL")}")

# Debug via Langtrace
#from langtrace_python_sdk import langtrace
#langtrace.init(api_key= os.getenv('LANGTRACE_API_KEY'))

from crewai import Crew, Process

from buzz_weekly_crew.crew import BuzzWeeklyCrew
from buzz_weekly_crew.tools import tools_time

def get_inputs():
    """Get common inputs from environment variables."""
    return {
        "rss_feeds": os.getenv('RSS_FEEDS', ''),
        "number_of_articles_from_each_feed": os.getenv('ARTICLES_PER_FEED', ''),
        "number_of_articles_to_keep": os.getenv('ARTICLES_TO_KEEP', ''),
        "blog_name": os.getenv('BLOG_NAME', ''),
        "delta_days": os.getenv('DELTA_DAYS', ''),
        "local_model_name": os.getenv('LOCAL_MODEL_NAME', ''),
        "local_model_max_token": os.getenv('LOCAL_MODEL_MAX_TOKEN', ''),
        "local_api_base" : os.getenv('LOCAL_API_BASE', ''), 
        "activate_crawl_content": os.getenv('ACTIVATE_CRAWL_CONTENT', ''),
        "revelant_topics": os.getenv('REVELANT_TOPICS', ''),
        "persona_target": os.getenv('PERSONA_TARGET', ''),
        "email_sender": os.getenv('email_sender', ''),
        "email_to": os.getenv('email_to', ''),
        "email_cc": os.getenv('email_cc', ''),        
    }


def run_parallel():
    """ 
    Fonction principale pour exécuter le script en parallèle.
    Elle charge la configuration des sites à partir d'un fichier JSON et exécute la fonction run_site pour chaque site.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    start_dt = datetime.now()
    start_ts = time.time()
    
    log_section_start("🚀", "Exécution parallèle principale", "main_parallel_execution")
    log_emoji("⏰", f"Début à {start_dt.strftime('%H:%M:%S')}")

    CONFIG_PATH_FILE=Path(os.getenv('CONFIG_PATH_FILE', '') )
    with CONFIG_PATH_FILE.open("r", encoding="utf-8") as f:
        config = json.load(f)

    log_emoji("📊", f"{len(config['sites'])} sites à traiter")
    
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
    log_section_end("main_parallel_execution")

def run_site(site):
    log_section_start("🏢", f"Exécution CrewAI pour {site['blog_name']}", "crewai_execution")
    
    if site['status']:
        PROJECT_ROOT = tools_project.find_project_root()
        site['cache_dir'] = str( PROJECT_ROOT / site['cache_dir'])
        site['cache_generated_dir'] =  str( PROJECT_ROOT / site['cache_generated_dir'])

        log_emoji("📂", f"Répertoires configurés")
        log_emoji("🤖", f"Modèle: {os.getenv('MODEL')}")

        # Méthode avec pipeline généralisé
        BuzzWeeklyCrew(
            MODEL=os.getenv('MODEL'), 
            API_BASE= os.getenv('API_BASE'),
            SITE=site
            ).crew().kickoff(inputs=site)
            
        log_emoji("✅", "Pipeline CrewAI terminé")
    else:
        log_emoji("❌", f"Site {site['blog_name']} désactivé")
    
    log_section_end("crewai_execution")

def run():
    
    CONFIG_PATH_FILE=Path(os.getenv('CONFIG_PATH_FILE', '') )
    with CONFIG_PATH_FILE.open("r", encoding="utf-8") as f:
        config = json.load(f)

    for site in config["sites"]:

        if site['status']:
            PROJECT_ROOT = tools_project.find_project_root()
            site['cache_dir'] = str( PROJECT_ROOT / site['cache_dir'])
            site['cache_generated_dir'] =  str( PROJECT_ROOT / site['cache_generated_dir'])
            site['cache_classifier_dir'] =  str( PROJECT_ROOT / site['cache_classifier_dir'])

            # Méthode avec pipeline généralisé
            BuzzWeeklyCrew(
                MODEL=os.getenv('MODEL'), 
                API_BASE= os.getenv('API_BASE'),
                SITE=site
                ).crew().kickoff(inputs=site)

# Planification de l'exécution du script toutes les x minutes
schedule=True
# Lancé toutes les 24 à l'heure indiqué dans get_next_iteration
minutesSchedule=60*6

# Première itération à :
from datetime import timedelta

dt = datetime.now() + timedelta(minutes=2)

next_datetime = tools_time.get_next_iteration(hour=dt.hour, minute=dt.minute)  # Démarre dans ~1 minute
#next_datetime = datetime.now()  # ✅ démarre immédiatement
print(f"Prochaine exécution à {next_datetime} puis toutes les {minutesSchedule} minutes.")  # Affichera quelque chose comme '2025-06-11 09:00'

if __name__ == "__main__":

    if schedule:
        # Si le script est exécuté en tant que tâche planifiée, on utilise un planificateur
        # pour exécuter la fonction run() toutes les xx minutes (par exemple, toutes les 10 minutes)
        print(f"✅ Démarrage du planificateur - next_run_time = {next_datetime}")

        # Fonction à exécuter toutes les xx minutes
        scheduler = BackgroundScheduler()

        scheduler.add_job(
            run_parallel
            ,'interval'
            ,minutes=minutesSchedule
            ,next_run_time=next_datetime
        )         
        
        scheduler.start()

        # Garder le script vivant (sinon il se termine)
        try:
            while True:
                time.sleep(2)
        except (KeyboardInterrupt, SystemExit):
            scheduler.shutdown()  
    else:
            run()
            #run_parallel()