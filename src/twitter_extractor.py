# twitter_collect_rank.py
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import time
from datetime import datetime, timezone
from typing import Optional, List, Dict, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests
from dotenv import load_dotenv

# Import du système de logging hiérarchique unifié
from tools.unified_logging import log_emoji, log_section_start, log_section_end

# ==============================================================================
# Chargement .env
# ==============================================================================
load_dotenv()

API_BASE = "https://api.twitterapi.io/twitter/tweet/advanced_search"

# ------------------------------------------------------------------------------
# Globaux demandés (valeurs/défauts CONSERVÉS)
# ------------------------------------------------------------------------------
TWITTER_QPS = float(os.getenv("TWITTERAPIIO_QPS", 8))
TWITTER_BURST = int(os.getenv("TWITTERAPIIO_BURST", max(1, int(TWITTER_QPS))))
TWITTER_PAGES = int(os.getenv("TWITTERAPIIO_PAGES", 1))

UNSHORTEN_QPS = float(os.getenv("UNSHORTEN_QPS", 2))
UNSHORTEN_BURST = int(os.getenv("UNSHORTEN_BURST", max(1, int(UNSHORTEN_QPS))))

LANG = os.getenv("TWITTERAPIIO_LANG", "fr").strip()  # ex: fr
SINCE = os.getenv("TWITTERAPIIO_SINCE", "2025-10-07_00:00:00").strip()  # ex: 2025-09-09_00:00:00_UTC
UNTIL = os.getenv("TWITTERAPIIO_UNTIL", "2025-10-09_00:00:00").strip()  # ex: 2025-10-09_00:00:00_UTC
TOPIC = os.getenv("TWITTERAPIIO_TOPIC", '("llm" OR "IA générative" OR "gen ai" OR "OpenAI")').strip()

WHITELIST_DOMAINS = [d.strip().lower() for d in os.getenv("WHITELIST_DOMAINS", "").split(",") if d.strip()]
DOMAIN_BOOST = float(os.getenv("DOMAIN_BOOST", 1.2))

OUTPUT_JSON = os.getenv("OUTPUT_JSON", "./twitter/tweets_top.json")
TOPK = int(os.getenv("TOPK", 20))
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# Ollama
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11435 ").rstrip("/")
OLLAMA_EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
OLLAMA_TIMEOUT = float(os.getenv("OLLAMA_TIMEOUT", 20))
EMBED_SIM_THRESHOLD = float(os.getenv("EMBED_SIM_THRESHOLD", 0.88))

# ------------------------------------------------------------------------------
# Paramètres "coût de récupération" & adaptation QPS
# ------------------------------------------------------------------------------
STATE_DIR = os.getenv("STATE_DIR", "./state").strip()  # dossier pour fichiers d'état
CANDIDATE_POOL_FACTOR = float(os.getenv("CANDIDATE_POOL_FACTOR", 3.0))  # early-stop cible

# Seuils amont (réduisent le bruit dès la requête)
MIN_LIKES = int(os.getenv("MIN_LIKES", 0))
MIN_RETWEETS = int(os.getenv("MIN_RETWEETS", 0))
MIN_REPLIES = int(os.getenv("MIN_REPLIES", 0))
MIN_QUOTES = int(os.getenv("MIN_QUOTES", 0))

# Caps coût fin de pipeline
MAX_UNSHORTEN = int(float(os.getenv("MAX_UNSHORTEN", 120)))    # N premiers pour unshorten
MAX_EMBEDDINGS = int(float(os.getenv("MAX_EMBEDDINGS", 60)))   # M premiers pour embeddings

