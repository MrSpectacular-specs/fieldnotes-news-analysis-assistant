# Fieldnotes — News Analysis Assistant

Fieldnotes is a research workspace for collecting article coverage, reviewing paragraph-grounded claims, and tracking source overlap. The Python service stores and processes articles; the React interface presents ingestion, article review, deduplication, and grounding-gate status.

## Local development

Requirements: Python 3.11 or newer, Node.js 20.19 or newer, and npm.

Start the API in one terminal:

```sh
cd news-analysis-assistant
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
uvicorn news_analysis.api.app:app --host 127.0.0.1 --port 8000
```

Start the UI in a second terminal from the repository root:

```sh
npm install
npm run dev
```

Open [http://localhost:3000](http://localhost:3000). Vite proxies `/api` and `/health` to `http://127.0.0.1:8000`; set `NEWS_API_TARGET` in `.env.local` to use a different API host.

## Production deployment

The repository includes a multi-stage `Dockerfile` that builds the React interface and serves it from the FastAPI process. This keeps the frontend and API on one origin, so browser API requests need no separate CORS configuration. The production container listens on the hosting platform's `PORT` (default `8000`) and exposes `/health` for health checks.

### Run the production container locally

Set provider keys in your shell or in a root-level, untracked `.env` file, then build and start the container:

```sh
export GROQ_API_KEY="your-primary-groq-key"
export GROQ_FALLBACK_API_KEY="your-fallback-groq-key"
docker compose up --build -d
```

Open [http://localhost:8000](http://localhost:8000). Check [http://localhost:8000/health](http://localhost:8000/health). SQLite data is stored in the named `fieldnotes-data` volume mounted at `/data` and survives container replacement. Back up that volume before deleting it or moving hosts. To stop the app while keeping data, run `docker compose down` (do not add `-v`).

### Deploy on a Docker-capable host

Build and deploy the repository's Docker image. Configure these environment variables in the host dashboard:

| Variable | Required | Purpose |
| --- | --- | --- |
| `GROQ_API_KEY` | For live model calls | Primary Groq key |
| `GROQ_FALLBACK_API_KEY` | Optional | Fallback Groq key; blank uses the primary key |
| `GOOGLE_FACTCHECK_API_KEY` | Optional | Enables on-demand fact-check lookups |
| `REPORT_COST_CAP_USD` | Optional | Per-report cost cap; defaults to `0.15` |
| `NEWS_ANALYSIS_DATABASE_URL` | For durable storage | Point SQLite to a persistent mounted volume, e.g. `sqlite:////data/news_analysis.db` |
| `FRONTEND_DIST_DIR` | Set by the image | Built frontend path; do not override unless relocating the build output |

Mount a persistent volume at `/data` and retain it across deploys. The application applies Alembic migrations during startup; take a database backup before deploying schema-changing releases. Do not put provider keys in the image, source files, or `VITE_*` frontend variables. The image listens on `PORT` and serves the UI, API, and health route from the same origin.

After deploy, verify `/health`, then open the site and confirm the workspace reports the API as connected. The deployment image does not include local `.env` files or the development SQLite database.

### Deploy on Render

The root `render.yaml` defines one Docker web service that serves both the React frontend and FastAPI backend, plus a 1 GB persistent disk for SQLite. In Render, create a Blueprint from this repository and review the paid service and disk charges before confirming. Connect only this repository if Render asks for GitHub access. After creation, set `GROQ_API_KEY` in the Render service environment; `GROQ_FALLBACK_API_KEY` and `GOOGLE_FACTCHECK_API_KEY` are optional. Enter keys in Render's dashboard only, never in this file or GitHub. Check the deployment at `/health` and then open the service URL.

## Current workflow

- Ingest articles by URL, pasted text, PDF, or RSS.
- Review summaries, exact paragraph text, extracted claims, sourcing labels, and model-run metadata.
- Add human-authored claims with an explicit sourcing label; the API saves only claims whose quotes exactly match the selected stored paragraph.
- Remove claims from the review ledger and inspect exact or near-duplicate coverage status.
- Every saved claim is checked in code against its exact stored paragraph. The offline golden-set evaluator is optional and does not block normal product use.
- Group related coverage from the **Events** workspace. Local text-similarity suggestions require human acceptance; event labels and article membership can be edited later.
- Generate an event comparison showing agreements, differences, and tentative gaps in the extracted claim ledger. Each comparison citation links to a saved claim and exact source paragraph.
- Assemble a fixed-template report from reviewed grounded claims; the report includes cited situation and developments, claim ledger, outlet comparison, open questions, and dated sources when those sections can be safely priced.
- Reports default to a `$0.15` per-report cap (`REPORT_COST_CAP_USD` in `news-analysis-assistant/.env`). Because the active model adapter does not supply a verified price schedule, report generation skips model-backed comparison/open-question/gap synthesis and visibly labels those sections as omitted instead of making an unbounded call.
- The report snapshot records known spend, whether that value is complete, the article count, and elapsed time against the PRD's 90-second target. Model-run rows store provider-returned cost when available; otherwise the UI says `Unknown` and does not estimate it.
- Download reports as PDF or DOCX. Export verifies every article/paragraph quote against stored text, includes Article ID and paragraph citations, and does not reproduce source quotes or article bodies.

The offline 10-article benchmark runs as part of the test suite and measures report API assembly with synthetic fixture data. It does not measure live-provider latency because the report path avoids making an unpriced model request.

All quote verification is performed by code against stored paragraph text. The interface does not call an LLM to validate quotes or invent evaluation labels.

## Model configuration

The Python service reads routing from `news-analysis-assistant/config/models.yaml`. Both models use Groq: Qwen3.8-27B (`qwen/qwen3.8-27b`) is primary, with GPT-OSS-120B (`openai/gpt-oss-120b`) as fallback for model-specific rate limits or transient failures. Set `GROQ_API_KEY` for Qwen and optionally `GROQ_FALLBACK_API_KEY` for GPT-OSS in `news-analysis-assistant/.env`; if the fallback key is blank, it reuses the primary key. Then restart the API. Both models use Groq, so fallback cannot bypass an account-wide quota exhaustion or Groq outage; separate keys may still share account-level limits. Groq currently lists Qwen3.8-27B as a preview model and publishes per-token pricing and rate limits; use is not unlimited or necessarily free. The `.env` file is ignored by git. No article text is sent until you run a model action.

## Verification

Backend unit tests (from the repository root):

```sh
cd news-analysis-assistant
python3 -m unittest discover -s tests -v
```

Frontend checks (from the repository root):

```sh
npm run typecheck
npm run build
```

## Fact-check alerts

The **Fact-check alerts** workspace searches Google's Fact Check Claim Search API for each saved grounded claim after you choose **Check claims**. This is an on-demand lookup, not a background news monitor. Configure `GOOGLE_FACTCHECK_API_KEY` in `news-analysis-assistant/.env` and restart the backend. API lookup results remain pending until a human confirms that the published fact check covers the same claim. The displayed false-rated percentage is the confirmed false-rated claim count divided by confirmed claims with clear true/false ratings; mixed, conflicting, unknown, and unmatched claims do not enter that denominator. It is not an estimate that the article itself is fake.
