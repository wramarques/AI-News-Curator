import requests
from bs4 import BeautifulSoup
from apscheduler.schedulers.background import BackgroundScheduler
import time
from datetime import datetime
import json
import os
from pathlib import Path
from tqdm import tqdm
import hashlib
from dotenv import load_dotenv
load_dotenv()

from buzz_weekly_crew.models import ArticleFeed
from buzz_weekly_crew.tools.browser_tools import BrowserTools, extraire_nom_site

# Import du système de logging hiérarchique unifié
from tools.unified_logging import log_emoji, log_section_start, log_section_end
from buzz_weekly_crew.tools import tools_litellm, tools_feedback, common_tools
from buzz_weekly_crew.tools.browser_pool import get_browser_instance
from scrapers.job_store import job_store
from scrapers.pg_log_handler import get_current_job_id

import buzz_weekly_crew.tools.tools_feed_extractor as FeedExtractorTools
from buzz_weekly_crew.tools import tools_time


def _cancel_requested() -> bool:
    job_id = get_current_job_id()
    return bool(job_id and job_store.is_cancel_requested(job_id))

def extract_mastodon_links(mastodon_url):
    """
    Utilise l'API Mastodon pour récupérer les posts d'un tag et extraire les liens externes.
    Retourne une liste de dictionnaires au format article interne.
    """
    # mastodon_url doit être du type https://mastodon.social/api/v1/timelines/tag/ml
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; WeeklyBuzzBot/1.0)"
    }
    resp = requests.get(mastodon_url, headers=headers)
    resp.raise_for_status()
    statuses = resp.json()
    articles = []
    for status in statuses:
        # Les liens externes sont dans status['card'] si présent
        card = status.get('card')
        if card and card.get('url'):
            article = {
                "external_url": card['url'],
                "post_content": status.get('content', ''),
                "post_date": status.get('created_at', None),
                "author": status.get('account', {}).get('display_name', ''),
                "post_url": status.get('url', ''),
                "title": card.get('title', ''),
                "description": card.get('description', ''),
            }
            articles.append(article)
    return articles


