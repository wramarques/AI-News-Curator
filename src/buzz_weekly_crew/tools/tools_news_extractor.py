import json

from buzz_weekly_crew.tools import browser_tools
from buzz_weekly_crew.tools import browser_tools as BrowserTools
from buzz_weekly_crew.tools import tools_browser_botasaurus as BrowserToolsBotasaurus
from buzz_weekly_crew.tools.browser_tools import clean_dom
from buzz_weekly_crew.tools import tools_litellm
from buzz_weekly_crew.tools import tools_chunks
from bs4 import BeautifulSoup
from selenium.common.exceptions import InvalidSessionIdException, WebDriverException

# Import du système de logging hiérarchique unifié
from tools.unified_logging import log_emoji, log_section_start, log_section_end

def get_content_with_session_recovery(browser_tool, url, max_retries=2):
    """
    Récupère le contenu d'une URL avec gestion robuste des sessions Selenium.
    En cas d'erreur de session, tente de recréer le navigateur.
    """
    for attempt in range(max_retries + 1):
        try:
            # Vérifier et recréer le navigateur si nécessaire
            browser_tool.recreate_browser_if_needed()
            
            # Tenter de récupérer le contenu
            return browser_tool.get_content_from_url_selenium(url)
            
        except (InvalidSessionIdException, WebDriverException) as e:
            log_emoji("❌", f"Erreur de session Selenium (tentative {attempt + 1}/{max_retries + 1}): {e}")
            if attempt < max_retries:
                try:
                    browser_tool.quit()
                except Exception:
                    pass
                continue
            else:
                log_emoji("❌", f"Impossible de récupérer le contenu après {max_retries + 1} tentatives")
                return ""
        except Exception as e:
            log_emoji("❌", f"Erreur inattendue lors de la récupération du contenu: {e}")
            if attempt < max_retries:
                continue
            return ""
    
    return ""

def get_filter_out_config(site, config_file_path):
    # Charger le fichier JSON
    with open(config_file_path, "r", encoding="utf-8") as f:
        configFilterOut = json.load(f)

    # 🔍 Recherche dans configFilterOut la config qui correspond au blog_code
    matching_filter_out = next(
        (s for s in configFilterOut.get("sites", []) if s.get("blog_code") == site.get("blog_code")),
        None
    )

    # Si aucune correspondance n'est trouvée, renvoyer un filter_out par défaut
    if not matching_filter_out:

        log_emoji("❌", f"Filter Out non trouvé pour le site {site['blog_name']} - Utilisation du filter out de base")

        matching_filter_out = {
            "blog_code": "Std",
            "blog_name": "Std",
            "filter_out_sites": [
                "github.com",
                "emploi.lefigaro.fr",
                "e-marketing.fr",
                "ecommercemag.fr",
                "relationclientmag.fr",
                "silicon.fr",
                "decision-achats.fr",
                "daf-mag.fr",
                "itespresso.fr",
                "channelbiz.fr"
            ]
        }

    else:
        log_emoji("🎯", f"Filter Out trouvé pour le site {site['blog_name']}")

    return matching_filter_out

def getSeleniumContent(browser_tool_or_site_config, browser_tool_botasaurus_or_articleFeed, articleFeed=None, local_model_name=None, local_model_max_token=None, local_api_base=None):
    """
    Fonction thread-safe compatible avec plusieurs signatures d'appel.
    
    Nouvelles signatures recommandées (avec pool):
    - getSeleniumContent(site_config, articleFeed, local_model_name, local_model_max_token, local_api_base)
    
    Anciennes signatures (compatibilité):
    - getSeleniumContent(browser_tool, browser_tool_botasaurus, articleFeed, local_model_name, local_model_max_token, local_api_base)
    - getSeleniumContent(browser_tool, articleFeed, local_model_name, local_model_max_token, local_api_base)
    """
    from buzz_weekly_crew.tools.browser_pool import get_browser_instance
    
    # Détecter le type d'appel
    if isinstance(browser_tool_or_site_config, dict):
        # Nouvel appel avec site_config (recommandé)
        site_config = browser_tool_or_site_config
        articleFeed = browser_tool_botasaurus_or_articleFeed
        
        # Utiliser le pool de navigateurs
        with get_browser_instance(site_config) as browser_tool:
            return _process_selenium_content(browser_tool, articleFeed, local_model_name, local_model_max_token, local_api_base)
    
    else:
        # Anciens appels avec instances de navigateur (compatibilité)
        browser_tool = browser_tool_or_site_config
        
        # Gestion de la compatibilité des paramètres
        if articleFeed is None:
            # Ancien appel avec seulement browser_tool et articleFeed
            articleFeed = browser_tool_botasaurus_or_articleFeed
            browser_tool_botasaurus = None
        else:
            # Nouvel appel avec browser_tool_botasaurus
            browser_tool_botasaurus = browser_tool_botasaurus_or_articleFeed
        
        return _process_selenium_content(browser_tool, articleFeed, local_model_name, local_model_max_token, local_api_base)


