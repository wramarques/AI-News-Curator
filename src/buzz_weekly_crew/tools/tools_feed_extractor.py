"""
Version refactorisée de tools_feed_extractor.py avec le Browser Pool Manager.
"""

from bs4 import BeautifulSoup
import json
import os

from tqdm import tqdm
import hashlib

# Import du système de logging unifié
from tools.unified_logging import log_emoji, log_section_start, log_section_end

from buzz_weekly_crew.models import ArticlesFeeds
from buzz_weekly_crew.models import ArticleFeed
from buzz_weekly_crew.tools.browser_tools import BrowserTools
from buzz_weekly_crew.tools.browser_tools import extraire_nom_site
from buzz_weekly_crew.tools import tools_litellm
from buzz_weekly_crew.tools import common_tools
from buzz_weekly_crew.tools import tools_feedback

# Import du gestionnaire de pool de navigateurs
from buzz_weekly_crew.tools.browser_pool import get_browser_instance
from scrapers.job_store import job_store
from scrapers.pg_log_handler import get_current_job_id


def _cancel_requested() -> bool:
    job_id = get_current_job_id()
    return bool(job_id and job_store.is_cancel_requested(job_id))


def get_articles_feeds_extractor(
    rss_feeds: str,  
    articles_extract_by_feed: int = 3, 
    delta_days: int = 3, 
    local_model_name: str = "", 
    local_model_max_token: int = 5000, 
    local_api_base: str = "", 
    cache_dir: str = "", 
    cache_hash_sent_dir: str = "", 
    cache_news_dir: str = "", 
    blog_code: str = "", 
    cache_feeds_dir: str = "", 
    cache_classifier_dir: str = "", 
    cache_article_item_dir: str = ""
) -> str:
    """
    Extract articles from RSS feeds provided in a comma-separated string.
    
    Cette version utilise le Browser Pool Manager pour une gestion thread-safe
    des instances de navigateur Selenium.
    
    Parameters:
        - rss_feeds : list of feeds
        - articles_by_feed : number of articles to extract from feed
        - delta_days : only articles published in the last delta_days days are extracted
        - local_model_name : name of the local model to use for summarization
        - local_model_max_token : max token for the local model to use for summarization
        - local_api_base : base URL for the local API to use for summarization
        - cache_dir : directory to store the cache files
        - cache_hash_sent_dir : directory where are stored hash files already sent
        - cache_news_dir : directory where are stored news files
        - blog_code: code of the blog to use  
        - cache_classifier_dir: directory where are stored files for classification model
        - cache_article_item_dir : directory where are store json scrap content
        
    Return ArticlesFeeds instance with the content populated.
    """
    all_articles = ArticlesFeeds(title="", description="", sources=[])

    rss_feeds = [feed.strip() for feed in rss_feeds.strip().split(',')]

    HASH_DB_FILE = os.path.join(cache_hash_sent_dir, "sent_article_hashes.json")
    existing_hashes = common_tools.load_hash_db(HASH_DB_FILE)

    # Utiliser le pool de navigateurs pour toute la session d'extraction
    # Ceci garantit une instance par thread et une gestion robuste des sessions
    log_section_start("📡", "Extraction RSS Feeds", "feed_extraction")
    
    # Diagnostic du browser pool
    from buzz_weekly_crew.tools.browser_pool import browser_pool
    browser_pool.log_pool_status()
    
    with get_browser_instance({'blog_code': blog_code or 'FEED_EXTRACTOR'}) as browser_tool:
        countAddTotal = 1
        
        for feed in rss_feeds:
            if _cancel_requested():
                log_emoji("🛑", "Annulation demandée, arrêt de l'extraction RSS")
                break

            countAddFeed = 1
            try:
                log_emoji("📡", f"Traitement du flux RSS: {feed}")
                subsetElementsFeed = browser_tool.get_article_links(feed, articles_extract_by_feed)
                
                for elementFeed in tqdm(subsetElementsFeed, 
                                       desc=f"[⏬] Loading articles for feed {feed} and get {articles_extract_by_feed} elements"):
                    if _cancel_requested():
                        log_emoji("🛑", "Annulation demandée, arrêt de la boucle articles RSS")
                        break

                    # Compute unique hash based on link
                    hash_key = hashlib.md5(elementFeed.link.encode("utf-8")).hexdigest()

                    if hash_key in existing_hashes:
                        log_emoji("⏩", "Article déjà envoyé, on le saute")
                        continue

                    cache_file_path = os.path.join(cache_feeds_dir, f"{hash_key}.json")

                    dateContent = (elementFeed.pubDate if 'pubDate' in elementFeed 
                                 else elementFeed.published if 'published' in elementFeed 
                                 else elementFeed.updated)

                    if BrowserTools.date_diff_exceeds_rss(dateContent, delta_days):
                        articleFeed = _process_single_article(
                            elementFeed, 
                            cache_file_path,
                            browser_tool,
                            local_model_name,
                            local_model_max_token,
                            local_api_base,
                            cache_article_item_dir,
                            feed  # Passer l'URL du feed au lieu du blog_code
                        )
                        
                        if articleFeed:
                            all_articles.sources.append(articleFeed)
                            log_emoji("➕", f"Append element- {countAddFeed} added for {feed} / {articleFeed.title} - Total added : {countAddTotal}")
                            countAddTotal += 1
                            countAddFeed += 1
                    else:
                        log_emoji("⚠️", f"Content exclude → Date Diff : {BrowserTools.date_diff_exceeds_rss(dateContent, delta_days)} > delta_days : {delta_days}")
                        
            except Exception as e:
                log_emoji("❌", f"Erreur lors du traitement du flux {feed}: {e}")
                continue
    
    log_section_end("feed_extraction")
    return all_articles.model_dump_json()