# QPS adaptatif (réagit aux 429)
ADAPTIVE_QPS = os.getenv("ADAPTIVE_QPS", "true").lower() in ("1", "true", "yes")
MIN_QPS = float(os.getenv("MIN_QPS", 1.0))
MAX_QPS = float(os.getenv("MAX_QPS", TWITTER_QPS))
QPS_DOWN_FACTOR = float(os.getenv("QPS_DOWN_FACTOR", 0.7))
QPS_UP_STEP = float(os.getenv("QPS_UP_STEP", 0.25))
SUCCESS_FOR_STEP = int(os.getenv("SUCCESS_FOR_STEP", 6))
INTER_PAGE_SLEEP = float(os.getenv("INTER_PAGE_SLEEP", 0.25))

# Clé API twitterapi.io (requise)
API_KEY = os.getenv("TWITTERAPIIO_KEY", "").strip()
if not API_KEY:
    raise RuntimeError("TWITTERAPIIO_KEY est requis dans l'environnement / .env")

# ==============================================================================
# Logging - Système unifié
# ==============================================================================
# Le système de logging unifié est maintenant utilisé

# ==============================================================================
# QPS limiter (token bucket)
# ==============================================================================
class QPSLimiter:
    """Token bucket simple. Appeler acquire() avant chaque appel réseau régulé.
    Le champ .qps peut être ajusté à chaud (mode adaptatif).
    """

    def __init__(self, qps: float, burst: int = 1, jitter: float = 0.05):
        if qps <= 0:
            raise ValueError("qps doit être > 0")
        self.qps = float(qps)
        self.capacity = max(1, int(burst))
        self.tokens = float(self.capacity)
        self.last = time.monotonic()
        self.jitter = float(jitter)

    def acquire(self):
        """Bloque jusqu'à ce qu'un jeton soit disponible, puis le consomme."""
        while True:
            now = time.monotonic()
            elapsed = now - self.last
            self.last = now
            self.tokens = min(self.capacity, self.tokens + elapsed * self.qps)
            if self.tokens >= 1.0:
                self.tokens -= 1.0
                if self.jitter > 0:
                    time.sleep(random.uniform(0, self.jitter / max(1e-6, self.qps)))
                return
            need = 1.0 - self.tokens
            wait = need / self.qps
            if self.jitter > 0:
                wait += random.uniform(0, self.jitter / max(1e-6, self.qps))
            time.sleep(max(0.0, wait))

# ==============================================================================
# State incrémental par requête (un fichier par "signature" de requête)
# ==============================================================================
def _ensure_state_dir():
    """Crée le répertoire d'état si nécessaire."""
    os.makedirs(STATE_DIR, exist_ok=True)

def _query_signature(topic: str, lang: str, until: str,
                     min_likes: int, min_retweets: int, min_replies: int, min_quotes: int,
                     links_only: bool, exclude_media: bool) -> str:
    """Construit une signature stable (indépendante du `since`) de la requête.
    Sert à nommer le fichier d'état (un par requête logique).
    """
    sig = (
        f"topic={topic}|lang={lang}|until={until}"
        f"|likes>={min_likes}|rt>={min_retweets}|repl>={min_replies}|quot>={min_quotes}"
        f"|links={links_only}|nomedia={exclude_media}"
    )
    return hashlib.sha256(sig.encode("utf-8")).hexdigest()

def _state_path_for_signature(sig: str) -> str:
    """Chemin du fichier d'état pour une signature donnée."""
    return os.path.join(STATE_DIR, f"state_{sig}.json")

def load_since_from_state(sig: str, fallback_since: str) -> str:
    """Charge le 'since' depuis le fichier d'état (ou fallback si absent)."""
    _ensure_state_dir()
    path = _state_path_for_signature(sig)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            since = (data.get("since") or "").strip()
            if since:
                return since
    except FileNotFoundError:
        pass
    except Exception as e:
        log.warning("Lecture state échouée (%s), on repart sur fallback_since.", e)
    return fallback_since

