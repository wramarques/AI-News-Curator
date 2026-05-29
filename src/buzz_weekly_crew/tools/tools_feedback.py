import jwt
from datetime import datetime, timedelta
from buzz_weekly_crew.models import ArticleFeed
from buzz_weekly_crew.models import FeedbackToken
from buzz_weekly_crew.tools import tools_shortener

from typing import Literal
import os

def serialize_feedback(cache_article_item_dir, cache_classifier_dir, articleFeed: ArticleFeed, add_or_exclude:str ) -> str:
    SECRET=os.getenv('JWT_SECRET', '')
    API_CLASSIFIER_FEEDBACK =os.getenv('API_CLASSIFIER_FEEDBACK', '')

    payload = FeedbackToken(
        uid= "",
        add_or_exclude= add_or_exclude,
        #article= articleFeed.model_dump(),
        link = articleFeed.link,
        source_name= articleFeed.source_name, 
        source_query= articleFeed.source_query,
        exp= datetime.utcnow() + timedelta(minutes=24*60),
        cache_classifier_dir=cache_classifier_dir,
        cache_article_item_dir=cache_article_item_dir,
        hash= articleFeed.hash
    )

    t = jwt.encode(
        payload.model_dump(),
        SECRET,
        algorithm="HS256"
    )
    #shortener_url = tools_shortener.tiny_shorten_url(f"{API_CLASSIFIER_FEEDBACK}?t={t}")

    shortener_url = tools_shortener.shorten_url(f"{API_CLASSIFIER_FEEDBACK}?t={t}")

    return shortener_url