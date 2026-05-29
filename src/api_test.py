import jwt
from datetime import datetime, timedelta
from buzz_weekly_crew.models import ArticleFeed
from buzz_weekly_crew.models import FeedbackToken
from buzz_weekly_crew.tools import tools_feedback

import requests

from pathlib import Path
import os
SECRET=os.getenv('JWT_SECRET', '')

articleFeed= ArticleFeed(
                        title="Test",
                        link="https://www.lemondeinformatique.fr/actualites/lire-schneider-electric-mise-sur-l-eau-de-mer-pour-refroidir-les-gpu-a-sines-96802.html",
                        description='Test',
                        publish_date="",
                        content="",
                        hash='Test',
                        site_name='Test',
                        persons=[],
                        companies=[],
                        topics=[],
                        source_name="source name",
                        source_query="source query"
                        )

t = tools_feedback.serialize_feedback(articleFeed=articleFeed, add_or_exclude= '1')

url=f"http://localhost:8000/feedback/vote?t={t}"

# 1) Affiche la commande curl à copier-coller
print('--- CURL ---')
print(f'curl -i "{url}"')

# 2) Appel direct depuis Python (sans passer par un shell)
resp = requests.get(url, allow_redirects=False)  # on NE suit PAS la redirection pour voir le 302
print('\n--- RÉSULTAT HTTP ---')
print(f"Status: {resp.status_code}")
for k, v in resp.headers.items():
    print(f"{k}: {v}")
print("\nBody (tronc.):")
print(resp.text[:500] or "<vide>")