def save_since_to_state(sig: str, since_value: str):
    """Enregistre le 'since' le plus récent dans le fichier d'état."""
    _ensure_state_dir()
    path = _state_path_for_signature(sig)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"since": since_value}, f, ensure_ascii=False, indent=2)
        log.info("State mis à jour: %s -> since=%s", path, since_value)
    except Exception as e:
        log.warning("Impossible d'écrire le state (%s): %s", path, e)

# ==============================================================================
# Unshorten + canonicalisation (liens vers sites)
# ==============================================================================
SHORTENER_HOSTS = {
    "t.co","bit.ly","bitly.com","tinyurl.com","buff.ly","ow.ly","goo.gl","lnkd.in",
    "trib.al","dlvr.it","feedproxy.google.com","shorturl.at","rebrand.ly","ift.tt",
    "link.medium.com","lnk.to","smarturl.it","geni.us","cutt.ly","t.ly"
}
EXCLUDE_HOSTS = {"x.com", "www.x.com", "twitter.com", "mobile.twitter.com", "t.co"}
MEDIA_HOSTS   = {"pbs.twimg.com", "video.twimg.com", "ton.twimg.com", "abs.twimg.com"}

def _strip_www(host: str) -> str:
    host = (host or "").lower().strip()
    return host[4:] if host.startswith("www.") else host

def _normalize_special_hosts(host: str, path: str, query: list[tuple[str, str]]) -> tuple[str, str, list[tuple[str, str]]]:
    # YouTube: youtu.be/<id> -> youtube.com/watch?v=<id>
    if host == "youtu.be" and path.strip("/"):
        vid = path.strip("/")
        host = "youtube.com"
        path = "/watch"
        query = [("v", vid)] + [kv for kv in query if kv[0] != "v"]
    # Twitter alias
    if host == "twitter.com":
        host = "x.com"
    # Sous-domaines mobiles/AMP
    if host.startswith("m."):
        host = host[2:]
    if path.endswith("/amp"):
        path = path.removesuffix("/amp")
    query = [(k, v) for (k, v) in query if k.lower() != "amp"]
    return host, path, query

def canonical_url(u: str, scheme_insensitive: bool = True) -> Optional[str]:
    """Normalise une URL pour dédup/filtrage site web."""
    if not u:
        return None
    try:
        p = urlparse(u)
        if not p.scheme or not p.netloc:
            return None

        scheme = p.scheme.lower()
        host = _strip_www(p.netloc)
        path = re.sub(r"/{2,}", "/", p.path or "/")

        qs = [(k, v) for (k, v) in parse_qsl(p.query, keep_blank_values=True)]
        qs = [(k, v) for (k, v) in qs if k.lower() not in {"ref", "fbclid", "gclid"} and not k.lower().startswith("utm_")]
        qs.sort(key=lambda kv: (kv[0], kv[1]))

        host, path, qs = _normalize_special_hosts(host, path, qs)

        if scheme_insensitive:
            scheme = "https"

        # Exclusion: liens internes X/Twitter et hôtes médias
        if host in EXCLUDE_HOSTS or host in MEDIA_HOSTS:
            return None

        return urlunparse((scheme, host, path, "", urlencode(qs, doseq=True), ""))
    except Exception:
        return None

def _netloc(u: str) -> str:
    try:
        return _strip_www(urlparse(u).netloc)
    except Exception:
        return ""

def unshorten(url: str, *, limiter: Optional[QPSLimiter] = None, timeout: float = 10.0) -> str:
    """Suit les redirections si host ∈ SHORTENER_HOSTS (pas de cache)."""
    try:
        host = _netloc(url)
        if host not in SHORTENER_HOSTS:
            return url
        if limiter:
            limiter.acquire()
        # HEAD est souvent bloqué → GET stream (on ne lit pas le body)
        r = requests.get(url, allow_redirects=True, timeout=timeout, stream=True)
        return r.url
    except Exception:
        return url

