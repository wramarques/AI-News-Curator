import os
def purge_chrome_user_data_dir():
    """Delete all subfolders in CHROME_USER_DATA_DIR to purge old session folders."""
    import shutil
    base_dir = os.environ.get("CHROME_USER_DATA_DIR")
    if not base_dir:
        return
    base_dir = os.path.abspath(base_dir)
    if not os.path.exists(base_dir):
        return
    for name in os.listdir(base_dir):
        path = os.path.join(base_dir, name)
        if os.path.isdir(path):
            try:
                shutil.rmtree(path, ignore_errors=True)
            except Exception:
                pass

# Purge chrome-data session folders at program startup
purge_chrome_user_data_dir()
from crewai.tools import tool
import feedparser 
import requests
from bs4 import BeautifulSoup
import json
import os, hashlib
from datetime import datetime, date
import email.utils as eut
import re
import time
from typing import Tuple
from tqdm import tqdm
from urllib.parse import urlparse
from datetime import datetime, timezone

from buzz_weekly_crew.tools import tools_litellm
from buzz_weekly_crew.models import ArticleFeed
from buzz_weekly_crew.models import ArticlesFeeds

# Définir le répertoire de cache global
CACHE_DIR = "cache"
os.makedirs(CACHE_DIR, exist_ok=True)

#Shared Browser Instance
#from crewai_tools import SeleniumScrapingTool

from selenium import webdriver
from selenium.webdriver.chrome.service import Service as ChromeService
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.chrome.options import Options

# Import du système de logging unifié
import sys
import os
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..'))
from tools.unified_logging import log_emoji
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

def cleanup_orphaned_chrome_processes():
    """Clean up only orphaned Chrome processes from previous failed sessions."""
    try:
        import psutil
        for proc in psutil.process_iter(['pid', 'name', 'cmdline', 'create_time']):
            if proc.info['name'] and 'chrome' in proc.info['name'].lower():
                cmdline = proc.info.get('cmdline', [])
                # Only target Chrome processes that are clearly from automation (with specific user-data-dir patterns)
                if any('chrome-user-data' in arg for arg in cmdline if arg and isinstance(arg, str)):
                    # Check if process is older than 5 minutes (likely orphaned)
                    import time
                    if time.time() - proc.info['create_time'] > 300:  # 5 minutes
                        try:
                            log_emoji("🧹", f"Cleaning up orphaned Chrome process: {proc.info['pid']}", "browser_tools")
                            proc.terminate()
                            proc.wait(timeout=3)
                        except (psutil.NoSuchProcess, psutil.TimeoutExpired, psutil.AccessDenied):
                            pass
    except ImportError:
        # psutil not available, skip cleanup
        pass
    except Exception as e:
        print(f"Warning: Could not clean up orphaned Chrome processes: {e}")

def extraire_nom_site(url):
    # Analyse de l'URL
    parsed_url = urlparse(url)
    domaine = parsed_url.netloc
    
    # Si l'URL ne contient pas de schéma, on réessaye en ajoutant 'http://'
    if not domaine:
        parsed_url = urlparse("http://" + url)
        domaine = parsed_url.netloc

    # Suppression du préfixe 'www.' si présent
    if domaine.startswith("www."):
        domaine = domaine[4:]
        
    return domaine

def clean_dom(soup: BeautifulSoup):
    """Supprime les éléments inutiles du DOM pour nettoyer le texte."""
    # 1. Supprimer les balises non informatives
    for tag in soup(['script', 'style', 'noscript', 'iframe', 'footer', 'header', 'nav', 'aside', 'form', 'button']):
        tag.decompose()

    # 2. Supprimer les éléments avec classes/IDs suspects
    keywords_to_exclude = [
        'cookie', 'consent', 'rgpd', 'privacy', 'popup', 'banner', 'ads',
        'social', 'subscribe', 'login', 'register', 'sidebar', 'breadcrumb',
        'menu', 'comment', 'footer', 'header', 'promo', 'sponsored'
    ]
    for tag in soup.find_all(lambda t: any(
        kw in (t.get('id') or '').lower() or
        any(kw in cls.lower() for cls in (t.get('class') or []))
        for kw in keywords_to_exclude
    )):
        tag.decompose()

    return soup

