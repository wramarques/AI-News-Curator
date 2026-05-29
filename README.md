# AI News Curator — Profile-Based Editorial Pipeline

An automated news curation system powered by [crewAI](https://crewai.com). It aggregates articles from multiple sources (RSS feeds, Bing, Mastodon), processes them through a multi-agent pipeline, and generates profile-tailored editorial digests delivered by email.

Each site has its own `persona_target` and `revelant_topics` that drive the editorial selection — the same pipeline produces different digests for a DSI, a DAF, an e-commerce director, or a data engineer.

![BigPicture](doc/Veille.png)

---

## Table of Contents

- [Architecture](#architecture)
  - [Docker Stack](#docker-stack)
  - [Pipeline Detail](#pipeline-detail)
  - [LLM Stack](#llm-stack)
  - [Data Sources](#data-sources)
  - [Feedback Links](#feedback-links)
  - [Deduplication](#deduplication)
  - [Logging](#logging)
  - [Monitoring (Grafana)](#monitoring-grafana)
  - [Orchestration (Airflow)](#orchestration-airflow)
- [Installation](#installation)
  - [Prerequisites](#prerequisites)
  - [Docker (Production)](#docker-production)
  - [Local (Development)](#local-development)
  - [Configuration](#configuration)
  - [Environment Variables](#environment-variables)
- [Usage](#usage)
- [Multi-Site Configuration](#multi-site-configuration)
- [LLM Models per Agent](#llm-models-per-agent)
- [Technical Choices](#technical-choices)

---

## Architecture

### Docker Stack

| Container | Port | Role |
|-----------|------|------|
| `buzz-crew-main` | 8006 | CrewAI pipeline API — `POST /crew/run` |
| `buzz-crew-scrapers-api` | 8005 | Scrapers API + job management + logs |
| `buzz-crew-postgres` | 5432 | Jobs DB, job logs, Airflow metadata |
| `buzz-crew-ollama` | 11435 | Local LLM for article summarization |
| `buzz-crew-airflow-webserver` | 8080 | DAG orchestration UI |
| `buzz-crew-airflow-scheduler` | — | Scheduled DAG execution |
| `buzz-crew-short-feedback-api` | 8004 | Accept/Reject article feedback links |
| `buzz-crew-grafana` | 3001 | Monitoring dashboards |
| `buzz-crew-pgadmin` | 5051 | PostgreSQL admin |

Two Docker Compose configurations are available:
- `docker-compose.yml` — CPU-only (default production)
- `docker-compose.override.gpu.yml` — NVIDIA GPU acceleration for Ollama (requires `nvidia-container-toolkit`)

```bash
# CPU (default)
docker compose up -d

# GPU
docker compose -f docker-compose.yml -f docker-compose.override.gpu.yml up -d
```

### Pipeline Detail

For each configured site, the pipeline runs 7 sequential tasks:

```
[feed_scraper + bing_scraper + mastodon_scraper]  ← parallel scraping (Airflow)
                        ↓
          extract_rss_task_all_in_one              → 1_extracted_rss.json
                        ↓
          group_similar_content_task               → 5_1_save_similar_content.json
                        ↓
          select_articles_task                     → 5_selected_articles.json
                        ↓
          save_sent_hash_task                      → 5_1_save_sent_hash.json
                        ↓
          format_task                              → 6_final_result.md
                        ↓
          inject_toc_task                          → 6_final_result_with_toc.md
                        ↓
          email_task                               → 7_gmail_sent.json
```

| Task | Agent | What it does |
|------|-------|--------------|
| `extract_rss_task_all_in_one` | `news_researcher_all_in_one` | Fetches RSS feeds, crawls article content via Chrome pool, summarizes via Ollama, caches by URL hash |
| `group_similar_content_task` | `group_similar_content_technician` | Computes HuggingFace embeddings, merges articles with cosine similarity > 0.91 |
| `select_articles_task` | `editor` | Selects the best N articles based on `persona_target` and `revelant_topics`, reformulates titles in French |
| `save_sent_hash_task` | `silent_agent` | Records MD5(url) hashes of sent articles to avoid duplicates across runs (30-day TTL) |
| `format_task` | `formatter` | Produces structured Markdown report: thematic sections, summaries, key points, LinkedIn posts, Accept/Reject links |
| `inject_toc_task` | `markdown_technician` | Injects a GitHub-flavored table of contents into the Markdown report |
| `email_task` | `silent_agent` | Converts Markdown to HTML and sends via Gmail API (OAuth2) |

### LLM Stack

The project uses **[LiteLLM](https://github.com/BerriAI/litellm)** as the LLM abstraction layer — any model supported by LiteLLM (OpenAI, Anthropic, Groq, Ollama, etc.) can be swapped without changing the pipeline code.

| Layer | Model | Role |
|-------|-------|------|
| **CrewAI planning** | `gpt-4o-mini` (OpenAI) | Generates the execution plan for the crew — configurable via `MODEL` env var |
| **Agents** | `gpt-4.1-mini` / `gpt-4.1` (OpenAI) | Task execution — configured per agent in `crew.py` |
| **Article summarization** | `gemma3:1b-it-qat` (Ollama, local) | Summarizes raw article content during RSS extraction — configurable via `LOCAL_MODEL_NAME` |
| **Semantic embeddings** | `all-MiniLM-L6-v2` (HuggingFace) | Cosine similarity for duplicate detection — runs locally, no API call |

LiteLLM is used directly for embeddings and summarization calls, and internally by CrewAI for all agent LLM calls. A patch (`src/buzz_weekly_crew/tools/patch_litellm.py`) must be imported before any LiteLLM call — done automatically in `src/crew/router.py`.

**Why not `o4-mini`?**  
`o4-mini` is a reasoning model that consumes `max_completion_tokens` on internal reflection tokens. With a ~60k token prompt (DE site, 29 feeds), the model exhausted its 70k token budget reasoning without producing output → crash `Could not parse response content as the length limit was reached`. `gpt-4.1-mini` / `gpt-4.1` have no implicit reasoning, offer a 1M token context window (vs 200k for o4-mini), and cost ~85% less on this pipeline.

### Data Sources

| Source | Scraper | Mechanism |
|--------|---------|-----------|
| **RSS feeds** | `tools_feed_extractor.py` | Parses feed XML, crawls article URLs via Chrome pool, filters by `delta_days` |
| **Bing News** | `src/bing_extractor.py` | Scrapes Bing News search results directly (no API) using Chrome + BeautifulSoup |
| **Mastodon** | `src/mastodon_extractor.py` | Queries Mastodon public API on configured hashtags |

The Bing extractor scrapes Bing News search results using configured `revelant_news_topics` — no API key required. It uses a thread-safe Chrome browser pool (max 3 instances) and caches results to avoid re-fetching.

All scraped articles are preprocessed before LLM summarization:
- **Boilerplate filtering**: `filter_by_main_topic()` removes off-topic paragraphs using batch Ollama calls (~800 chars chunks, 1 batch call per group vs. 400–700 individual calls previously)
- **Context optimization**: `clean_article_data_for_llm()` strips `raw_content` from `ArticleFeed` objects before passing to agents — avoids context overflow on large article sets

### Feedback Links

Each formatted article includes Accept/Reject links that let editors vote on article relevance directly from the email. These votes serve a dual purpose: immediate editorial feedback **and** training data for a per-site article classifier. Each vote (accept/reject) is recorded in PostgreSQL with the article metadata and its site topic — the accumulated dataset is used to train a supervised classifier (`article_classifier.pkl` per site) that progressively improves the relevance filtering for future runs.

1. `tools_feedback.serialize_feedback()` generates a JWT payload with article metadata
2. `tools_shortener.shorten_url()` creates a short URL via the feedback API (port 8004) — the JWT payload produces long URLs (100+ chars each); shortening them prevents injecting hundreds of tokens of URL noise into the formatter's context for every article
3. The short URL is embedded in the Markdown report as `[✅ Accept](...)` / `[❌ Reject](...)`
4. On click: the feedback API validates the JWT, records the vote in PostgreSQL, and redirects

If `accept`/`reject` fields are missing after LLM processing (the LLM drops them), `_reinject_feedback_links()` reconstructs them from `cache/{site}/news/*.json` indexed by article hash.

**Critical `.env` config:**
```bash
URLSHORT_BASE_URL=http://localhost:8004/s       # must be externally accessible (not Docker hostname)
API_CLASSIFIER_FEEDBACK=http://localhost:8004/feedback/vote
```

### Deduplication

Each article is identified by `hash = MD5(url)`. Before editorial selection, articles whose hash is already in `sent_article_hashes.json` are excluded. This file is updated at each successful run and purged of entries older than 30 days.

### Logging

Three complementary levels:

| Destination | Content | Access |
|-------------|---------|--------|
| `job_logs` (PostgreSQL) | All logs per `job_id`, structured with level + timestamp | `GET /jobs/{job_id}/logs?since_id=N` |
| `logs/buzz_weekly_crew_unified.log` | Callbacks + tools (bind-mounted from host) | Local file, persists across restarts |
| `logs/crew_execution.log.txt` | CrewAI task status + truncated output | Local file |

The `PgJobLogHandler` (in `src/scrapers/pg_log_handler.py`) captures Python `logging` calls and writes them to the `job_logs` table with the associated `job_id`. Always use `log_emoji()` from `src/tools/unified_logging.py` in callbacks — never `print()`.

### Monitoring (Grafana)

Grafana (port 3001) queries PostgreSQL directly — no Prometheus or external exporter. All metrics are produced naturally by the pipeline: every job, scraper run, and article is recorded in the `buzzjobs` database.

Two dashboards are provisioned automatically at startup:

| Dashboard | Content |
|-----------|---------|
| **Jobs & Scrapers** | Job success rate, active runs, avg duration, errors, articles selected, recent job table, live application logs |
| **Volumétrie Scraping** | Article volumes by source (RSS / Bing / Mastodon), by site, top Bing queries |

Access: `http://localhost:3001` — login `admin` / password set via `GF_SECURITY_ADMIN_PASSWORD` in `.env`.

Dashboards are stored as JSON in `monitoring/grafana/dashboard/` and reloaded every 30 seconds — drop a new JSON file there to add a dashboard without restarting Grafana.

See [docs/monitoring.md](docs/monitoring.md) for the full panel reference and datasource configuration.

![BigPicture](doc/grafana-1.png)
![BigPicture](doc/grafana-2.png)


---

### Orchestration (Airflow)

The Airflow DAG factory (`dags/buzz_weekly_dag_factory.py`) auto-generates one DAG per active site from `config.json`. Each DAG:

1. Runs feed, Bing, and Mastodon scrapers **in parallel**
2. Waits for all scrapers to complete
3. Triggers `POST /crew/run` on `buzz-crew-main`
4. Polls `GET /jobs/{job_id}/logs?since_id=N` every 20s and streams logs into the Airflow UI

Scraper poll timeout: `SCRAPER_POLL_TIMEOUT=14400` (4 hours) — Bing with AI preprocessing can take up to 235 minutes on CPU-only.

![Airflow DAGs](doc/airflow_dag.png)



---

## Installation

### Prerequisites

- Python 3.10–3.13
- Docker + Docker Compose
- [Poetry](https://python-poetry.org/)
- An OpenAI API key
- A Gmail OAuth2 credentials file (for email delivery)

### Gmail OAuth2 Setup

Email delivery uses the Gmail API via OAuth2. Two files are required at the project root:

| File | Role | Tracked by git |
|------|------|----------------|
| `credentials-application.json` | OAuth2 client credentials (client_id + client_secret) downloaded from Google Cloud Console | ❌ `.gitignore` |
| `token.json` | OAuth2 access + refresh token generated after user authorization | ❌ `.gitignore` |

**Step 1 — Create an OAuth2 client in Google Cloud Console**
- Project → API & Services → Credentials → Create Credentials → OAuth 2.0 Client ID
- Application type: **Desktop app**
- Download the JSON and save as `credentials-application.json` at the project root

**Step 2 — Generate `token.json` (run once, on the host — not in Docker)**

The authorization flow requires a browser. Run this **locally** (not inside a container):

```bash
cd /path/to/buzz_crew
pip install google-auth-oauthlib google-auth-httplib2 google-api-python-client
python3 -c "
from google_auth_oauthlib.flow import InstalledAppFlow
SCOPES = ['https://www.googleapis.com/auth/gmail.modify']
flow = InstalledAppFlow.from_client_secrets_file('credentials-application.json', SCOPES)
creds = flow.run_local_server(port=51877)
open('token.json','w').write(creds.to_json())
print('token.json generated')
"
```

A browser opens on `localhost:51877` — select the sender Gmail account and accept the permissions. `token.json` is written automatically and picked up by the container via bind mount.

**Token renewal**

The refresh token is long-lived. Access tokens are renewed automatically by the container at each run. If the OAuth2 client is deleted or the refresh token is revoked, repeat Step 2.

**Test email delivery**

```bash
docker exec buzz-crew-main python3 -c "
import sys; sys.path.insert(0, 'src')
from buzz_weekly_crew.tools.gmail_tools import _send_markdown_email
result = _send_markdown_email(
    sender='your-sender@gmail.com',
    to='your-recipient@gmail.com',
    subject='[TEST] Gmail OAuth2',
    markdown_body='## Test\n\nEmail delivery working.'
)
print('Sent:', result['id'])
"
```

### Docker (Production)

```bash
# Clone and configure
cp .env.example .env
# Edit .env with your API keys and configuration

# Start all services
docker compose up -d

# Check status
docker compose ps

# View logs
docker compose logs -f buzz-crew-main
```

After first start, clean up any stale jobs:
```bash
docker exec buzz-crew-postgres psql -U buzz -d buzzjobs -c \
  "UPDATE jobs SET status='failed', error='Zombie job', finished_at=NOW() \
   WHERE status IN ('running','pending','cancelling');"
```

> **Note:** zombie job cleanup runs automatically on container startup via `cleanup_zombie_jobs()` — manual cleanup is only needed after unexpected crashes.

### Local (Development)

```bash
pip install poetry
poetry lock
poetry install

# Run a single site directly
PYTHONPATH=src poetry run buzz_weekly_crew
```

### Configuration

| File | Purpose |
|------|---------|
| `src/buzz_weekly_crew/config/agents.yaml` | Agent prompts (in French) |
| `src/buzz_weekly_crew/config/tasks.yaml` | Task descriptions (in French) |
| `src/buzz_weekly_crew/config/config.json` | Multi-site configuration |
| `src/buzz_weekly_crew/crew.py` | Pipeline logic, tools, callbacks |
| `.env` | All secrets and runtime configuration |

### Environment Variables

```bash
# LLM — Cloud
MODEL=gpt-4o-mini                        # CrewAI planning LLM (any LiteLLM-supported model)
OPENAI_API_KEY=                          # Required for gpt-4.1-mini / gpt-4.1 agents

# LLM — Local (Ollama)
LOCAL_MODEL_NAME=ollama/gemma3:1b-it-qat # Article summarization model
LOCAL_MODEL_BASE_URL=http://buzz-crew-ollama:11435
OLLAMA_TIMEOUT=180                       # Seconds before Ollama call times out

# Email
EMAIL_SENDER=
EMAIL_TO=
GMAIL_CREDENTIALS_FILE=credentials.json # OAuth2 credentials

# Content
DELTA_DAYS=7                             # Article freshness window (days)
NUMBER_OF_ARTICLES_TO_KEEP=30            # Articles selected per run
SIMILARITY_THRESHOLD=0.91                # Cosine similarity threshold for deduplication
CONFIG_PATH_FILE=src/buzz_weekly_crew/config/config.json

# Feedback links
URLSHORT_BASE_URL=http://localhost:8004/s
API_CLASSIFIER_FEEDBACK=http://localhost:8004/feedback/vote

# Paths (Docker)
CACHE_DIR=cache
GENERATED_DIR=generated

# Logging
SCRAPERS_DB_LOG_ENABLED=true
SCRAPERS_DB_LOG_HANDLER_LEVEL=INFO
CREW_LOG=logs/crew_execution.log.txt

# Airflow
AIRFLOW_ADMIN_USER=
AIRFLOW_ADMIN_PASSWORD=
AIRFLOW_FERNET_KEY=
AIRFLOW_SECRET_KEY=
SCRAPER_POLL_TIMEOUT=14400               # Max scraper wait time in seconds (4h)

# Preprocessing
FILTER_MIN_PARA_CHARS=100
FILTER_CHUNK_SIZE=800
FILTER_BATCH_CHARS=3200
```

---

## Usage

```bash
# Trigger a run for a specific site (async)
curl -X POST http://localhost:8006/crew/run \
  -H "Content-Type: application/json" \
  -d '{"site_id": "DE", "mode": "async"}'

# Quick test with reduced article count
curl -X POST http://localhost:8006/crew/run \
  -H "Content-Type: application/json" \
  -d '{"site_id": "SEO", "mode": "async", "config_overrides": {"delta_days": 1, "number_of_articles_extract_from_each_feed": 2}}'

# Trigger all active sites in parallel
curl -X POST http://localhost:8006/crew/run-all

# Follow job logs
curl "http://localhost:8005/jobs/{job_id}/logs"

# Cancel a running job
curl -X POST "http://localhost:8005/jobs/{job_id}/cancel"
```

Job lifecycle:
```
pending → running → success
pending → cancelling → cancelled
running → cancelling → cancelled
```

---

## Multi-Site Configuration

Each site in `config.json` defines a fully independent editorial profile:

```json
{
  "blog_code": "DE",
  "blog_name": "Data Engineer",
  "status": true,
  "persona_target": "Lead Data Engineer, Data Platform Engineer...",
  "revelant_topics": "data pipelines, ETL, lakehouse, dbt, Spark...",
  "revelant_news_topics": "lakehouse architecture, streaming pipelines...",
  "rss_feeds": "https://netflixtechblog.com/feed,...",
  "mastodon_urls": "https://mastodon.social/api/v1/timelines/tag/dataengineer,...",
  "number_of_articles_from_each_feed": 5,
  "number_of_articles_to_keep": 30,
  "number_of_articles_extract_from_each_feed": 10,
  "number_of_articles_from_news_feed": 30,
  "delta_days": 7,
  "local_model_name": "ollama/gemma3:1b-it-qat",
  "email_sender": "...",
  "email_to": "...",
  "email_cc": "...",
  "cache_dir": "cache/DE",
  "cache_generated_dir": "generated/DE"
}
```

The `editor` agent receives `persona_target` and `revelant_topics` as context — it selects and ranks articles based on relevance to this profile. The same pipeline, same agents, different digest.

Currently active sites: **DE** (Data Engineer), **IA** (AI/LLM), **SEO** (Search/SEO).

---

## LLM Models per Agent

Each agent uses a model matched to its actual task. `max_completion_tokens=32000` for all.

| Agent | Model | Justification |
|-------|-------|---------------|
| `news_researcher_all_in_one` | `gpt-4.1-mini` | Pure tool call — LLM orchestrates tool use, generates nothing itself |
| `group_similar_content_technician` | `gpt-4.1-mini` | Pure tool call — prompt explicitly forbids LLM generation |
| `editor` | `gpt-4.1-mini` | Editorial selection + title reformulation in French — light judgment, no reasoning needed |
| `formatter` | `gpt-4.1` | Generates long structured Markdown output (10k+ tokens) with precise formatting rules |
| `markdown_technician` | `gpt-4.1-mini` | Pure tool call — TOC injection, no LLM generation |
| `silent_agent` | crew default (ignored) | Bridge for Python callbacks — the LLM output is never used |

At 30 articles, the formatter produces ~24k output tokens — safely within the 32k ceiling.

---

## Output

Each pipeline run produces a structured email digest delivered directly to the configured recipients. The report is organized into thematic sections matching the site's `revelant_topics`, with for each article: a summary, key takeaways, a ready-to-use LinkedIn post, and Accept/Reject feedback links.

![Email output](doc/mail.png)

The same Markdown source (`6_final_result_with_toc.md`) is also available locally in `generated/{site}/` for archival or further processing.

---

## Technical Choices

### API-First & Hexagonal Architecture

All pipeline operations are controllable via REST API — triggering a run, cancelling a job, streaming logs, casting a feedback vote — without any direct access to the container or file system. The Airflow DAGs, the CLI (`poetry run buzz_weekly_crew`), and the API (`POST /crew/run`) all invoke the **same underlying pipeline code**.

This is inspired by hexagonal architecture (ports & adapters): the core pipeline logic (`BuzzWeeklyCrew`, agents, callbacks, tools) is completely isolated from its entry point. Adding a new trigger (a webhook, a Slack command, a cron) requires no change to the pipeline itself — only a new adapter that calls `crew().kickoff()`.

Practical benefits:
- **Reduced maintenance**: a bug fixed in the core is fixed for all entry points simultaneously
- **Simplified debugging**: the CLI reproduces exactly what Airflow triggers — no environment-specific behaviour
- **Testability**: the pipeline can be invoked and mocked independently of HTTP or DAG context

### Browser Pool
Max 3 Chrome instances run concurrently (`src/buzz_weekly_crew/tools/browser_pool.py`). Cleanup only expires orphaned instances (dead thread). Prevents resource exhaustion when multiple scrapers run in parallel.

### Pydantic + OpenAI Structured Output
All Pydantic models used with `output_pydantic` must set `ConfigDict(extra="forbid")` — OpenAI's structured output validation requires `additionalProperties: false` on every nested object. Using bare `Dict` or `Optional[Dict]` will cause a `ValidationError`. See `src/buzz_weekly_crew/models.py`.

### Callback Pattern
CrewAI only writes `output_file` automatically for `@task`-decorated tasks. Tasks passed explicitly in `tasks=[...]` (like `format_task`) require a Python callback to persist their output. All critical file writes happen in callbacks, not via CrewAI's internal mechanism.

### Job Cancellation
Cancellation is cooperative: the flag is set in the DB (`cancel_requested` column) and workers check it at each iteration (per URL, per article). A `pending` job cancels immediately; a `running` job transitions through `cancelling` before reaching `cancelled`.

### JobLock (DB-backed)
`src/scrapers/job_lock.py` has no in-memory state — `is_running()` queries the `jobs` table directly for `running`/`cancelling` statuses. Survives container restarts without desync.

### Dependency Pinning
All packages in `requirements.txt` and `requirements-api.txt` use exact versions (`==`) for supply chain safety and reproducible builds. Update via:
```bash
pip install --upgrade <package> && pip freeze | grep <package> >> requirements.txt
```

---

## Ollama Local Model

Used for article summarization (`LOCAL_MODEL_NAME`, default `gemma3:1b-it-qat`). Runs on the `buzz-crew-ollama` container.

| Model | Instruction following | Format compliance | Best for |
|-------|-----------------------|-------------------|----------|
| **Qwen 3.1.7** | Medium–good | ❌ May output `<think>` tags | General tasks |
| **Mistral-Instruct** | Very good | ✅ Reliable | Structured prompts |
| **Mixtral 8x7b-Instruct** | Excellent | ✅ Very good | Complex summaries |
| **LLaMA 3 Instruct** | Excellent | ✅ Very reliable | Best overall tradeoff |

On CPU-only (no GPU), inference speed is 2–8 tokens/sec. For short summaries (gemma3:1b) this is acceptable. Larger models (13b+) are not practical for production on CPU.

---

## Support

For this implementation:
- [LinkedIn](https://www.linkedin.com/in/william-ramarques-1a017525/)

For CrewAI:
- [Documentation](https://docs.crewai.com)