def extract_canonical_urls(tweet: dict, *, resolve_shorteners: bool = True, limiter: Optional[QPSLimiter] = None) -> Set[str]:
    """Retourne un set d'URLs externes canonisées (sites), éventuellement après unshorten."""
    urls: Set[str] = set()
    entities = tweet.get("entities") or {}
    candidates: List[str] = []

    # URLs exposées par twitterapi.io
    for uobj in entities.get("urls", []) or []:
        for key in ("expanded_url", "expandedUrl", "unwound_url", "url", "display_url"):
            raw = uobj.get(key)
            if raw:
                candidates.append(raw)

    # Parfois l'URL du tweet lui-même
    raw = tweet.get("url")
    if raw:
        candidates.append(raw)

    for raw in candidates:
        final = unshorten(raw, limiter=limiter) if resolve_shorteners else raw
        cu = canonical_url(final)
        if cu:
            urls.add(cu)
    return urls

# ==============================================================================
# Embeddings (Ollama) + Similarité Cosine
# ==============================================================================
def embed_texts_ollama(texts: List[str]) -> List[List[float]]:
    """Appelle Ollama /api/embeddings (fallback 'prompt' si 'input' échoue)."""
    out: List[List[float]] = []
    for t in texts:
        try:
            r = requests.post(
                f"{OLLAMA_BASE_URL}/api/embeddings",
                json={"model": OLLAMA_EMBED_MODEL, "input": t},
                timeout=OLLAMA_TIMEOUT,
            )
            if r.status_code >= 400:
                # fallback pour certaines versions d'Ollama
                r = requests.post(
                    f"{OLLAMA_BASE_URL}/api/embeddings",
                    json={"model": OLLAMA_EMBED_MODEL, "prompt": t},
                    timeout=OLLAMA_TIMEOUT,
                )
            r.raise_for_status()
            data = r.json()
            if "embedding" in data and isinstance(data["embedding"], list):
                emb = data["embedding"]
            elif "embeddings" in data and isinstance(data["embeddings"], list) and data["embeddings"]:
                emb = data["embeddings"][0]
            else:
                raise RuntimeError("Réponse Ollama invalide (pas d'embedding).")
            out.append(emb)
        except Exception as e:
            logging.getLogger("twitter_rank.embed").warning("Ollama embedding error: %s", e)
            out.append([])
    return out