def extract_publication_date( soup):
    strategies = [
        {'tag': 'meta', 'attrs': {'itemprop': 'datePublished'}},
        {'tag': 'meta', 'attrs': {'property': 'article:published_time'}},
        {'tag': 'meta', 'attrs': {'name': 'publish_date'}},
        {'tag': 'meta', 'attrs': {'name': 'date'}},
        {'tag': 'meta', 'attrs': {'name': 'DC.date.issued'}},
        {'tag': 'time', 'attrs': {'datetime': True}},
    ]

    for strategy in strategies:
        tag = soup.find(strategy['tag'], attrs=strategy['attrs'])
        if tag:
            if 'content' in tag.attrs:
                return tag['content']
            elif 'datetime' in tag.attrs:
                return tag['datetime']

    print (f"[❌\u00A0] Aucune date extraite du contenu, retourne la date courante - extract_publication_date") 

    return datetime.now(timezone.utc).isoformat()  # si aucune date trouvée

def get_content_from_url_botasaurus (url : str ) -> str: 
    """
    Get content with Botasorus lib to avoid captcha.
    """
    varDict=get_from_url_botasaurus([url])
    return  varDict[0]

from botasaurus.browser import browser, Driver
@browser(
        wait_for_complete_page_load=True,
        reuse_driver=True,  # Reuse the browser
        max_retry=5,        # Retry up to 5 times on failure
         )
def get_from_url_botasaurus (driver: Driver, link) -> str: 
    """
    Get content with Botasorus lib to avoid captcha.
    """

    # If the browser is newly opened, first visit the link
    if driver.config.is_new:
        driver.google_get(link)
    
    # Make requests using the browser fetch API
    response = driver.requests.get(link)
    response.raise_for_status()  # Ensure the request was successful
    html = response.text

    return html

