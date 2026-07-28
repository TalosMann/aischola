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
   - **Lessons & games** — text lessons, bubble shooter, match-the-word,
     fill-in-the-blanks, synthesized on demand from the grounded answer.
   - **General-overview diagnostic** — a placement test across topics that fills
     per-topic **mastery** (Not learnt → Beginner → Intermediate → Master →
     Scholar) into the student profile and colours the ball.
4. **Assessment** — teachers author tests; the system also auto-generates
   personalized tests. Grades flow back to the teacher and into the profile,
   which drives difficulty/adaptation.

Everything is modular via **plugin surfaces** (registry + factory + conformance
tests): RAG strategies, delivery modes/games, pedagogy strategies, and graders
are each swappable from `config.yaml` or per-request without touching the core.

---

## Prerequisites

| Tool | Why | Notes |
|---|---|---|
| **Python 3.12+** | the app | `python3.12` on macOS (Homebrew: `brew install python@3.12`) |
| **Docker Desktop** | Postgres + pgvector | Apple-Silicon build on Mac; Windows build on Windows |
| **Git** | clone | — |
| **Internet (first run only)** | downloads the **bge-m3** embedding model (~2.2 GB) from HuggingFace on the first index/query | cached afterward in `~/.cache/huggingface` |
| **An LLM API key** | chat, lessons, tests, structure, diagnostics | one of `ZHIPU_API_KEY`, `DEEPSEEK_API_KEY`, `SILICONFLOW_API_KEY` |

The embedding-model weights and the built RAG indexes are **not** in the repo
(they're regenerable). See *The RAG pipeline* below.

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

---

## Testing

Tests run against a **real Postgres** (a dedicated `schola_test` DB created in
the compose container — never an in-memory fake), migrated with the real Alembic
migrations.

```bash
docker compose up -d db      # must be running
pytest -q                    # ~166 fast tests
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
| `schola_runtime/` + Postgres volume | built cograg indexes, uploads, logs, DB rows | **re-index** by re-uploading the corpus |

**Moving machines = re-index.** The build indexes and the DB rows are
instance-specific and must stay in sync, so the clean path after cloning is:
fresh DB (`alembic upgrade head`) → re-upload the corpus → it re-indexes. (You
*can* migrate instead by `pg_dump`-ing the DB **and** copying `schola_runtime/`
together, but re-indexing is simpler for a dev move.)

**Runtime-selectable strategies** (`GET /rag/strategies`): `no_rag` (base LLM,
used as the out-of-scope fallback), `cograg_safe` (default — grounded,
zero-hallucination gate), `cograg_official` (comparison). Selectable per request
or via `config.yaml`.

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
delivery/     delivery modes / games (text, bubble_shooter, match_word, …)
pedagogy/     Kolb + disability-accommodation adaptation
assessment/   test generation, grading, and the general-overview diagnostic
chat/         grounded multi-turn chat (condense + naturalize)
db/           SQLAlchemy models + content store
api/          FastAPI routers (auth, admin, teacher, student, chat, assessment, web)
frontend/     Jinja templates + static JS/CSS (Poincaré ball, games)
alembic/      migrations
tests/        pytest suites (+ tests/live gated by SCHOLA_LIVE_LLM=1)
docs/adr/     architecture decision records
```

## Status

Backend learning loop is complete and tested (~166 fast tests, live E2E verified
with glm-4-flash): corpus → grounded chat/lessons → games → diagnostic → mastery
→ personalized tests → grades → profile → adaptation. Next up is **Phase 9**
(production hardening: rate limiting, backup/restore, deployment runbook). See
`BUILD_NOTES.md` for the phase-by-phase detail and what's next.