def cosine_sim(a: List[float], b: List[float]) -> float:
    """Similarité cosinus entre deux vecteurs (0..1)."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)

# ==============================================================================
# Construction de la query (liens vers sites + seuils)
# ==============================================================================
def build_query(topic: str,
                lang: str = "",
                since: str = "",
                until: str = "",
                links_only: bool = True,
                exclude_media: bool = True,
                min_likes: int = 0,
                min_retweets: int = 0,
                min_replies: int = 0,
                min_quotes: int = 0) -> str:
    """Construit une query de recherche avancée compatible twitterapi.io."""
    parts = [f"({topic})"]
    if lang:
        parts.append(f"lang:{lang}")
    if since:
        parts.append(f"since:{since}")
    if until:
        parts.append(f"until:{until}")
    if links_only:
        parts.append("filter:links")
        if exclude_media:
            parts.append("-filter:media")
    if min_likes > 0:
        parts.append(f"min_faves:{min_likes}")
    if min_retweets > 0:
        parts.append(f"min_retweets:{min_retweets}")
    if min_replies > 0:
        parts.append(f"min_replies:{min_replies}")
    if min_quotes > 0:
        parts.append(f"min_quotes:{min_quotes}")
    # Anti-bruit simple (optionnel) — commente si tu ne le souhaites pas :
    # parts += ["-giveaway", "-airdrop", "-nft", "-casino", "-recrutement", "-job", "-bonplan"]
    return " ".join(parts)

# ==============================================================================
# Collecte via twitterapi.io (QPS adaptatif, cap de pages + early-stop)
# ==============================================================================
def fetch_tweets(query: str,
                 query_type: str,
                 pages: int,
                 *,
                 api_key: str,
                 limiter: QPSLimiter,
                 max_items: Optional[int] = None,
                 timeout: float = 30.0) -> List[dict]:
    """Récupère jusqu'à `pages` pages, avec early-stop et QPS adaptatif."""
    headers = {"X-API-Key": api_key}
    cursor = ""
    out: List[dict] = []
    seen: Set[str] = set()

    success_streak = 0
    base_logger = logging.getLogger("twitter_rank.fetch")

    for page_idx in range(max(1, pages)):
        if max_items is not None and len(out) >= max_items:
            break

        params = {"query": query, "queryType": query_type}
        if cursor:
            params["cursor"] = cursor

        limiter.acquire()
        attempt = 0
        while True:
            try:
                resp = requests.get(API_BASE, headers=headers, params=params, timeout=timeout)
            except requests.RequestException as e:
                attempt += 1
                wait = min(60, 2 ** attempt) + random.uniform(0, 0.5)
                base_logger.warning("Net error (%s). Retry in %.2fs (QPS=%.2f)", e, wait, limiter.qps)
                time.sleep(wait)
                limiter.acquire()
                continue

            if resp.status_code == 429:
                attempt += 1
                ra = resp.headers.get("Retry-After")
                if ra:
                    try:
                        wait = float(ra)
                    except ValueError:
                        wait = min(60, 2 ** attempt) + random.uniform(0, 0.5)
                else:
                    wait = min(60, 2 ** attempt) + random.uniform(0, 0.5)

                if ADAPTIVE_QPS:
                    new_qps = max(MIN_QPS, min(MAX_QPS, limiter.qps * QPS_DOWN_FACTOR))
                    if new_qps < limiter.qps:
                        base_logger.warning("429 rate limit. Retry in %.2fs; QPS %.2f → %.2f",
                                            wait, limiter.qps, new_qps)
                        limiter.qps = new_qps
                    else:
                        base_logger.warning("429 rate limit. Retry in %.2fs", wait)
                else:
                    base_logger.warning("429 rate limit. Retry in %.2fs", wait)

                time.sleep(wait)
                limiter.acquire()
                success_streak = 0
                continue

            resp.raise_for_status()
            break

        success_streak += 1
        if ADAPTIVE_QPS and success_streak >= SUCCESS_FOR_STEP and limiter.qps < MAX_QPS:
            old = limiter.qps
            limiter.qps = min(MAX_QPS, limiter.qps + QPS_UP_STEP)
            success_streak = 0
            base_logger.info("Adaptive QPS: %.2f → %.2f", old, limiter.qps)

        j = resp.json()

        for t in (j.get("tweets") or []):
            tid = t.get("id")
            if not tid or tid in seen:
                continue
            seen.add(tid)
            out.append(t)
            if max_items is not None and len(out) >= max_items:
                break

        if not j.get("has_next_page") or not j.get("next_cursor"):
            break
        cursor = j["next_cursor"]

        if INTER_PAGE_SLEEP > 0:
            time.sleep(INTER_PAGE_SLEEP)

    return out

# ==============================================================================
# Scoring léger (pertinence) & boost domaines whitelist
# ==============================================================================
def relevance_score(tweet: dict, whitelist_domains: Set[str]) -> float:
    """Score = ER * 1000 * decay + 0.05*has_link ; boost si domaine whiteliste."""
    likes = tweet.get("likeCount", 0) or 0
    rts = tweet.get("retweetCount", 0) or 0
    reps = tweet.get("replyCount", 0) or 0
    quotes = tweet.get("quoteCount", 0) or 0
    engagement = likes + rts + reps + quotes

    author = tweet.get("author", {}) or {}
    followers = max(1, author.get("followers", 1) or 1)
    er = engagement / followers

    created = tweet.get("createdAt")
    try:
        if created and created.endswith("Z"):
            created_dt = datetime.fromisoformat(created[:-1] + "+00:00")
        else:
            created_dt = datetime.fromisoformat(created) if created else datetime.now(timezone.utc)
        created_dt = created_dt.astimezone(timezone.utc)
    except Exception:
        created_dt = datetime.now(timezone.utc)
    age_h = max(1.0, (datetime.now(timezone.utc) - created_dt).total_seconds() / 3600.0)
    decay = 0.5 ** (age_h / 24.0)

    has_link = 1.0 if (tweet.get("entities", {}) or {}).get("urls") else 0.0
    score = er * 1000.0 * decay + 0.05 * has_link

    urls = extract_canonical_urls(tweet, resolve_shorteners=False)
    domains = {_strip_www(urlparse(u).netloc) for u in urls}
    if any(d in whitelist_domains for d in domains):
        score *= DOMAIN_BOOST

    return score