class BrowserTools:

    def _getBrowser(headless: bool = False):
        # Cross-platform configuration optimized for scraping
        import platform
        import shutil
        import tempfile

        chrome_options = Options()

        # Headless mode: prefer the new headless mode when available
        if headless:
            try:
                chrome_options.add_argument("--headless=new")
            except Exception:
                chrome_options.add_argument("--headless")

        # Flags that help Chrome run inside containers or headless environments
        chrome_options.add_argument("--disable-gpu")
        chrome_options.add_argument("--disable-extensions")
        chrome_options.add_argument("--disable-background-networking")
        chrome_options.add_argument("--disable-sync")
        chrome_options.add_argument("--disable-translate")

        # Active les flags sensibles uniquement en contexte conteneur Docker
        # (ou si explicitement force via env), pour éviter des effets de bord hors Docker.
        force_container_flags = os.environ.get("CHROME_FORCE_CONTAINER_FLAGS", "").strip().lower() in {"1", "true", "yes", "on"}
        in_docker = os.path.exists("/.dockerenv") or force_container_flags
        if in_docker:
            chrome_options.add_argument("--no-sandbox")
            chrome_options.add_argument("--disable-dev-shm-usage")
        # NOTE (FR):
        # Le flag `--single-process` peut aider dans certains environnements
        # conteneurisés très contraints (par exemple pour réduire la surface
        # mémoire), mais il force Chromium à exécuter V8 en mode processus
        # unique. En mode single-process, le résolveur de proxy basé sur V8
        # n'est pas disponible et Chromium émettra des logs du type :
        # "Cannot use V8 Proxy resolver in single process mode".
        #
        # Pour éviter ce message (et d'autres limitations sur Windows), on
        # n'ajoute ce flag que :
        #  - lorsque l'OS détecté est Linux (cas typique des containers),
        #    ou
        #  - si vous forcez explicitement le comportement via
        #    l'export d'une variable d'environnement CHROME_SINGLE_PROCESS=1
        #
        # Ainsi, par défaut sur Windows le flag n'est pas appliqué et les
        # utilisateurs Windows ne verront plus l'erreur V8 Proxy.
        try:
            if platform.system().lower().startswith("linux") or os.environ.get("CHROME_SINGLE_PROCESS") == "1":
                chrome_options.add_argument("--single-process")
        except Exception:
            # En cas d'échec de la détection, on évite d'ajouter ce flag
            # potentiellement problématique.
            pass
        chrome_options.add_argument("--window-size=1920,1200")
 
        # Additional flags to avoid DevToolsActivePort errors in containers
        # Use dynamic port allocation to avoid "address already in use" errors
        import socket
        def find_free_port_in_range(start_port=9222, end_port=9322):
            """Find a free port in a specific range to avoid conflicts."""
            for port in range(start_port, end_port):
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    try:
                        s.bind(('127.0.0.1', port))
                        return port
                    except OSError:
                        continue
            # If no port found in range, use system allocation
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(('', 0))
                s.listen(1)
                port = s.getsockname()[1]
            return port
        
        debug_port = find_free_port_in_range()
        chrome_options.add_argument(f"--remote-debugging-port={debug_port}")
        # Bind remote debugging to localhost only for security
        chrome_options.add_argument("--remote-debugging-address=127.0.0.1")

        # Ensure a writable, unique user-data dir exists (avoids permission issues and collisions)

        import uuid
        env_ud = os.environ.get("CHROME_USER_DATA_DIR")
        if env_ud:
            # Resolve relative to project root if not absolute
            if not os.path.isabs(env_ud):
                # Project root = directory containing this file, up to workspace root
                project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
                base_dir = os.path.abspath(os.path.join(project_root, env_ud))
            else:
                base_dir = os.path.abspath(env_ud)
            # Crée un sous-dossier unique par instance dans CHROME_USER_DATA_DIR
            session_id = str(uuid.uuid4())
            user_data_dir = os.path.abspath(os.path.join(base_dir, f"session-{session_id}"))
            try:
                os.makedirs(user_data_dir, exist_ok=True)
                try:
                    os.chmod(user_data_dir, 0o777)
                except Exception:
                    pass
            except Exception as e:
                log_emoji("⚠️", f"Warning: could not prepare user-data-dir={user_data_dir}: {e}", "browser_tools")
        else:
            # create a unique temp directory per browser instance to avoid "already in use" errors
            try:
                user_data_dir = tempfile.mkdtemp(prefix="chrome-user-data-")
                try:
                    os.chmod(user_data_dir, 0o777)
                except Exception:
                    pass
            except Exception as e:
                user_data_dir = "/tmp/chrome-user-data"
                try:
                    os.makedirs(user_data_dir, exist_ok=True)
                except Exception:
                    pass

        chrome_options.add_argument(f"--user-data-dir={user_data_dir}")
        # Ne pas utiliser self ici, méthode statique !
        # Pour le nettoyage à la fermeture, retourner le chemin
        # (Le return browser, user_data_dir est fait plus bas, après la création effective du navigateur)

            # Removed invalid flag fragment 'no-zy'' which caused Chrome to crash
        chrome_options.add_argument("--disable-setuid-sandbox")

        # Désactiver JavaScript si non nécessaire
        #chrome_options.add_experimental_option("prefs", {  "profile.default_content_setting_values.javascript": 2})

        # Désactiver les images pour accélérer le chargement
        #chrome_options.add_experimental_option("prefs", { "profile.managed_default_content_settings.images": 2})

        # Désactiver les notifications
        #chrome_options.add_argument("--disable-notifications")

        # Désactiver le GPU pour réduire la consommation de ressources
        #chrome_options.add_argument("--disable-gpu")

        # Désactiver les extensions
        #chrome_options.add_argument("--disable-extensions")

        # Désactiver divers services en arrière-plan
        #chrome_options.add_argument("--disable-background-networking")
        #chrome_options.add_argument("--disable-background-timer-throttling")
        #chrome_options.add_argument("--disable-breakpad")
        #chrome_options.add_argument("--disable-client-side-phishing-detection")
        #chrome_options.add_argument("--disable-default-apps")

        # User-agent (optionnel, selon vos besoins)
        chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
        #chrome_options.add_argument("User-Agent", "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)")

        # Resolve Chrome/Chromium binary across platforms
        chrome_bin = os.environ.get("CHROME_BIN")
        if not chrome_bin:
            # common linux paths
            for p in ("/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable"):
                if shutil.which(p) or os.path.exists(p):
                    chrome_bin = p
                    break
        # try which for generic names
        if not chrome_bin:
            for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome"):
                path = shutil.which(name)
                if path:
                    chrome_bin = path
                    break
        # windows default path fallback
        if not chrome_bin and platform.system().lower().startswith("win"):
            win_default = r"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
            if os.path.exists(win_default):
                chrome_bin = win_default

        if chrome_bin and os.path.exists(chrome_bin):
            try:
                chrome_options.binary_location = chrome_bin
            except Exception:
                pass

        # Resolve chromedriver: prefer CHROMEDRIVER env, then system which, then webdriver_manager
        chromedriver_path = os.environ.get("CHROMEDRIVER") or shutil.which("chromedriver")
        service = None

        # Clean up only orphaned Chrome processes to prevent port conflicts
        cleanup_orphaned_chrome_processes()
        
        # Number of attempts to start webdriver (handles transient race conditions)
        max_attempts = int(os.environ.get("CHROME_START_RETRIES", "5"))
        attempt_delay = float(os.environ.get("CHROME_START_DELAY", "1.0"))
        last_exc = None

        for attempt in range(1, max_attempts + 1):
            try:
                if chromedriver_path and os.path.exists(chromedriver_path):
                    driver_path = chromedriver_path
                    service = ChromeService(chromedriver_path)
                else:
                    # webdriver_manager will download a matching chromedriver
                    driver_path = ChromeDriverManager().install()
                    service = ChromeService(driver_path)

                # Debug info to help triage container issues
                try:
                    log_emoji("🔧", f"Attempt {attempt}/{max_attempts} - Using chrome binary: {chrome_bin if 'chrome_bin' in locals() else 'unknown'}", "browser_tools")
                    log_emoji("🔧", f"Attempt {attempt}/{max_attempts} - Using chromedriver: {driver_path}", "browser_tools")
                except Exception:
                    pass

                browser = webdriver.Chrome(service=service, options=chrome_options)

                # Post-start readiness probe: wait until the browser reports a ready document or timeout
                ready_timeout = float(os.environ.get("CHROME_READY_TIMEOUT", "10.0"))
                poll_interval = 0.5
                elapsed = 0.0
                ready = False
                while elapsed < ready_timeout:
                    try:
                        # execute_script may fail until the browser is fully responsive
                        state = browser.execute_script('return document.readyState')
                        if state:
                            ready = True
                            break
                    except Exception:
                        pass
                    time.sleep(poll_interval)
                    elapsed += poll_interval

                if ready:
                    return browser, user_data_dir
                else:
                    try:
                        log_emoji("⏱️", f"Browser not ready after {ready_timeout}s, quitting and retrying", "browser_tools")
                        browser.quit()
                    except Exception:
                        pass

            except Exception as e:
                last_exc = e
                log_emoji("❌", f"WebDriver start attempt {attempt} failed: {e}", "browser_tools")
                # small backoff before retrying
                time.sleep(attempt_delay)
                continue

        # If we get here, all attempts failed
        if last_exc:
            raise last_exc
        raise RuntimeError("Failed to start Chrome WebDriver for unknown reasons")

    def __init__(self,
                 site = None, 
                 headless: bool = False):
        self.site=site
        res = BrowserTools._getBrowser(headless)  # ✅ instancié une seule fois
        if isinstance(res, tuple):
            self.browser, self._user_data_dir = res
        else:
            self.browser = res
            self._user_data_dir = None

        log_emoji("🟢", f"Navigateur démarré pour {self.site['blog_code'] if self.site and 'blog_code' in self.site else 'inconnu'}", "browser_tools")

    def quit(self):
        if self.browser:
            log_emoji("🛑", f"Fermeture du navigateur pour {self.site['blog_code'] if self.site and 'blog_code' in self.site else 'inconnu'}", "browser_tools")

            try:
                # Graceful shutdown
                self.browser.quit()
            except Exception as e:
                print(f"Warning during browser quit: {e}")
                # Only cleanup processes associated with our user-data-dir if normal quit fails
                try:
                    import psutil
                    user_data_dir = getattr(self, '_user_data_dir', None)
                    if user_data_dir:
                        for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
                            if proc.info['name'] and 'chrome' in proc.info['name'].lower():
                                cmdline = proc.info.get('cmdline', [])
                                # Only terminate processes using our specific user-data-dir
                                if any(user_data_dir in arg for arg in cmdline if arg and isinstance(arg, str)):
                                    try:
                                        proc.terminate()
                                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                                        pass
                except Exception:
                    pass
            
            self.browser = None
            
            # cleanup temporary user-data dir if we created one
            try:
                if getattr(self, '_user_data_dir', None):
                    import shutil as _sh
                    import time
                    # Wait a bit for processes to fully terminate
                    time.sleep(1)
                    _sh.rmtree(self._user_data_dir, ignore_errors=True)
                    self._user_data_dir = None
            except Exception:
                pass

    def close(self):
        """Alias de quit() pour compatibilité."""
        self.quit()
    
    def is_session_valid(self) -> bool:
        """Vérifie si la session Selenium est encore valide."""
        from selenium.common.exceptions import InvalidSessionIdException, WebDriverException
        
        try:
            if not self.browser:
                return False
            # Test simple pour vérifier la validité de la session
            self.browser.current_url
            return True
        except (InvalidSessionIdException, WebDriverException):
            return False
        except Exception:
            return False
    
    def recreate_browser_if_needed(self):
        """Recrée le navigateur si la session n'est plus valide."""
        if not self.is_session_valid():
            print(f"[🔄\u00A0] Recréation du navigateur pour {self.site['blog_code'] if self.site and 'blog_code' in self.site else 'inconnu'}...")
            try:
                self.quit()
            except Exception:
                pass
            
            res = BrowserTools._getBrowser(headless=True)
            if isinstance(res, tuple):
                self.browser, self._user_data_dir = res
            else:
                self.browser = res
                self._user_data_dir = None

    def date_diff_exceeds_rss(date_input, delta_days):
        """
        Compare une date issue d'un flux RSS avec la date courante et vérifie si l'écart en jours est inférieur ou égal à delta_days.

        On gère plusieurs formats :
        - Format ISO 8601, par exemple "2025-03-26T17:33:41:" ou "2025-03-26T17:33:41"
        - Format RSS / RFC 2822, par exemple "Wed, 26 Mar 2025 12:13:00 GMT"
        - Des objets datetime ou date.

        :param date_input: La date à comparer, soit sous forme de chaîne (format ISO ou RSS), soit un objet date/datetime.
        :param delta_days: Nombre de jours (entier) à comparer.
        :return: True si l'écart en jours est inférieur ou égal à delta_days, sinon False.
        """
        try:
            # Conversion si date_input est une chaîne
            if isinstance(date_input, str):
                date_input = date_input.strip()
                if date_input=="":
                    print (f" date_diff_exceeds_rss - La chaîne de date est vide → test avec la date du jour.")

                    # vous créez un datetime aware en UTC
                    now_utc = datetime.now(timezone.utc)

                    # isoformat() inclut le décalage "+00:00"
                    date_input = now_utc.isoformat()
                    # --> '2025-05-20T14:30:15.123456+00:00'                    
                try:
                    # Si la chaîne commence par un jour de la semaine (format RSS)
                    if date_input.startswith(("Mon,", "Tue,", "Wed,", "Thu,", "Fri,", "Sat,", "Sun,")):
                        date_obj = eut.parsedate_to_datetime(date_input)
                    else:
                        # Suppression d'un éventuel caractère ':' final et tentative de parsing ISO 8601
                        date_obj = datetime.fromisoformat(date_input.rstrip(":"))
                except Exception as e:
                    # En cas d'échec du parsing ISO, on tente le format RSS en fallback
                    try:
                        date_obj = eut.parsedate_to_datetime(date_input)
                    except Exception as e2:
                        raise ValueError(f"Erreur lors du parsing de la date : {e} / {e2}")
            elif isinstance(date_input, (datetime, date)):
                if isinstance(date_input, date) and not isinstance(date_input, datetime):
                    date_obj = datetime.combine(date_input, datetime.min.time())
                else:
                    date_obj = date_input
            else:
                raise TypeError("date_input doit être une chaîne (format RSS ou ISO) ou un objet date/datetime.")
            
            # Utiliser le fuseau horaire de date_obj s'il existe, sinon la date courante sans fuseau
            current_date = datetime.now(date_obj.tzinfo) if date_obj.tzinfo else datetime.now()
            
            difference = current_date - date_obj
            return difference.days <= delta_days
        except Exception as e:
            print(f"Erreur dans la fonction date_diff_exceeds_rss : {e}")
            print(f"date_input : {date_input} ")
            return False

    def get_content_from_url_selenium (self, url : str) -> str: 
        """
        Get content with Selenium for the url passed as input and format to return the content as RSS 2 feed.
        """
        from selenium.common.exceptions import InvalidSessionIdException, WebDriverException
        
        try:
            # Vérifier la validité de la session avant utilisation
            if not self.browser:
                raise WebDriverException("Browser instance is None")
            
            # Test de validité de la session
            try:
                self.browser.current_url
            except (InvalidSessionIdException, WebDriverException):
                raise InvalidSessionIdException("Session is invalid and needs to be recreated")
            
            self.browser.set_page_load_timeout(60)
            self.browser.get(url)

            WebDriverWait(self.browser, 30).until(
                lambda d: d.execute_script('return document.readyState') == 'complete'
            )
            # Pause de 3 secondes pour laisser le temps au contenu de se charger
            time.sleep(3)

            # Ecrivez du code HTML de la page après rendu
            html_source = self.browser.page_source

            # Récupérer le contenu des shadow DOMs
            inner_html = self.browser.execute_script("""
                return Array.from(document.querySelectorAll("*"))
                .map(el => el.shadowRoot ? el.shadowRoot.innerHTML : null)
                .filter(Boolean)
                .join("\\n\\n")
                """)

            return html_source + inner_html
            
        except (InvalidSessionIdException, WebDriverException) as e:
            print(f"[❌\u00A0] Erreur de session Selenium dans get_content_from_url_selenium: {e}")
            raise  # Re-lever l'exception pour que la fonction appelante puisse la gérer

    def get_article_links(self,from_url: str, take: int) -> list:
        """
        Returns a subset (take parameter value) of articles in feed and retrun the subset elements.
        """
        feed = feedparser.parse(from_url)
        
        # Si une exception a été levée lors du parsing, feed.bozo sera True
        if feed.bozo:
            try:
                # Récupère le contenu brut du flux
                headers = {
                    "User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
                }
                response = requests.get(from_url, headers=headers)            

                # Décodage en ignorant les erreurs (pour éliminer les tokens invalides)
                content = response.content.decode('utf-8', errors='ignore')

                # Utilise BeautifulSoup pour "nettoyer" et corriger la structure XML
                soup = BeautifulSoup(content, "xml")
                cleaned_content = str(soup)
            
                # Analyse le contenu nettoyé
                feed = feedparser.parse(cleaned_content)        

                if feed.bozo: 
                    raise Exception("Erreur lors du parsing du flux : " + str(feed.bozo_exception))
                elif len(feed.entries)==0:
                    selenium_response = self.get_content_from_url_selenium(from_url)    

                    # Utilise BeautifulSoup pour "nettoyer" et corriger la structure XML
                    try:
                        soup = BeautifulSoup(selenium_response, "xml")
                    except Exception as e:
                        soup = BeautifulSoup(selenium_response, "xml")

                    cleaned_content = str(soup)
                
                    # Analyse le contenu nettoyé
                    feed = feedparser.parse(cleaned_content)        
                    if feed.bozo:
                        raise Exception("Erreur lors du parsing du flux : " + str(feed.bozo_exception))

            except Exception as e:
                selenium_response = self.get_content_from_url_selenium(from_url)

                # Utilise BeautifulSoup pour "nettoyer" et corriger la structure XML
                try:
                    soup = BeautifulSoup(selenium_response, "xml")
                except Exception as e:
                    soup = BeautifulSoup(selenium_response, "xml")

                cleaned_content = str(soup)
            
                # Analyse le contenu nettoyé
                feed = feedparser.parse(cleaned_content)        
                if feed.bozo:
                    raise Exception("Erreur lors du parsing du flux : " + str(feed.bozo_exception))

        # Vérifier le code HTTP (si présent)
        if hasattr(feed, 'status') and feed.status != 200:
            raise Exception("Erreur HTTP lors de la récupération du flux : " + str(feed.status))
        
        return feed.entries[:take]

    def clean_html_before_text_extraction(self, html: str) -> str:
        soup = BeautifulSoup(html, "html.parser")

        # Liste des mots-clés RGPD à détecter
        rgpd_keywords = [
            "rgpd", "cookie", "cookies", "consentement", "confidentialité", "vie privée",
            "données personnelles", "privacy", "personal data"
        ]

        # Supprimer tous les éléments qui contiennent l’un de ces mots-clés
        for el in soup.find_all(text=True):
            parent = el.parent
            if any(kw in el.lower() for kw in rgpd_keywords):
                if parent:
                    parent.decompose()

        # Supprimer les balises script et style aussi
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()

        # Extraire le texte nettoyé
        text_content = soup.get_text(separator=" ", strip=True)

        return text_content

    def read_website(self, website_url: str, publish_date: str = None) -> Tuple[str, str]:
        """Lit le contenu pertinent depuis une page Web, nettoyé du bruit HTML."""
        try:
            response = requests.get(website_url, timeout=10)
            response.raise_for_status()
        except requests.RequestException as e:
            print (f"\t[❌\u00A0] Erreur de requête : {e}") 
            curDate=datetime.now(timezone.utc).isoformat()
            return "", curDate

        soup = BeautifulSoup(response.content, 'html.parser')

        if publish_date is None:
            # Extraction de la date de publication si non fournie
            publish_date = extract_publication_date(soup)

        text_before=soup.get_text(separator=' ', strip=True)
        # Nettoyage intelligent du DOM
        soup = clean_dom(soup)

        # Extraction texte brut
        text_content = soup.get_text(separator=' ', strip=True)

        # Nettoyages supplémentaires
        text_content = re.sub(r'\n+', '\n', text_content)  # Sauts de ligne multiples
        text_content = re.sub(r'[^\S\r\n]+', ' ', text_content)  # Espaces multiples

        return text_content[:10000], publish_date  # On limite le contenu à 10k caractères