def _process_single_article(
    elementFeed, 
    cache_file_path,
    browser_tool,
    local_model_name,
    local_model_max_token,
    local_api_base,
    cache_article_item_dir,
    feed_url
) -> ArticleFeed:
    """
    Traite un seul article avec gestion du cache et extraction de contenu.
    """
    jsonObj = None
    articleFeed = None

    # Vérifier si le cache existe pour cet article
    try:
        if os.path.exists(cache_file_path):
            with open(cache_file_path, "r", encoding="utf-8") as jsonFile:
                jsonObj = json.load(jsonFile)
                if jsonObj is not None:
                    articleFeed = ArticleFeed.model_validate(jsonObj)
                    log_emoji("💾", f"Article chargé depuis le cache: {articleFeed.title}")
                    return articleFeed
    except Exception as e:
        log_emoji("❌", f"Erreur lors de la lecture du fichier cache {cache_file_path} : {e}")

    # Si le cache n'existe pas ou est vide, on le crée
    if jsonObj is None:
        try:
            # Converting the article to a JSON string
            articleFeed = ArticleFeed(
                title=elementFeed.title,
                link=elementFeed.link,
                description=elementFeed.description,
                publish_date=elementFeed.pubDate if 'pubDate' in elementFeed else elementFeed.updated,
                content="",
                hash=hashlib.md5(elementFeed.link.encode("utf-8")).hexdigest(),
                site_name=extraire_nom_site(elementFeed.link),
                persons=[],
                companies=[],
                topics=[],  # Remplace 'misc'
                source_name="feed",  # Type de source : feed RSS
                source_query=feed_url  # URL complète du feed RSS
            )

            # Extraction du contenu depuis l'URL via requests simples d'abord
            content, publish_date = browser_tool.read_website(articleFeed.link, articleFeed.publish_date)
            
            if content and len(content) > 50:  # Si on a du contenu substantiel
                articleFeed.content = content
                articleFeed.raw_content = content
                articleFeed.publish_date = publish_date
                
                # Extraction avancée via Selenium si nécessaire
                _enhance_article_with_selenium(articleFeed, browser_tool, local_model_name, local_model_max_token, local_api_base)
                
                # ✨ PRÉTRAITEMENT INTELLIGENT AVANT SAUVEGARDE CACHE
                articleFeed = _apply_preprocessing_before_cache(articleFeed)
                
                # Sauvegarder dans le cache
                _save_article_to_cache(articleFeed, cache_file_path, cache_article_item_dir)
                
                log_emoji("✅", f"Article traité et mis en cache: {articleFeed.title}")
                return articleFeed
            else:
                log_emoji("❌", f"Contenu insuffisant pour l'article: {articleFeed.title}")
                return None
                
        except Exception as e:
            log_emoji("❌", f"Erreur lors du traitement de l'article {elementFeed.title}: {e}")
            return None

    return articleFeed