# ==============================================================================
# Dédup & Orchestration fin (URL → embeddings)
# ==============================================================================
def dedupe_and_rank(
    tweets: List[dict],
    *,
    top_k: int,
    embed_sim_threshold: float,
    unshorten_qps: float,
    unshorten_burst: int,
    whitelist_domains: Optional[Set[str]] = None,
) -> List[dict]:
    """Pipeline cost-aware:
       1) score léger + tri
       2) unshorten+canonicalisation sur N premiers
       3) dédup URL
       4) embeddings sur M premiers restants + dédup cosine
    """
    wl = {d.strip().lower() for d in (whitelist_domains or set()) if d.strip()}

    # 1) scoring
    scored: List[Tuple[float, dict]] = [(relevance_score(t, wl), t) for t in tweets]
    scored.sort(key=lambda x: x[0], reverse=True)

    # 2) limiter l'unshorten aux N meilleurs
    unshorten_limiter = QPSLimiter(unshorten_qps, unshorten_burst, jitter=0.05)
    candidates: List[dict] = []
    for s, tw in scored[:max(MAX_UNSHORTEN, top_k)]:
        urls = extract_canonical_urls(tw, resolve_shorteners=True, limiter=unshorten_limiter)
        if urls:
            tw["_score"] = s
            tw["_canonical_urls"] = sorted(urls)
            candidates.append(tw)

    # 3) dédup URL
    seen_urls: Set[str] = set()
    url_dedup: List[dict] = []
    for tw in candidates:
        if any(u in seen_urls for u in tw["_canonical_urls"]):
            continue
        url_dedup.append(tw)
        seen_urls.update(tw["_canonical_urls"])

    # 4) embeddings sur M premiers
    pool = url_dedup[:max(MAX_EMBEDDINGS, top_k)]
    texts = [t.get("text", "") for t in pool]
    embs = embed_texts_ollama(texts)

    selected: List[dict] = []
    selected_embs: List[List[float]] = []
    for tw, emb in zip(pool, embs):
        is_dup = False
        for prev in selected_embs:
            if cosine_sim(emb, prev) >= embed_sim_threshold:
                is_dup = True
                break
        if is_dup:
            continue
        selected.append(tw)
        selected_embs.append(emb)
        if len(selected) >= top_k:
            break

    # Compléter si besoin (sans embeddings supplémentaires)
    i = len(pool)
    while len(selected) < top_k and i < len(url_dedup):
        selected.append(url_dedup[i])
        i += 1

    return selected

