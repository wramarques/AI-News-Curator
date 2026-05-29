from buzz_weekly_crew.tools import tools_classifier
from buzz_weekly_crew.tools.browser_tools import BrowserTools
from buzz_weekly_crew.models import ArticleFeed

from pathlib import Path
import json
import os
from pydantic import ValidationError
import re

def sanitize_key(value: str) -> str:
    # Remove or replace any characters that may cause issues
    value = value.strip()  # Remove leading/trailing spaces
    value = value.lower()  # Convert to lowercase if necessary
    value = re.sub(r'[^\w\s]', '_', value)  # Replace non-alphanumeric characters with underscores
    value = re.sub(r'\s+', '_', value)  # Replace spaces with underscores
    return value

# === UTILISATION ===
if __name__ == "__main__":

    CONFIG_PATH_FILE=Path(os.getenv('CONFIG_PATH_FILE', '') )

    with CONFIG_PATH_FILE.open("r", encoding="utf-8") as f:
        config = json.load(f)

   # Définir un dictionnaire pour suivre le nombre d'appels
    call_counter = {}
    # Vérification si le seuil d'appels est atteint
    threshold = 5  # Définissez ici le seuil

    #site = config["sites"][0]
    for site in config["sites"]:
        if(site["status"]):

            print (f"_______________________________")
            print(f"Traitement site {site["blog_code"]} ") 
            print (f"_______________________________")

            path= site["cache_news_dir"]
            all_files=os.listdir(path)

            counter_loop=1
            for file_name in all_files:
                file_path = os.path.join(path, file_name)
                #print(f" {counter_loop}/{len(all_files)} - {file_path} ") 
                loop=1
                if file_name.endswith(".json") and os.path.isfile(file_path):
                    try:
                        with open(file_path, "r", encoding="utf-8") as f:
                            data = json.load(f)

                        # Validation avec Pydantic
                        try:
                            article = ArticleFeed.model_validate(data)
                        except ValidationError as e:
                            print("⚠️ Erreur de validation :")
                            continue

                        # Si l'écart de date entre la date de publication et la date courante est <= delta_days, on l'ajoute à la liste
                        if(True):
                        #if((BrowserTools.date_diff_exceeds_rss(article.publish_date, site["delta_days"]))):
                            if (site["interactive_mode"] or True):

                                # Création de la clé composée
                                key = f"{article.source_query}"
                                key= sanitize_key(key)
                               #key = f"{article.source_query}_{classifer_status.value}"

                                if (key in call_counter and call_counter[key] >= threshold):
                                    print(f"[📈] Seuil d'appels atteint pour {key} ({call_counter[key]} appels)")
                                    # Passez à la boucle suivante ou traitez autrement si nécessaire
                                    #break
                                    continue

                                classifer_status, add_new = tools_classifier.add_data( cache_classifier_dir=site["cache_classifier_dir"], article=article) 

                                if (add_new):
                                    # Incrémente le compteur d'appels
                                    if key in call_counter:
                                        call_counter[key] += 1
                                    else:
                                        call_counter[key] = 1

                        else:
                            print(f"[⌛❌\u00A0] {loop}/{len(all_files)} - Publish_date too far: {article.publish_date} - Delta_days: {site["delta_days"]} ")                            
                    except Exception as e:
                        print(f" Erreur {e}")
                loop=loop+1