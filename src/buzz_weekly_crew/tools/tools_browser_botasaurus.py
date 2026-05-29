from botasaurus.browser import browser, Driver

import time

class BrowserToolsBotasaurus:
    def __init__(self,
                 site = None,
                 headless: bool = True,
                 wait_for_complete_page_load: bool = True,
                 reuse_driver: bool = True,
                 max_retry: int = 3):
        """
        Wrapper Botasaurus pour gérer un navigateur avec des options avancées.
        """
        self.site=site
        self.headless = headless
        self.wait_for_complete_page_load = wait_for_complete_page_load
        self.reuse_driver = reuse_driver
        self.max_retry = max_retry

        self.driver = Driver(headless=self.headless)
        print(
            f"🟢 Lancement du navigateur via Botasaurus pour "
            f"{self.site['blog_code'] if self.site and 'blog_code' in self.site else 'inconnu'}..."
        )

    def get(self, url: str):
        """
        Ouvre une page web avec gestion de retry.
        """
        attempt = 0
        while attempt < self.max_retry:
            try:
                self.driver.get(url)

                # Attendre que le DOM de base soit présent
                if self.wait_for_complete_page_load:
                    self.driver.wait_for_element("body")                    

                return
            except Exception as e:
                attempt += 1
                print(f"⚠️ Erreur de chargement via Botasaurus ({attempt}/{self.max_retry}) : {e}")
                time.sleep(2)
                if attempt >= self.max_retry:
                    raise

    def get_html(self) -> str:
        """Retourne le HTML complet de la page courante."""
        return self.driver.page_html

    def get_text(self) -> str:
        """Retourne le texte visible de la page courante."""
        return self.driver.page_text

    def get_element_text(self, selector: str) -> str:
        """Récupère le texte d’un élément via un sélecteur CSS."""
        return self.driver.get_text(selector)

    def get_element_html(self, selector: str) -> str:
        """Récupère le HTML d’un élément via un sélecteur CSS."""
        return self.driver.select(selector).get_attribute("outerHTML")

    def quit(self):
        """Ferme le navigateur proprement, sauf si reuse_driver=True."""
        if self.driver and not self.reuse_driver:
            print(
                f"🛑 Fermeture du navigateur via Botasaurus pour "
                f"{self.site['blog_code'] if self.site and 'blog_code' in self.site else 'inconnu'}..."
            )

            self.driver.close()
            self.driver = None

    def close(self):
        """Alias de quit() pour compatibilité."""
        self.quit()
