# Schola AI

A hallucination-resistant, personalized education platform. A teacher uploads a
corpus; students learn it through a **grounded chat** and an **adaptive lesson
pipeline** (text, games, and diagnostics) that tests them, grades them, and
adapts to their profile. Every answer is grounded in the corpus — the system
declines rather than invents when a question falls outside the material.

> **New to this repo (e.g. a fresh Claude Code session on another machine)?**
> Read this file, then **[`BUILD_NOTES.md`](BUILD_NOTES.md)** (the running log of
> every phase, decision, and exit-criteria evidence) and
> **[`SCHOLA_AI_SPEC.md`](SCHOLA_AI_SPEC.md)** (the architecture spec). ADRs live
> in [`docs/adr/`](docs/adr/). Those three are the source of truth for continuing
> the build.

---

## What it does (the learning loop)

1. **Teacher** uploads a corpus (PDF, DOCX, PPTX, HTML, CSV, TXT, MD). It's
   chunked, embedded (bge-m3), and indexed into a grounded RAG store.
2. On indexing, a **lesson structure** (topic tree) is generated and shown to
   students as an interactive **Poincaré ball** (Three.js) on *Lessons & Games*.
3. **Students** learn via:
   - **Grounded chat** — strict, corpus-only answers with conversation memory.
   - **Adaptive learning sessions** — a research-backed interleave (short
     reading beats → practice after each) of text lessons, bubble shooter,
     match-the-word, fill-in-the-blanks, put-in-order, talk-to-history
     (converse with a figure named in the corpus — grounded, probed, graded),
     and teach-the-AI. Reading-beat size and game cadence are **measured and
     personalized per student**; missed items feed spaced (Leitner) review.
   - **General-overview diagnostic** — a placement test across topics that fills
     per-topic **mastery** (Not learnt → Beginner → Intermediate → Master →
     Scholar) into the student profile and colours the ball.
4. **Assessment** — teachers author tests; the system also auto-generates
   personalized tests. Grades flow back to the teacher and into the profile,
   which drives difficulty/adaptation. Every graded activity also lands in an
   append-only **learning-evidence** log, so mastery is auditable and can be
   recomputed if the mastery rules ever change.

Everything is modular via **plugin surfaces** (registry + factory + conformance
tests): RAG strategies, delivery modes/games, pedagogy strategies, and graders
are each swappable from `config.yaml` or per-request without touching the core.

---

## Prerequisites