def _process_selenium_content(browser_tool, articleFeed, local_model_name, local_model_max_token, local_api_base):
    """
    Traite le contenu d'un article avec Selenium de manière thread-safe.
    """
    log_section_start("🕸️", f"Extraction Selenium: {articleFeed.title[:50]}...", "selenium_extraction")
    
    #####################
    # Seleniume Scrap
    #####################
    try:
        contentGetBySelenium=False
        # Si la taille d'origine est inférieure à 20 caractères, on remplace par le texte nettoyé
        # Ou si le contenu est une détection d'accès bloqué
        current_size = len(articleFeed.content)
        log_emoji("📊", f"Taille contenu actuel: {current_size} chars")
        
        if ( 
            (current_size <= 20) or \
            "access denied" in articleFeed.content.lower() or \
            "error" in articleFeed.content.lower() or \
            "radware" in articleFeed.content.lower() or \
            "captcha" in articleFeed.content.lower() \
            ):
            log_emoji("🔄", "Contenu insuffisant ou bloqué, extraction Selenium nécessaire") 	

            # Test Botasaurus (direct)
            #html_source= BrowserTools.get_content_from_url_botasaurus(articleFeed.link)

            # Test Botasaurus (instance)
            #browser_tool_botasaurus.get(articleFeed.link)
            #html_source = browser_tool_botasaurus.get_html()
            
            # Html Std avec gestion robuste des sessions
            html_source = get_content_with_session_recovery(browser_tool, articleFeed.link)
            # Récupération du contenu exécuté par le browser (rendu client après exécution du js)
            # Pb avec la CMP
            #html_rendered = browser.execute_script("return document.getElementsByTagName('html')[0].innerHTML")

            log_section_start("🧹", "Nettoyage DOM et extraction", "dom_cleaning")
            
            # Parser le HTML
            soup = BeautifulSoup(html_source, "html.parser",from_encoding="utf-8")
            text_content0 = soup.get_text(separator=' ', strip=True)
            log_emoji("📄", f"Contenu HTML brut: {len(text_content0)} chars")

            # Nettoyage intelligent du DOM
            soup = clean_dom(soup)
            text_content1 = soup.get_text(separator=' ', strip=True)
            log_emoji("🧹", f"Après nettoyage DOM: {len(text_content1)} chars")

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
            # nextArticle est une classe des pages de msn.com
            classes_to_search = ['header', 'footer', 'breadcrumb', 'tags','aside', 'panel', 'event','pub','ads','page-below','social', 'date','avatar','nextArticle']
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

            # Séparateur \n pour pouvoir parser les paragraphes
            text_content = soup.get_text(separator='\n', strip=True)
            # On remplace le contenu par le texte nettoyé
            articleFeed.content=text_content
            contentGetBySelenium =True

        # ✨ NOUVEAU: Prétraitement intelligent en amont pour optimiser CrewAI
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
                log_emoji("🚀", f"Prétraitement intelligent en amont pour: {articleFeed.title[:50]}...")
                articleFeed = preprocess_article_for_crew(
                    article=articleFeed,
                    enable_intelligent_processing=True
                )
            else:
                log_emoji("📝", "Contenu court, pas de prétraitement nécessaire")
                
        except Exception as e:
            log_emoji("⚠️", f"Erreur prétraitement, conserve original: {e}")
        
        # Fallback pour compatibilité avec ancien système (contenu très volumineux uniquement)
        if contentGetBySelenium and len(str(articleFeed.content or "")) > thresholds["fallback_threshold"]:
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
                
        log_section_end("selenium_extraction")
    except Exception as e:
        log_emoji("❌", f"Erreur sur getSeleniumContent : {e}")
        log_section_end("selenium_extraction")
