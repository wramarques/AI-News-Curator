from buzz_weekly_crew.models import ArticleFeed
import os
import json

def load_article_item_from_hash(cache_dir: str="", article_hash: str="") -> ArticleFeed:

    filename=f"{article_hash}.json"
    filepath = os.path.join(cache_dir, filename)
    with open(filepath, "r", encoding="utf-8") as f:
        try:
            raw_json = json.load(f)
            article = ArticleFeed(**raw_json)
            return article
        except Exception as e:
            print(f"load_article_item_from_hash - Erreur lecture {filename} : {e}")