def _enhance_article_with_selenium(articleFeed, browser_tool, local_model_name, local_model_max_token, local_api_base):
    """
    Améliore le contenu de l'article avec Selenium si nécessaire.
    """
    contentGetBySelenium = False
    
    # Vérifier si on a besoin d'une extraction Selenium
    if (
        (len(articleFeed.content) <= 20) or
        "access denied" in articleFeed.content.lower() or
        "error" in articleFeed.content.lower() or
        "radware" in articleFeed.content.lower() or
        "captcha" in articleFeed.content.lower()
    ):
        log_section_start("🕸️", f"Extraction Selenium: {articleFeed.title[:50]}...", "selenium_extraction")
        try:
            log_emoji("🕸️", f"Tentative de scrap via Selenium pour - {articleFeed.link}")
            html_source = browser_tool.get_content_from_url_selenium(articleFeed.link)
            
            if html_source:
                # Parser le HTML et nettoyer
                soup = BeautifulSoup(html_source, "html.parser", from_encoding="utf-8")
                
                # Nettoyage du DOM
                _clean_html_content(soup)
                
                # Extraire le texte nettoyé
                text_content = soup.get_text(separator='\n', strip=True)
                articleFeed.content = text_content
                contentGetBySelenium = True
                log_section_end("selenium_extraction")
                
        except Exception as e:
            log_emoji("❌", f"Erreur lors de l'extraction Selenium: {e}")
            log_section_end("selenium_extraction")

    # Note: Le prétraitement intelligent est maintenant appliqué avant la sauvegarde cache
    # via _apply_preprocessing_before_cache() pour optimiser le workflow


def _clean_html_content(soup):
    """
    Nettoie le contenu HTML en supprimant les éléments indésirables.
    """
    # Supprimer par identifiants spécifiques
    for element in soup.find_all(lambda tag: tag.get('id') in ['didomi-host']):
        element.decompose()

    # Supprimer les éléments de navigation
    for element in soup.find_all(lambda tag: tag.name in ['header', 'footer', 'nav']):
        element.decompose()

    # Supprimer par classes spécifiques
    for element in soup.find_all(class_=lambda x: x in ['agfHeader', 'agfFooter']):
        element.decompose()

    # Suppression par balises
    tags_to_search = ['header', 'footer', 'nav']
    for element in soup.find_all(lambda tag: tag.name and tag.name.lower() in tags_to_search):
        element.decompose()

    # Suppression par classes partielles
    classes_to_search = ['header', 'footer', 'breadcrumb', 'tags', 'aside', 'panel', 'event', 'pub', 'ads', 'page-below', 'social', 'date', 'avatar']
    for element in soup.find_all(class_=lambda x: x and any(cls.lower() in x.lower() for cls in classes_to_search)):
        element.decompose()

    # Suppression par IDs partiels
    ids_to_search = ['didomi']
    for element in soup.find_all(lambda tag: tag.get('id') and any(id_search.lower() in tag.get('id').lower() for id_search in ids_to_search)):
        element.decompose()


def _apply_preprocessing_before_cache(articleFeed):
    """
    Applique le prétraitement intelligent avant la sauvegarde en cache.
    Cela optimise l'article pour CrewAI tout en conservant les versions raw.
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
            log_section_start("🛠️", "Prétraitement intelligent avant cache", "preprocessing")
            log_emoji("🚀", f"Prétraitement intelligent avant cache pour: {articleFeed.title[:50]}...")
            
            # Appliquer le prétraitement intelligent
            processed_article = preprocess_article_for_crew(
                article=articleFeed,
                enable_intelligent_processing=True
            )
            
            log_section_end("preprocessing")
            return processed_article
        else:
            log_emoji("📝", "Contenu court, pas de prétraitement nécessaire")
            return articleFeed
            
    except Exception as e:
        log_emoji("⚠️", f"Erreur prétraitement avant cache, conserve original: {e}")
        return articleFeed


def _save_article_to_cache(articleFeed, cache_file_path, cache_article_item_dir):
    """
    Sauvegarde l'article dans le cache.
    """
    try:
        # Sauvegarder dans le cache principal
        with open(cache_file_path, "w", encoding="utf-8") as jsonFile:
            json.dump(articleFeed.model_dump(), jsonFile, indent=4, ensure_ascii=False)

        # Sauvegarder également dans le répertoire des articles si spécifié
        if cache_article_item_dir and os.path.exists(cache_article_item_dir):
            item_cache_path = os.path.join(cache_article_item_dir, f"{articleFeed.hash}.json")
            with open(item_cache_path, "w", encoding="utf-8") as jsonFile:
                json.dump(articleFeed.model_dump(), jsonFile, indent=4, ensure_ascii=False)
                
    except Exception as e:
        log_emoji("❌", f"Erreur lors de la sauvegarde du cache: {e}")