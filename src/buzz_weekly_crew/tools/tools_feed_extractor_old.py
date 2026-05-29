from bs4 import BeautifulSoup
import json
import os

from tqdm import tqdm
import hashlib

from buzz_weekly_crew.models import ArticlesFeeds
from buzz_weekly_crew.models import ArticleFeed
from buzz_weekly_crew.tools.browser_tools import BrowserTools
from buzz_weekly_crew.tools.browser_tools import extraire_nom_site
from buzz_weekly_crew.tools import tools_litellm
from buzz_weekly_crew.tools import common_tools
from buzz_weekly_crew.tools import tools_feedback

# Import du gestionnaire de pool de navigateurs
from buzz_weekly_crew.tools.browser_pool import get_browser_instance

def get_articles_feeds_extractor(rss_feeds: str,  articles_extract_by_feed: int = 3, delta_days: int =3, local_model_name : str ="", local_model_max_token : int =5000, local_api_base: str="", cache_dir :str="", cache_hash_sent_dir :str="", cache_news_dir : str ="", blog_code: str= "", cache_feeds_dir:str ="", cache_classifier_dir:str="", cache_article_item_dir: str="" ) -> str:
    """
    Extract articles from RSS feeds provided in a comma-separated string.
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

    # Crée une copie mutable de l’ensemble (set) de hash existants
    # Ce updated_hashes sera modifié pendant le run :
    #  on y ajoute tous les nouveaux hash d’articles
    # à la fin du run, on sauvegarde cette nouvelle version dans le fichier .json
    # 🎯 But : permettre d’ajouter les nouveaux articles traités sans toucher au set original.
    # → L'jout est géré dans le main par la sélection des articles
    #import copy
    #updated_hashes = copy.deepcopy(existing_hashes)

    # Utiliser le pool de navigateurs pour toute la session d'extraction
    with get_browser_instance({'blog_code': blog_code or 'FEED_EXTRACTOR'}) as browser_tool:
        countAddTotal=1
        for feed in rss_feeds:
            countAddFeed=1
            try:
                subsetElementsFeed = browser_tool.get_article_links(feed, articles_extract_by_feed)
                for elementFeed in tqdm(subsetElementsFeed, desc=f"[⏬\u00A0] Loading articles for feed {feed} and get {articles_extract_by_feed} elements"):

                    # Compute unique hash based on link
                    hash_key = hashlib.md5(elementFeed.link.encode("utf-8")).hexdigest()

                    # Si article nouveau, ajouter au jeu
                    #updated_hashes.add(hash_key)

                    if hash_key in existing_hashes:
                        print(f"⏩ Article déjà envoyé, ⚠️ on le saute")
                        continue  # ⚠️ On le saute

                    cache_file_path = os.path.join(cache_feeds_dir, f"{hash_key}.json")

                    dateContent=elementFeed.pubDate if 'pubDate' in elementFeed else elementFeed.published if 'published' in elementFeed else elementFeed.updated 

                    if(BrowserTools.date_diff_exceeds_rss(dateContent,delta_days) ):
                        jsonObj= None
                        articleFeed= None

                        # Vérifier si le cache existe pour cet article
                        try:
                        if os.path.exists(cache_file_path):
                            with open(cache_file_path, "r", encoding="utf-8") as jsonFile:
                                jsonObj = json.load(jsonFile)
                                if jsonObj!=None:
                                    articleFeed = ArticleFeed.model_validate(jsonObj)
                    except Exception as e:
                        print(f"[❌\u00A0] Erreur lors de la lecture du fichier cache {cache_file_path} : {e}")

                    # Si le cache n'existe pas ou est vide, on le crée

                    if jsonObj==None:

                        # Converting the article to a JSON string
                        articleFeed= ArticleFeed(
                            title=elementFeed.title,
                            link=elementFeed.link,
                            description=elementFeed.description,
                            publish_date=elementFeed.pubDate if 'pubDate' in elementFeed else elementFeed.updated,
                            content="",
                            hash=hash_key,
                            site_name=extraire_nom_site(elementFeed.link),
                            persons=[],
                            companies=[],
                            topics=[],
                            source_name="feed",
                            source_query=feed
                )

                        if ((len(articleFeed.content)) == 0):

                            content, _ =BrowserTools.read_website(articleFeed.link, articleFeed.publish_date)
                            if  not ("access denied" in content.lower() or "error" in content.lower() or "radware" in content.lower() or "captcha" in content.lower() ):
                            
                                #summary = tools_litellm.litellm_summarize_text(content, 
                                #                                                model_name=local_model_name, 
                                #                                                model_window_size=local_model_max_token,
                                #                                                base_url=local_api_base)
                                # Conserver le résumé dans le cache
                                #article_feed.content = summary
                                articleFeed.content = content
                                articleFeed.raw_content = content

                            #####################
                            # Seleniume Scrap
                            #####################
                            contentGetBySelenium=False
                            # Si la taille d'origne est inférieure à 20 caractères, on remplace par le texte nettoyé
                            # Ou si le contenu est une détection d'accès bloqué
                            if ( 
                                (len(articleFeed.content) <= 20) or \
                                "access denied" in articleFeed.content.lower() or \
                                "error" in articleFeed.content.lower() or \
                                "radware" in articleFeed.content.lower() or \
                                "captcha" in articleFeed.content.lower() \
                                ): 	
                                print(f"\t[🕸️\u00A0] Tentative de scrap via Selenium pour - {articleFeed.link} - {articleFeed.title}")
                                html_source = browser_tool.get_content_from_url_selenium(articleFeed.link)
                                # Récupération du contenu exécuté par le browser (rendu client après exécution du js)
                                # Pb avec la CMP
                                #html_rendered = browser.execute_script("return document.getElementsByTagName('html')[0].innerHTML")

                                # Parser le HTML
                                soup = BeautifulSoup(html_source, "html.parser",from_encoding="utf-8")
                                text_content1 = soup.get_text(separator=' ', strip=True)

                                # Supprimer par identifiants spécifiques avec une fonction lambda
                                for element in soup.find_all(lambda tag: tag.get('id') in ['didomi-host']):
                                    element.decompose()
                                text_content2 = soup.get_text(separator=' ', strip=True)

                                # Supprimer les éléments de navigation
                                # Supprimer par balises spécifiques avec une fonction lambda
                                for element in soup.find_all(lambda tag: tag.name in ['header', 'footer', 'nav']):
                                    element.decompose()
                                text_content3 = soup.get_text(separator=' ', strip=True)

                                # Supprimer par classes spécifiques
                                for element in soup.find_all(class_=lambda x: x in ['agfHeader', 'agfFooter']):
                                    element.decompose()
                                text_content4 = soup.get_text(separator=' ', strip=True)

                                # ###################
                                # Partial Matching
                                # ###################
                                #  On tag name
                                # Liste des balises à rechercher (en minuscules)
                                tags_to_search = ['header', 'footer', 'nav']

                                # Supprimer les éléments dont la balise est dans la liste (insensible à la casse)
                                for element in soup.find_all(lambda tag: tag.name.lower() in tags_to_search):
                                    element.decompose()
                                text_content5 = soup.get_text(separator=' ', strip=True)

                                #  On class 
                                # Liste des classes à rechercher
                                classes_to_search = ['header', 'footer', 'breadcrumb', 'tags','aside', 'panel', 'event','pub','ads','page-below','social', 'date','avatar']
                                # Supprimer les éléments dont la classe est dans la liste (insensible à la casse)
                                for element in soup.find_all(class_=lambda x: x and any(cls.lower() in x.lower() for cls in classes_to_search)):
                                    element.decompose()
                                text_content6 = soup.get_text(separator=' ', strip=True)

                                # On Ids
                                ids_to_search = ['didomi']

                                # Supprimer les éléments dont l'identifiant est dans la liste (insensible à la casse)
                                for element in soup.find_all(lambda tag: tag.get('id') and tag.get('id').lower() in ids_to_search):
                                    element.decompose()
                                text_content7 = soup.get_text(separator=' ', strip=True)

                                text_content = soup.get_text(separator=' ', strip=True)
                                # On remplace le contenu par le texte nettoyé
                                articleFeed.content=text_content
                                contentGetBySelenium =True

                            # Résumé du contenu si le contenu a été récupéré par le scrap Selenium et longueur > 500 caractères
                            # Ou si longueur > 500 caractères
                            # Etlongeur récupéré par le scrap "classique" est > 500 caractères
                            if  ( ( contentGetBySelenium and len(articleFeed.content) >= 500) or len(articleFeed.content) >= 500 ):
                                try:
                                    print (f"\t[☑️\u00A0] Summary start for → {articleFeed.title} - Content length : {len(articleFeed.content)}")
                                    summary = tools_litellm.litellm_summarize_text(articleFeed.content, 
                                                                    model_name=local_model_name, 
                                                                    model_window_size=local_model_max_token,
                                                                    base_url=local_api_base)
                                    print (f"\t[☑️\u00A0] Summary end for → {articleFeed.title} - Content length : {len(summary)} ")

                                    # On remplace le contenu par le texte résumé
                                    if ( not "can't summarize" in summary):
                                        articleFeed.content=summary
                                except Exception as e:
                                    print(f"\t[❌\u00A0] Erreur summary : {e}")

                        articleFeed.accept= tools_feedback.serialize_feedback(cache_article_item_dir=cache_article_item_dir, cache_classifier_dir=cache_classifier_dir, articleFeed=articleFeed,add_or_exclude="1")
                        articleFeed.reject= tools_feedback.serialize_feedback(cache_article_item_dir=cache_article_item_dir,cache_classifier_dir=cache_classifier_dir, articleFeed=articleFeed,add_or_exclude="0")

                        # Sauvegarder dans le cache
                        with open(cache_file_path, "w", encoding="utf-8") as jsonFile:
                            json.dump(articleFeed.model_dump(), jsonFile, indent=4, ensure_ascii=False)
                            # Ou via
                            #jsonFile.write(articleFeed.model_dump_json(indent=4))

                    # Adding the article to the pydantic object
                    all_articles.sources.append(articleFeed)
                    print(f"[➕\u00A0] Append element- {countAddFeed} added for {feed} / {articleFeed.title} - Total added : {countAddTotal} ")
                    countAddTotal=countAddTotal+1
                    countAddFeed=countAddFeed+1

                else:
                    print(f"\t[⚠️\u00A0] Content exclude → Date Diff : {BrowserTools.date_diff_exceeds_rss(dateContent,delta_days)} >  delta_days : {delta_days} ")
        except Exception as e:
            print(f"Erreur : {e}")
            pass

    convertToStr=all_articles.model_dump_json()

    return convertToStr