# ==============================================================================
# Orchestration haute : Top d'abord, Latest si besoin, state par requête
# ==============================================================================
def main():
    log.info("Démarrage collecte (Top → Latest si besoin), réduction coût & pertinence…")

    # Signature de requête SANS 'since' pour réutiliser le même fichier state
    sig = _query_signature(
        topic=TOPIC, lang=LANG, until=UNTIL,
        min_likes=MIN_LIKES, min_retweets=MIN_RETWEETS, min_replies=MIN_REPLIES, min_quotes=MIN_QUOTES,
        links_only=True, exclude_media=True,
    )

    # since incrémental pour cette signature (ou fallback SINCE)
    dyn_since = load_since_from_state(sig, SINCE)

    # Query stricte: liens vers sites + seuils
    base_query = build_query(
        TOPIC, LANG, dyn_since, UNTIL,
        links_only=True, exclude_media=True,
        min_likes=MIN_LIKES, min_retweets=MIN_RETWEETS, min_replies=MIN_REPLIES, min_quotes=MIN_QUOTES,
    )
    log.info("Query: %s", base_query)

    # Early-stop pool cible (ex: 3 * TOPK)
    target_pool = int(max(TOPK, TOPK * CANDIDATE_POOL_FACTOR))
    log.info("Pool cible (early-stop): %d", target_pool)

    api_limiter = QPSLimiter(TWITTER_QPS, TWITTER_BURST, jitter=0.05)

    # 1) TOP d'abord (moins de bruit)
    top = fetch_tweets(
        base_query, "Top", TWITTER_PAGES,
        api_key=API_KEY, limiter=api_limiter, max_items=target_pool,
    )
    tweets_map: Dict[str, dict] = {t["id"]: t for t in top if t.get("id")}
    log.info("Collecte Top: %d", len(tweets_map))

    # 2) Si insuffisant, LASTEST en complément (early-stop à remaining)
    if len(tweets_map) < target_pool:
        remaining = target_pool - len(tweets_map)
        latest = fetch_tweets(
            base_query, "Latest", TWITTER_PAGES,
            api_key=API_KEY, limiter=api_limiter, max_items=remaining,
        )
        for t in latest:
            tid = t.get("id")
            if tid and tid not in tweets_map:
                tweets_map[tid] = t
        log.info("Collecte Latest (complément): +%d (total %d)", len(latest), len(tweets_map))
    else:
        log.info("Pool cible atteint avec 'Top' uniquement.")

    tweets = list(tweets_map.values())

    # Garde-fou : ne garder que les tweets avec au moins une URL externe (rapide, sans unshorten)
    tweets = [t for t in tweets if extract_canonical_urls(t, resolve_shorteners=False)]
    log.info("Tweets avec URL(s) externe(s): %d", len(tweets))

    # Fin de pipeline (cost-aware)
    selected = dedupe_and_rank(
        tweets,
        top_k=TOPK,
        embed_sim_threshold=EMBED_SIM_THRESHOLD,
        unshorten_qps=UNSHORTEN_QPS,
        unshorten_burst=UNSHORTEN_BURST,
        whitelist_domains=set(WHITELIST_DOMAINS),
    )

    # Mettre à jour le since incrementally (max createdAt vu)
    newest = max((t.get("createdAt") for t in tweets if t.get("createdAt")), default=None)
    if newest:
        save_since_to_state(sig, newest)

    # Export JSON final
    os.makedirs(os.path.dirname(OUTPUT_JSON) or ".", exist_ok=True)
    out_items = []
    for t in selected:
        au = t.get("author") or {}
        out_items.append({
            "id": t.get("id"),
            "createdAt": t.get("createdAt"),
            "text": t.get("text"),
            "tweet_url": t.get("url"),
            "author": {
                "id": au.get("id"),
                "userName": au.get("userName"),
                "name": au.get("name"),
                "followers": au.get("followers"),
                "isBlueVerified": au.get("isBlueVerified"),
            },
            "public_metrics": {
                "likeCount": t.get("likeCount", 0),
                "retweetCount": t.get("retweetCount", 0),
                "replyCount": t.get("replyCount", 0),
                "quoteCount": t.get("quoteCount", 0),
            },
            "canonical_final_urls": t.get("_canonical_urls", []),
            "score": round(t.get("_score", 0.0), 6),
        })

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(out_items, f, ensure_ascii=False, indent=2)
    log.info("Écrit: %s (Top %d)", OUTPUT_JSON, len(out_items))


if __name__ == "__main__":
    main()
