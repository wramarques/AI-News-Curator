from buzz_weekly_crew.tools import tools_classifier
from pathlib import Path
import json
import os

# === UTILISATION ===
if __name__ == "__main__":


    CONFIG_PATH_FILE=Path(os.getenv('CONFIG_PATH_FILE', '') )

    with CONFIG_PATH_FILE.open("r", encoding="utf-8") as f:
        config = json.load(f)

    site = config["sites"][0]
    #for site in config["sites"]:
    if(site["status"]):

        # Extraction du fichier d'exemple à partir des json dans le cache
        # Trier par query avec un label à 10 par défaut
        # Il faut repasser sur le fichier pour corriger les valeurs de labels puis générer le modèle de classification
        #tools_classifier.extract_data_from_cache(cache_dir=site["cache_news_dir"], output_csv=site["cache_classifier_data_path"], )

        # Entraînement du modèle de classification
        #print(tools_classifier.train_and_save_model(data_path=site["cache_classifier_data_path"], model_path=site["cache_classifier_model_path"], embedding_model=site["classifier_embedding_model"]))

        # Exemple d'inférence :
        print(tools_classifier.predict_class(query="tendances IT", title= "La mode en 2025", description="Channel et Dior les marques de luxe à la mode en 2025", model_path=site["cache_classifier_model_path"]))