def run_site(site):
    log_section_start("🏢", f"Traitement du site Mastodon {site.get('blog_name', '')}", "site_processing")
    
    if site.get('status', True) == False:
        log_emoji("❌", f"Le site {site.get('blog_name', '')} est désactivé dans la configuration.")
        log_section_end("site_processing")
        return []
        
    mastodon_urls = site.get("mastodon_urls", "")
    if not mastodon_urls:
        log_emoji("❌", f"Aucun mastodon_urls pour le site {site.get('blog_name', '')}")
        log_section_end("site_processing")
        return []
    urls = []
    if isinstance(mastodon_urls, str):
        urls = [u.strip() for u in mastodon_urls.split(",") if u.strip()]
    elif isinstance(mastodon_urls, list):
        urls = mastodon_urls
    results = []
    cache_dir = site.get('cache_dir', 'cache')
    cache_hash_sent_dir = cache_dir
    #cache_news_dir = os.path.join(cache_dir, 'news')
    #cache_feeds_dir = os.path.join(cache_dir, 'feeds')
    cache_mastdodon_dir = os.path.join(cache_dir, 'mastodon')
    cache_classifier_dir = os.path.join(cache_dir, 'classifier')
    cache_article_item_dir = os.path.join(cache_dir, 'article_item')
    
    # Créer les répertoires de cache si nécessaire
    os.makedirs(cache_mastdodon_dir, exist_ok=True)
    os.makedirs(cache_classifier_dir, exist_ok=True)
    os.makedirs(cache_article_item_dir, exist_ok=True)
    
    log_emoji("📂", f"Répertoires cache initialisés")
    log_emoji("📊", f"{len(urls)} URLs Mastodon à traiter")
    
    local_model_name = site.get('local_model_name', '')
    local_model_max_token = site.get('local_model_max_token', 5000)
    local_api_base = site.get('local_api_base', '')
    #delta_days = site.get('delta_days', 3)
    HASH_DB_FILE = os.path.join(cache_hash_sent_dir, "sent_article_hashes.json")
    # Transforme la liste d'objets en set de strings (hashes)
    raw_hashes = common_tools.load_hash_db(HASH_DB_FILE)
    existing_hashes = set(e["id"] if isinstance(e, dict) and "id" in e else e for e in raw_hashes)
    
    # Utiliser le pool de navigateurs thread-safe
    site_config = {'blog_code': site.get('blog_code', 'MASTODON'), 'blog_name': site.get('blog_name', 'Mastodon Extractor')}
    
    with get_browser_instance(site_config) as browser_tool:
        countAddTotal = 1
        
        for url in urls:
            if _cancel_requested():
                log_emoji("🛑", "Annulation demandée, arrêt du traitement Mastodon")
                break

            log_section_start("🦣", f"Extraction Mastodon: {url}", "mastodon_extraction")
            
            try:
                ext_articles = extract_mastodon_links(url)
                log_emoji("📊", f"{len(ext_articles)} articles trouvés")
                
                for item in tqdm(ext_articles, desc=f"Traitement des articles Mastodon pour {site.get('blog_name', '')}"):
                    if _cancel_requested():
                        log_emoji("🛑", "Annulation demandée, arrêt de la boucle articles")
                        break

                    log_section_start("📄", f"Article: {item.get('title', 'Sans titre')[:50]}...", "article_processing")
                    
                    hash_key = hashlib.md5(item['external_url'].encode("utf-8")).hexdigest()
                    if hash_key in existing_hashes:
                        log_emoji("⏩", "Article déjà envoyé, on le saute")
                        log_section_end("article_processing")
                        continue
                    cache_file_path = os.path.join(cache_mastdodon_dir, f"{hash_key}.json")
                    
                    # Extraction du contenu de la page externe
                    log_emoji("🔗", f"Extraction: {item['external_url']}")
                    content, _ = browser_tool.read_website(item['external_url'], item.get('post_date', ''))
                    
                    if not ("access denied" in content.lower() or "error" in content.lower() or "radware" in content.lower() or "captcha" in content.lower()):
                        articleFeed = ArticleFeed(
                            title=item.get('title', ''),
                            link=item['external_url'],
                            description=item.get('description', ''),
                            publish_date=item.get('post_date', ''),
                            content=content,
                            hash=hash_key,
                            site_name=extraire_nom_site(item['external_url']),
                            persons=[],
                            companies=[],
                            topics=[],
                            source_name="mastodon",
                            source_query=url,
                            raw_content=content
                        )
                        # ✨ Prétraitement intelligent en amont pour optimiser CrewAI
                        log_section_start("🛠️", "Prétraitement du contenu", "preprocessing")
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
                                log_emoji("🚀", f"Prétraitement intelligent pour: {articleFeed.title[:50]}...")
                                articleFeed = preprocess_article_for_crew(
                                    article=articleFeed,
                                    enable_intelligent_processing=True
                                )
                            else:
                                log_emoji("📝", "Contenu court, pas de prétraitement nécessaire")
                                
                        except Exception as e:
                            log_emoji("⚠️", f"Erreur prétraitement, conserve original: {e}")
                        
                        # Fallback pour compatibilité avec ancien système (contenu très volumineux uniquement)
                        if len(str(articleFeed.content or "")) > thresholds["fallback_threshold"]:
                            try:
                                log_emoji("🔄", f"Fallback résumé simple pour contenu très long ({len(articleFeed.content)} chars)")
                                summary = tools_litellm.litellm_summarize_text(
                                    articleFeed.content, 
                                    model_name=local_model_name, 
                                    model_window_size=local_model_max_token,
                                    base_url=local_api_base
                                )
                                if summary and "can't summarize" not in summary:
                                    articleFeed.content = summary
                                    log_emoji("📝", f"Article résumé (fallback simple): {len(summary)} caractères")
                            except Exception as fallback_error:
                                log_emoji("❌", f"Erreur résumé simple: {fallback_error}")
                        
                        log_section_end("preprocessing")
                        
                        # Sérialisation des feedbacks
                        log_section_start("🔄", "Sérialisation des feedbacks", "feedback_serialization")
                        articleFeed.accept = tools_feedback.serialize_feedback(cache_article_item_dir=cache_article_item_dir, cache_classifier_dir=cache_classifier_dir, articleFeed=articleFeed, add_or_exclude="1")
                        articleFeed.reject = tools_feedback.serialize_feedback(cache_article_item_dir=cache_article_item_dir, cache_classifier_dir=cache_classifier_dir, articleFeed=articleFeed, add_or_exclude="0")
                        log_section_end("feedback_serialization")
                        
                        # Sauvegarde finale
                        log_section_start("💾", "Sauvegarde finale", "final_save")
                        with open(cache_file_path, "w", encoding="utf-8") as jsonFile:
                            json.dump(articleFeed.model_dump(), jsonFile, indent=4, ensure_ascii=False)
                        log_emoji("✅", f"Article {countAddTotal} ajouté: {articleFeed.title[:50]}...")
                        log_section_end("final_save")
                        
                        countAddTotal += 1
                        results.append(articleFeed)
                        log_section_end("article_processing")
                    else:
                        log_emoji("⚠️", f"Contenu exclu → accès bloqué ou erreur pour {item['external_url']}")
                        log_section_end("article_processing")
            except Exception as e:
                log_emoji("❌", f"Erreur extraction Mastodon pour {url}: {e}")
            finally:
                log_section_end("mastodon_extraction")
        
        log_section_end("site_processing")
        log_emoji("✅", f"Traitement terminé - {len(results)} articles ajoutés")
        return results