| Tool | Why | Notes |
|---|---|---|
| **Python 3.12+** | the app | macOS: `brew install python@3.12` (needs [Homebrew](https://brew.sh)) |
| **Docker Desktop** | Postgres + pgvector | Apple-Silicon build on Mac; Windows build on Windows |
| **Xcode Command Line Tools** (macOS) | `git` + a C compiler for the odd source-built wheel | `xcode-select --install` |
| **Git** | clone | comes with Xcode CLT on macOS |
| **Internet (first run only)** | downloads the **bge-m3** embedding model (~2.2 GB) from HuggingFace on the first index/query | cached afterward in `~/.cache/huggingface` |
| **An LLM API key** | chat, lessons, tests, structure, diagnostics | one of `DEEPSEEK_API_KEY`, `ZHIPU_API_KEY`, `SILICONFLOW_API_KEY` (DeepSeek recommended — no content-filter surprises) |

Everything else installs via **`pip install -e ".[dev]"`** — `pyproject.toml` is
the authoritative library list (no system packages needed beyond the above; all
deps ship arm64/x86 wheels). Postgres is **not** installed natively — Docker
provides it. The embedding-model weights and the built RAG indexes are **not** in
the repo (regenerable). See *The RAG pipeline* below.

---

## Quick start

```bash
git clone https://github.com/TalosMann/aischola.git
cd aischola

# 1. Secrets — restore .env (from your Drive backup) or create from the template
cp .env.example .env          # then fill in JWT_SECRET and an LLM key
#   Generate a JWT secret:  python -c "import secrets; print(secrets.token_urlsafe(48))"

# 2. Python env + dependencies
python3.12 -m venv venv
source venv/bin/activate       # macOS/Linux  (Windows: venv\Scripts\Activate.ps1)
pip install -e ".[dev]"

# 3. Postgres + pgvector (published on host port 5433)
docker compose up -d db

# 4. Create the schema
alembic upgrade head

# 5. Run the app
uvicorn api.app:app --reload --port 8000
```

Open **http://localhost:8000/web** (the root `/` redirects there).

### First-time setup in the app

```bash
# Bootstrap the institution + first admin (one time)
curl -X POST http://localhost:8000/admin/bootstrap \
  -H "Content-Type: application/json" \
  -d '{"institution_name":"My School","email":"admin@school.edu","password":"change-me-1"}'
```

Then in the browser:
1. Log in at **/web/login** as the admin (admins have teacher powers).
2. **Teacher dashboard** → create a corpus → **Upload** a document → wait for
   `ready` → **Build topic map**.
3. **Mint an access code** (student) → share it.
4. Student joins at **/web/login** (there's a join flow), then explores
   **Lessons & games**: the Poincaré ball, the **General overview test**, chat,
   and lessons.

---

## Configuration

- **`.env`** (gitignored) — secrets and machine-specific values. See
  `.env.example`. Interpolated into `config.yaml` as `${VAR:default}`.
  - `DATABASE_URL` — defaults to the compose DB on `localhost:5433`.
  - `JWT_SECRET` — **required**, ≥32 bytes (validated at startup).
  - `ZHIPU_API_KEY` / `DEEPSEEK_API_KEY` / `SILICONFLOW_API_KEY` — LLM providers,
    tried in the order listed in `config.yaml`. Without one, indexing/chat/etc.
    surface a clear "no LLM configured" message instead of failing silently.
- **`config.yaml`** (committed, no secrets) — selects the plugin surfaces:
  `rag.strategy` (`cograg_safe` default), `delivery.default_mode`,
  `pedagogy.strategy`, `embedding.*`, and the LLM provider chain.
  - `limits.*` — abuse/cost guardrails (rate limiting, upload size cap, LLM
    spend cap). Every field is 0 = disabled; set real values before a real
    pilot, especially `budget_usd`. See BUILD_NOTES Phase I.

---

## Testing

Tests run against a **real Postgres** (a dedicated `schola_test` DB created in
the compose container — never an in-memory fake), migrated with the real Alembic
migrations.

```bash
docker compose up -d db      # must be running
pytest -q                    # ~320 fast tests
```

Live end-to-end tests that hit a real LLM are **skipped by default**; enable with
`SCHOLA_LIVE_LLM=1` and a configured key.

---

## The RAG pipeline

The RAG **code** is fully portable (pure Python; the upstream Cog-RAG package is
vendored in [`cograg/`](cograg/)). Three things are intentionally **not** in git
and are recreated on each machine:

| Not committed | What it is | Restored by |
|---|---|---|
| `venv/` | platform-specific virtualenv | `pip install -e ".[dev]"` |
| **bge-m3 weights (~2.2 GB)** | the embedding model | auto-downloaded from HuggingFace on first index/query |
| `schola_runtime/` (files) | the RAG index each strategy builds + uploads + logs + LLM cache | **re-index**, or transfer (below) |
| Postgres volume | ALL relational data: users, corpuses, the **topic map** (`corpus_topics`), the precomputed **warm cache** (`topic_content`), sessions, mastery | **re-index**, or transfer (below) |

**Two local stores, neither in git.** The **topic map** (the Poincaré tree) and
the warm cache live in **Postgres** (the Docker volume); the **RAG index** that
chat/sessions retrieve from lives in **`schola_runtime/<strategy>/<namespace>/`**
files. They reference each other (corpus ids / namespaces), so they must stay in
sync.

**Clean move = re-index.** Fresh DB (`alembic upgrade head`) → upload the corpus →
it re-indexes. bge-m3 re-downloads automatically.

**Skip re-indexing** (worth it once a corpus is *fully* indexed — indexing is
slow). Move BOTH stores together, from the same moment. These are **data, not
secrets** — don't put them in the secrets zip; they can be large. On the source
machine (DB container up):
```bash
docker compose exec -T db pg_dump -U schola schola > schola.sql
tar czf schola_runtime.tgz schola_runtime
# move schola.sql + schola_runtime.tgz to the Mac (Google Drive, etc.)
```
On the Mac, after `git clone` + restoring `.env` + `docker compose up -d db`
(do **not** run `alembic upgrade head` — the dump already carries the schema):
```bash
docker compose exec -T db psql -U schola -d schola < schola.sql
tar xzf schola_runtime.tgz          # into the repo root
```
Then run uvicorn — topic map, warm cache, and indexed corpus all intact, no
re-index. (bge-m3 still downloads on first query; that's separate.)

**Strategies** (`GET /rag/strategies`): `no_rag` (base LLM, the out-of-scope
fallback), `cograg_safe` (default — grounded, verify-then-compose gate),
`cograg_official` and `hyperrag` (hypergraph RAG; comparison). Chosen **per corpus
at creation** (teacher dashboard dropdown) — all of that corpus's uploads and
sessions use it. Indexing is crash-durable and **resumable** (a persistent LLM
cache); use the **Re-index** button to continue a run that stopped.

---

## Platform notes (Windows ↔ macOS)

This was built on **Windows**; here's what differs on **macOS**:

| Concern | Windows | macOS |
|---|---|---|
| **venv activation** | `venv\Scripts\Activate.ps1` | `source venv/bin/activate` |
| **Python launcher** | `python` / `py -3.12` | `python3.12` |
| **Embedding device** | `auto` → CUDA (if GPU) or CPU | `auto` → **MPS (Metal)** automatically — no change needed. Fall back to `embedding.device: cpu` in `config.yaml` only if an MPS op misbehaves. |
| **Postgres port** | `5433` (avoids a native 5432) | `5433` works identically via Docker |
| **Shell** | PowerShell | zsh/bash — same commands otherwise |
| **`.DS_Store`** | n/a | ignored in `.gitignore` (Finder generates them) |
| **Docker image** | ~8.8 GB (torch); don't transfer it | rebuild from the `Dockerfile` if you want a container; for dev, host-uvicorn + `docker compose up -d db` is lighter |

**Nothing in `config.yaml` needs editing for the Mac** — `embedding.device: auto`
resolves to MPS on Apple Silicon on its own (`core/embedder.py` does
cuda → mps → cpu).

**One frontend external dependency:** the Poincaré ball loads Three.js from a CDN
(`cdn.jsdelivr.net`) in `frontend/static/js/poincare.js`, so that page needs
network at load. For an offline deploy, vendor `three.module.js` locally and
change the import URL.

---

## Project layout

```
core/         config, types, embedder (bge-m3), LLM chain, security (JWT/argon2)
rag/          strategy ABC, two-tier router, factory/registry, strategies/
cograg/       vendored Cog-RAG package (see cograg/VENDORED.md)
ingestion/    file loaders (pdf/docx/pptx/html/csv/…) + background ingest service
lessons/      topic-structure generation + on-demand content synthesis
delivery/     delivery modes / games (text, bubble_shooter, history_chat, …)
pedagogy/     Kolb + disability-accommodation adaptation
assessment/   test generation, grading, diagnostic, mastery + learning evidence
sessions/     adaptive session planner, per-student pacing, personalization,
              spaced review, historical-figure conversations
chat/         grounded multi-turn chat (condense + naturalize)
db/           SQLAlchemy models + content store
api/          FastAPI routers (auth, admin, teacher, student, chat, assessment, web)
frontend/     Jinja templates + static JS/CSS (Poincaré ball, games)
alembic/      migrations
tests/        pytest suites (+ tests/live gated by SCHOLA_LIVE_LLM=1)
docs/adr/     architecture decision records
```

## Status

Backend learning loop is complete and tested (320 fast tests, live E2E verified
with glm-4-flash): corpus → grounded chat/lessons → adaptive sessions (paced,
personalized, evidence-logged) → diagnostic → mastery → personalized tests →
grades → profile → adaptation. Rate limiting, upload caps, and an LLM spend
cap are in (Phase I). Randomized RAG-strategy learning-outcomes experiments
(compare vector/cograg_safe/hyperrag/no_rag on identical content, measure real
student gain — Phase J) are in. A structured feedback widget + an
`/admin/impact` funding-pitch snapshot, plus a `DEPLOY.md` runbook for a
VPS + Caddy (auto-HTTPS) small-cohort launch, are in (Phase K). Still needed
before a real pilot: content-safety moderation on the chat surfaces,
backup/restore, accessibility/PIPL compliance work (China data-residency —
XJTLU's actual framework, not FERPA/COPPA), and IRB/ethics review before any
randomized-experiment data feeds an institutional or published claim. See
`BUILD_NOTES.md` for the phase-by-phase detail and what's next.
