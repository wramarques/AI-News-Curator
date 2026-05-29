# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# Buzz Weekly Crew

## Project Overview

**Buzz Weekly Crew** is an AI-powered news curation and content synthesis system built on the [CrewAI](https://github.com/joaomdmoura/crewAI) framework. It automatically aggregates articles from multiple sources (RSS feeds, Bing, Mastodon), processes them through a multi-agent pipeline, and generates professional markdown reports distributed by email.

**Primary use case:** Automate "The Weekly Buzz" editorial blog with AI-driven article selection, summarization, and formatting — in French.

---

## Architecture

### Entry Points

| Command | File | Description |
|---------|------|-------------|
| `POST /crew/run` | [src/crew/router.py](src/crew/router.py) | API principale — déclenche le pipeline pour un site |
| `POST /crew/run-all` | [src/crew/router.py](src/crew/router.py) | Lance tous les sites actifs en parallèle |
| `POST /jobs/{job_id}/cancel` | [src/scrapers/api.py](src/scrapers/api.py) | Annuler un job en cours (pending/running) |
| `python src/main.py` | [src/main.py](src/main.py) | Scheduler APScheduler (legacy) |
| `poetry run buzz_weekly_crew` | [src/buzz_weekly_crew/main.py](src/buzz_weekly_crew/main.py) | Kickoff direct pour un site |

### Pipeline séquentiel actif (6 tâches)

```
extract_rss_task_all_in_one   →  1_extracted_rss.json
        ↓
group_similar_content_task    →  5_1_save_similar_content.json
        ↓
select_articles_task          →  5_selected_articles.json
        ↓
save_sent_hash_task           →  5_1_save_sent_hash.json
        ↓
format_task                   →  6_final_result.md
        ↓
inject_toc_task               →  6_final_result_with_toc.md
        ↓
email_task                    →  7_gmail_sent.json
```

> **Important :** `format_task` et `formatter` ne sont pas décorés `@task`/`@agent`. Ils sont passés explicitement dans `tasks=[...]` et `agents=[...]` du `@crew`. CrewAI n'écrit pas automatiquement `output_file` dans ce cas — les callbacks écrivent les fichiers manuellement.

### Règle callback vs output_file

Pour toutes les tâches critiques, le fichier de sortie est écrit **dans le callback Python**, pas par CrewAI. Le callback reçoit `output.raw` (JSON ou texte brut de l'agent) et l'écrit via `open(..., "w")`. Cela contourne les cas où CrewAI échoue silencieusement à persister `output_file`.

---

## Stack Docker (production)

| Container | Port | Rôle |
|-----------|------|------|
| `buzz-crew-main` | 8006 | API crew — `POST /crew/run` |
| `buzz-crew-scrapers-api` | 8005 | API scrapers + jobs + logs |
| `buzz-crew-postgres` | 5432 | DB jobs, job_logs, airflow |
| `buzz-crew-ollama` | 11435  | LLM local (gemma3:1b) |
| `buzz-crew-airflow-webserver` | 8080 | Orchestration DAGs |
| `buzz-crew-airflow-scheduler` | — | Exécution des DAGs |
| `buzz-crew-short-feedback-api` | 8004 | Accept/Reject articles |
| `buzz-crew-grafana` | 3001 | Dashboards monitoring |
| `buzz-crew-pgadmin` | 5051 | Admin PostgreSQL |

### Commandes utiles

```bash
# Déclencher un run SEO
curl -X POST http://localhost:8006/crew/run \
  -H "Content-Type: application/json" \
  -d '{"site_id": "SEO", "mode": "async"}'

# Avec overrides (test rapide)
curl -X POST http://localhost:8006/crew/run \
  -H "Content-Type: application/json" \
  -d '{"site_id": "SEO", "mode": "async", "config_overrides": {"delta_days": 1, "number_of_articles_extract_from_each_feed": 2}}'

# Logs d'un job
curl "http://localhost:8005/jobs/{job_id}/logs"

# Annuler un job en cours (pending/running)
curl -X POST "http://localhost:8005/jobs/{job_id}/cancel"

# Nettoyer les zombie jobs (après restart container)
docker exec buzz-crew-postgres psql -U buzz -d buzzjobs -c \
  "UPDATE jobs SET status='failed', error='Zombie job', finished_at=NOW() WHERE status IN ('running','pending');"
```

---

## Airflow DAG Factory

[dags/buzz_weekly_dag_factory.py](dags/buzz_weekly_dag_factory.py) génère un DAG par site actif dans `config.json`.

Structure : `[feed_scraper, bing_scraper, mastodon_scraper]` (parallèle) → `crew_run` (séquentiel).

Pendant le polling, `_stream_job_logs` appelle `GET /jobs/{job_id}/logs?since_id=N` toutes les 20s et relaie les logs internes dans l'interface Airflow.

---

## Key Files

### Core

| File | Purpose |
|------|---------|
| [src/buzz_weekly_crew/crew.py](src/buzz_weekly_crew/crew.py) | Définition CrewAI — agents, tâches, callbacks |
| [src/crew/router.py](src/crew/router.py) | FastAPI router — `POST /crew/run` |
| [src/buzz_weekly_crew/models.py](src/buzz_weekly_crew/models.py) | Pydantic : `ArticleFeed`, `ArticlesFeeds`, `Report` |
| [src/buzz_weekly_crew/tools/browser_pool.py](src/buzz_weekly_crew/tools/browser_pool.py) | Pool Chrome thread-safe (max 3) |
| [src/buzz_weekly_crew/tools/tools_litellm.py](src/buzz_weekly_crew/tools/tools_litellm.py) | LiteLLM wrapper (résumés Ollama) |
| [src/scrapers/api.py](src/scrapers/api.py) | API scrapers + endpoints `/jobs` |
| [src/scrapers/pg_log_handler.py](src/scrapers/pg_log_handler.py) | Handler logging → PostgreSQL `job_logs` |
| [src/tools/unified_logging.py](src/tools/unified_logging.py) | `log_emoji()` — logging centralisé |

### Documentation

| File | Contenu |
|------|---------|
| [docs/crew.md](docs/crew.md) | Mécanique complète du pipeline CrewAI |
| [docs/logging.md](docs/logging.md) | Architecture logging : DB, endpoints, DAG streaming |

### Config

| File | Purpose |
|------|---------|
| [src/buzz_weekly_crew/config/agents.yaml](src/buzz_weekly_crew/config/agents.yaml) | Prompts agents (en français) |
| [src/buzz_weekly_crew/config/tasks.yaml](src/buzz_weekly_crew/config/tasks.yaml) | Descriptions tâches (en français) |
| [src/buzz_weekly_crew/config/config.json](src/buzz_weekly_crew/config/config.json) | Config multi-sites |

---

## Logging

Trois niveaux complémentaires :

| Destination | Contenu | Accès |
|-------------|---------|-------|
| `job_logs` (PostgreSQL) | Tous les logs par `job_id` | `GET /jobs/{job_id}/logs` |
| `logs/buzz_weekly_crew_unified.log` | Callbacks + outils (bind mount) | Fichier local |
| `logs/crew_execution.log.txt` | Tâches CrewAI (status, output tronqué) | Fichier local |

Voir [docs/logging.md](docs/logging.md) pour le détail complet.

---

## Bugs résolus

### Rapport vide (0 articles)
**Cause :** `_coerce_to_articles_feeds` faisait `json.loads(raw)` sans strip des backticks markdown.  
**Fix :** strip ` ```json ... ``` ` avant parsing.

### `6_final_result.md` jamais écrit
**Cause :** `format_task` non décorée `@task` → CrewAI n'écrit pas `output_file`.  
**Fix :** `_format_callback` écrit explicitement `output.raw`.

### Email failed sur `FileNotFoundError`
**Fix :** fallback sur `6_final_result.md` si `6_final_result_with_toc.md` absent.

### Browser pool kill browsers actifs
**Fix :** cleanup ignore les instances dont le thread est encore vivant.

### Logs callbacks perdus au restart Docker
**Fix :** remplacement `print()` → `log_emoji()` → persist bind-mount + DB.

### Annulation des jobs en cours
**Fix :** `POST /jobs/{job_id}/cancel` + statuts `cancelling`/`cancelled` + flag `cancel_requested` en DB.

### Timeout scraper DAG trop court
**Cause :** preprocessing Ollama CPU peut dépasser 3600s (bing IA mesuré à 235 min).  
**Fix :** `SCRAPER_POLL_TIMEOUT` 3600s → **14400s (4h)**, configurable via `.env`.

### LLM retourne du code au lieu de JSON
**Fix :** `_coerce_to_articles_feeds` tente extraction regex du premier bloc JSON avant d'abandonner.

### Liens Accept/Reject absents dans le mail
**Cause 1 :** champs `accept`/`reject` perdus — LLM ne les conserve pas dans sa réponse JSON.  
**Fix :** `_reinject_feedback_links()` reconstruit les liens depuis `cache/{site}/news/*.json` par hash.  
**Cause 2 :** `URLSHORT_BASE_URL`/`API_CLASSIFIER_FEEDBACK` pointaient vers hostname Docker interne.  
**Fix :** `.env` → `http://localhost:8004/...`

### JobLock désynchronisé après restart ou forçage SQL
**Cause :** lock purement en mémoire — restart le vide mais les jobs restent `running` en DB → 409 bloquant.  
**Fix :** `job_lock.py` réécrit DB-backed — `is_running()` interroge `jobs` directement.

---

## Configuration

### Variables `.env` clés

```bash
# LLM
MODEL_NAME=                   # Crew planning LLM (ex: groq/llama-3.3-70b-versatile)
LOCAL_MODEL_NAME=             # Résumés Ollama (ex: gemma3:1b)
LOCAL_MODEL_BASE_URL=         # Endpoint Ollama
OPENAI_API_KEY=               # Pour o4-mini (editor, formatter, researcher)
OLLAMA_TIMEOUT=180            # Timeout Ollama en secondes

# Content
RSS_FEEDS=                    # URLs flux RSS séparées par virgules
DELTA_DAYS=7                  # Fenêtre de fraîcheur articles
NUMBER_OF_ARTICLES_TO_KEEP=20
SIMILARITY_THRESHOLD=0.91

# Email
EMAIL_SENDER=
EMAIL_TO=
GMAIL_CREDENTIALS_FILE=

# Paths
CONFIG_PATH_FILE=             # JSON multi-sites
CACHE_DIR=
GENERATED_DIR=

# Logging
SCRAPERS_DB_LOG_ENABLED=true
SCRAPERS_DB_LOG_HANDLER_LEVEL=INFO
CREW_LOG=logs/crew_execution.log.txt

# Airflow
AIRFLOW_ADMIN_USER=
AIRFLOW_ADMIN_PASSWORD=
AIRFLOW_FERNET_KEY=
AIRFLOW_SECRET_KEY=
```

### Ports

| Service | Port hôte |
|---------|-----------|
| crew-main | 8006 |
| scrapers-api | 8005 |
| feedback-api | 8004 |
| airflow | 8080 |
| grafana | 3001 |
| pgadmin | 5051 |
| ollama | 11435  |

---

## Tests

Les tests sont des **smoke tests** qui mockent la couche PostgreSQL (via `InMemoryJobStore`) et les LLM/scrapers. Aucune infrastructure réelle n'est nécessaire.

```bash
# Dans le container buzz-crew-main ou buzz-crew-scrapers-api
docker exec buzz-crew-main pytest tests/ -x -v

# Tests d'un sous-module uniquement
docker exec buzz-crew-main pytest tests/scrapers/ -x
docker exec buzz-crew-main pytest tests/crew/ -x

# Localement (si les dépendances sont installées)
PYTHONPATH=src pytest tests/ -x
```

> **Note :** Le dossier `tests/` n'est pas inclus dans l'image Docker (le `Dockerfile` ne copie que `src/`, `templates/`, `local-dash/`). Pour `docker exec`, il faut donc que le dossier soit accessible via un bind-mount. En développement local, utiliser `PYTHONPATH=src pytest`.

### Architecture des fixtures de test

- `tests/scrapers/conftest.py` — remplace PostgreSQL par `InMemoryJobStore`, patche `init_db` et `register_pg_handler`
- `tests/crew/conftest.py` — même mécanique + mock de `BuzzWeeklyCrew.crew().kickoff()`
- `tests/conftest.py` — ajoute `src/` au `PYTHONPATH`

---

## Development Notes

### Annulation de jobs — architecture

L'annulation est **coopérative** : le flag est posé en DB et les workers le vérifient à chaque itération.

#### Cycle de vie des statuts

```
pending  →  cancelling  →  cancelled   (annulé pendant l'exécution)
pending  →  cancelled                  (annulé avant démarrage, immédiat)
running  →  cancelling  →  cancelled   (annulé pendant l'exécution)
```

#### Couches impactées

| Couche | Fichier | Mécanisme |
|--------|---------|----------|
| DB | [src/scrapers/db.py](src/scrapers/db.py) | Colonne `cancel_requested BOOLEAN` sur `jobs` |
| Store | [src/scrapers/job_store.py](src/scrapers/job_store.py) | `request_cancel()`, `is_cancel_requested()` |
| Port | [src/scrapers/ports.py](src/scrapers/ports.py) | Statuts `cancelling`, `cancelled` dans `JobStatus` |
| API | [src/scrapers/api.py](src/scrapers/api.py) | `POST /jobs/{job_id}/cancel` |
| Runners | bing/feed/mastodon/batch/crew routers | Check au démarrage + après exécution |
| Extracteurs | [src/bing_extractor.py](src/bing_extractor.py), [src/mastodon_extractor.py](src/mastodon_extractor.py), [src/buzz_weekly_crew/tools/tools_feed_extractor.py](src/buzz_weekly_crew/tools/tools_feed_extractor.py) | `_cancel_requested()` avant chaque URL et chaque article |

#### Comportement selon le moment de l'annulation

- **Job `pending`** → passe directement en `cancelled` (jamais démarré).
- **Job `running`** → passe en `cancelling` immédiatement. Le worker détecte le flag à la prochaine itération (boucle URL ou boucle article) et sort proprement → `cancelled`.
- **Job déjà terminé** (`success`/`failed`/`cancelled`) → aucun changement, retourne l'état actuel.

#### Purge
Les jobs `cancelled` sont inclus dans la purge TTL (`DELETE /jobs/purge`) au même titre que `success`/`failed`.

### Callbacks — règles clés
- Toujours utiliser `log_emoji()` (jamais `print()`) pour que les logs persistent en DB et en fichier.
- Toujours wrapper dans `try/except` avec `traceback.format_exc()` pour éviter les exceptions silencieuses.
- Toujours écrire `output_file` manuellement dans le callback si la tâche n'est pas décorée `@task`.

### `_coerce_to_articles_feeds`
Fonction statique centrale pour parser le JSON brut d'un agent en `ArticlesFeeds`. Gère :
- Backticks markdown (` ```json ... ``` `)
- Liste directe au lieu d'objet `{title, description, sources}`
- Texte parasite / code autour du JSON (extraction regex du premier bloc `{...}` ou `[...]`)
- Retourne `None` avec log explicite si aucun JSON valide trouvé (ne plante plus)

### `_reinject_feedback_links`
Appelée dans `_select_articles_callback` après parsing. Charge `cache/{site}/news/*.json`, indexe par `hash`, réinjecte `accept`/`reject` sur les articles dont ces champs sont vides. Voir [docs/feedback.md](docs/feedback.md).

### Browser Pool
Max 3 instances Chrome concurrentes. Le cleanup n'expire que les instances orphelines (thread mort). Timeout Ollama à 180s pour éviter les kills prématurés.

### Zombie jobs
Au démarrage de l'API, `cleanup_zombie_jobs()` (dans `src/scrapers/db.py`) marque automatiquement tous les jobs `running`/`pending`/`cancelling` comme `failed`. Appelé depuis les deux `lifespan` (`src/scrapers/api.py` et `src/crew/api.py`). **Aucune intervention manuelle nécessaire après un restart.**

Si besoin de nettoyage manuel d'urgence :
```sql
UPDATE jobs SET status='failed', error='Zombie job', finished_at=NOW()
WHERE status IN ('running', 'pending', 'cancelling');
```

### JobLock DB-backed
`src/scrapers/job_lock.py` — plus d'état en mémoire. `is_running()` interroge directement `jobs` (statuts `running`/`cancelling`). Le verrou se libère dès que le job change de statut en DB, sans restart container.

### `find_project_root()`
Utilise `requirements.txt` comme marqueur racine (après suppression du `pyproject.toml`). Voir [src/buzz_weekly_crew/tools/tools_project.py](src/buzz_weekly_crew/tools/tools_project.py).

### Preprocessing Ollama — batch filtering
Voir [docs/preprocessing.md](docs/preprocessing.md). `filter_by_main_topic()` reécrit : chunks de ~800 chars + 1 appel Ollama batch par groupe au lieu de 1 appel par paragraphe (400-700 → 2-8 appels). Variables d'env : `FILTER_MIN_PARA_CHARS`, `FILTER_CHUNK_SIZE`, `FILTER_BATCH_CHARS`, `FILTER_CHARS_PER_TOKEN`, `FILTER_WINDOW_FRACTION`.

### Liens feedback dans les mails
Voir [docs/feedback.md](docs/feedback.md). Les URLs `accept`/`reject` doivent pointer vers `localhost:8004` (accessible depuis un navigateur externe), pas vers le hostname Docker interne. Variables `.env` : `URLSHORT_BASE_URL=http://localhost:8004/s`, `API_CLASSIFIER_FEEDBACK=http://localhost:8004/feedback/vote`.

### LiteLLM Patch
[src/buzz_weekly_crew/tools/patch_litellm.py](src/buzz_weekly_crew/tools/patch_litellm.py) doit être importé avant tout appel LiteLLM. C'est fait automatiquement dans `src/crew/router.py`.

### Content Language
Tous les prompts (agents.yaml, tasks.yaml) sont en **français**. Les rapports sont générés en français.