def run_parallel():
    start_dt = datetime.now()
    start_ts = time.time()
    
    log_section_start("🚀", "Exécution parallèle des extracteurs Mastodon", "parallel_execution")
    log_emoji("⏰", f"Début à {start_dt.strftime('%H:%M:%S')}")

    CONFIG_PATH_FILE = Path(os.getenv('CONFIG_PATH_FILE', ''))
    with CONFIG_PATH_FILE.open("r", encoding="utf-8") as f:
        config = json.load(f)

    results = []
    from concurrent.futures import ThreadPoolExecutor, as_completed
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = {executor.submit(run_site, site): site for site in config.get("sites", [])}
        for future in as_completed(futures):
            try:
                result = future.result()
                results.extend(result)
            except Exception as e:
                log_emoji("❌", f"Erreur pour {futures[future]['blog_name']}: {e}")

    end_dt = datetime.now()
    end_ts = time.time()
    elapsed = end_ts - start_ts
    
    log_emoji("⏰", f"Fin à {end_dt.strftime('%H:%M:%S')}")
    log_emoji("⏱️", f"Durée totale : {tools_time.format_hms(elapsed)}")
    log_emoji("📊", f"Total d'articles traités : {len(results)}")
    log_section_end("parallel_execution")

# Planification de l'exécution du script
schedule = True
minutesSchedule = 60 * 1

if __name__ == "__main__":
    if schedule:
        print("Démarrage du planificateur...")
        scheduler = BackgroundScheduler()
        #scheduler.add_job(run_parallel, 'interval', minutes=minutesSchedule)
        scheduler.add_job(
            run_parallel,
            'interval',
            minutes=minutesSchedule,
            next_run_time=datetime.now()  # ✅ démarre immédiatement
        )        
        scheduler.start()
        try:
            while True:
                time.sleep(2)
        except (KeyboardInterrupt, SystemExit):
            scheduler.shutdown()    
    else:
        CONFIG_PATH_FILE=Path(os.getenv('CONFIG_PATH_FILE', ''))
        with CONFIG_PATH_FILE.open("r", encoding="utf-8") as f:
            config = json.load(f)

        #site = config["sites"][0]
        #run_site(site=site)

        for site in config["sites"]:
            if(site.get("status", True)):
                run_site(site=site)
