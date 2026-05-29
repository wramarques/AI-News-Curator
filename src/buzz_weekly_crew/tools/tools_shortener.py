import os
import json
import requests
import secrets
import string
from dotenv import load_dotenv

# service Tiny Url 
def tiny_shorten_url(url: str) -> str:
    api_url = f"https://tinyurl.com/api-create.php?url={url}"
    response = requests.get(api_url)
    if response.status_code == 200:
        return response.text
    else:
        raise Exception(f"Erreur API TinyURL: {response.status_code}")
    
# Manual Shortener
_ALPHABET = string.ascii_letters + string.digits  # conforme au pattern côté serveur
_ALIAS_LEN = 6  # max 6 caractères (exigence)

def _rand_alias(n: int = _ALIAS_LEN) -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(n))

def shorten_url(url: str) -> str:
    """
    Raccourcit `url` via l'API FastAPI du raccourcisseur.
    - Charge .env (URLSHORT_BASE_URL, API_KEY_URL_SHORTENER)
    - Génère un alias aléatoire (≤6 chars, ici 6)
    - Tente plusieurs alias si collision (HTTP 409)
    Retourne la `short_url` (str).

    Exceptions:
      - RuntimeError si configuration manquante ou si l'API renvoie une erreur.
    """
    load_dotenv()  # idempotent

    # URLSHORT_API_URL : URL interne Docker pour l'appel POST /shorten (ex: http://buzz-crew-short-feedback-api:8004/s)
    # URLSHORT_BASE_URL : URL externe pour les liens dans les emails (ex: http://localhost:8004/s)
    # Si URLSHORT_API_URL n'est pas défini, on tombe back sur URLSHORT_BASE_URL.
    api_origin = (
        os.getenv("URLSHORT_API_URL") or
        os.getenv("URLSHORT_BASE_URL", "http://localhost:8000/s") or ""
    ).rstrip("/")
    api_key = os.getenv("API_KEY_URL_SHORTENER")

    if not api_origin:
        raise RuntimeError("URLSHORT_API_URL ou URLSHORT_BASE_URL manquant dans .env")
    if not api_key:
        raise RuntimeError("API_KEY_URL_SHORTENER manquant dans .env")

    endpoint = f"{api_origin}/shorten"
    headers = {"X-API-Key": api_key, "Content-Type": "application/json"}

    # On limite le nombre de tentatives en cas de collision d'alias
    for _ in range(12):  # 12 essais pour être large
        alias = _rand_alias()
        payload = {"url": url, "alias": alias}
        try:
            resp = requests.post(endpoint, headers=headers, json=payload, timeout=10)
        except requests.RequestException as e:
            raise RuntimeError(f"Erreur réseau lors de l'appel à {endpoint}: {e}") from e

        if resp.status_code == 200:
            try:
                data = resp.json()
            except json.JSONDecodeError:
                raise RuntimeError(f"Réponse API invalide (JSON): {resp.text}")
            short_url = data.get("short_url")
            if not short_url:
                raise RuntimeError(f"Réponse API sans 'short_url': {data}")
            return short_url

        if resp.status_code == 409:
            # Alias déjà utilisé → on retente avec un nouvel alias
            continue

        # Autre erreur de l'API : on remonte le contenu pour debug
        raise RuntimeError(f"Erreur API {resp.status_code}: {resp.text}")

    raise RuntimeError("Impossible de générer un alias disponible après plusieurs tentatives.")
