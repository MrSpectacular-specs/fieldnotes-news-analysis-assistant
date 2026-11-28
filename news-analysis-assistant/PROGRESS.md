# Progress

## DONE

- [x] Step 0: Create repository skeleton (`config/`, `src/news_analysis/{api,core,db,ingest,pipeline,reports}`, `tests/`, `fixtures/`).
- [x] Step 0: Configure `pyproject.toml` with Python 3.12 target (`requires-python = ">=3.12"`), setuptools package discovery (`where = ["src"]`), and the declared 13-package dependency list.
- [x] Step 0: Create model-routing configuration in `config/models.yaml`.
- [x] Step 0: Verify `pyproject.toml` parses cleanly and all requested files and directories exist.
- [x] Step 1: Update `requires-python = ">=3.11"` for available Python 3.11.2, create isolated project `.venv`, and install declared dependencies in editable mode without altering system Python.
- [x] Step 1: Implement core config, `config/models.yaml` loader, and `ModelClient` interface with fail-explicit `ModelUnavailableError`.
- [x] Step 1: Implement SQLite/SQLAlchemy schema (`sources`, `articles`, `paragraphs`, `runs`) and Alembic migration `0001_step1_initial_schema` preserving existing data.
- [x] Step 1: Implement manual text paste and URL article ingestion (HTTP fetch, trafilatura readable body extraction, raw HTML SHA-256 hash, content SHA-256 hash, stable 0-based paragraph indexing).
- [x] Step 1: Implement three-bullet summary generation (<= 25 words per bullet, strict code-based validation, run logging, partial-article preservation and visible error handling).
- [x] Step 1: Implement FastAPI JSON and server-rendered HTML routes for article ingestion, inspection, summary display, and failure visibility.
- [x] Step 1: Add fixture articles (`fixtures/sample_article.txt`, `fixtures/sample_article.html`, `fixtures/empty_page.html`) and 22 offline `unittest` tests using `FakeModelClient` and `httpx.MockTransport`.
- [x] Step 1: Verify `unittest` suite passes, Alembic migration reaches head, and FastAPI app starts cleanly under Uvicorn.
- [x] Step 2: Add `claims` ORM model (`article_id`, `paragraph_index`, `quote`, `claim_text`, nullable `claim_type` and `source_flag`) and Alembic migration `0002_step2_claims` preserving all existing Step 1 tables and data.
- [x] Step 2: Implement config-driven claim extraction prompt (`claims-v1`), JSON list parser, and code-only exact-substring grounding gate (no LLM, fuzzy matching, normalization, or quote repair).
- [x] Step 2: Implement claim extraction service persisting only accepted claims, surfacing rejected claims with explicit reasons, recording run metadata in `runs`, and surfacing `ModelUnavailableError` without discarding stored articles or paragraphs.
- [x] Step 2: Add claim extraction and review actions to the FastAPI JSON API and server-rendered HTML UI.
- [x] Step 2: Add Step 2 fixture article (`fixtures/energy_grid_article.txt`) and offline `unittest` tests (`tests/test_claims_and_grounding.py`) using a fake extractor covering exact grounding acceptance, all rejection cases, non-persistence of rejected claims, migration data preservation, and `ModelUnavailableError` handling.
- [x] Step 2: Run full `unittest` suite, Alembic migration upgrade, and Uvicorn startup verification.
- [x] Step 3: Verified existing `claims.source_flag` schema (`VARCHAR(32)`, nullable) already stores `"sourced"`, `"partially sourced"`, `"unsourced"`, and nullable unclassified claims without requiring a new migration.
- [x] Step 3: Implemented config-driven claim classification prompt (`claim-classification-v1`), pre-classification grounding re-verification, strict PRD label validation, atomic batch updates, and run logging (`src/news_analysis/pipeline/classification.py`).
- [x] Step 3: Updated FastAPI JSON API (`/api/articles/{id}/claims/classify`) and server-rendered claim review HTML UI (`/articles/{id}/claims/classify`) to display sourcing badges and expose classification while preserving manual claim removal.
- [x] Step 3: Added Step 3 fixture (`fixtures/port_expansion_article.txt`) and 8 offline `unittest` tests (`tests/test_claim_classification.py`) using a fake classifier covering all three labels, invalid labels, atomic batch non-update on invalid output, classifier failure, ungrounded claim rejection, field preservation, and `ModelUnavailableError`.
- [x] Step 3: Verified full 42-test `unittest` suite passes and FastAPI app starts cleanly under Uvicorn.
- [x] Step 4: Added `model_cache` and `removed_claims` ORM models, made `runs.tokens` and `runs.cost` nullable (never estimated), and created Alembic migration `0003_step4_cache_and_runs_nullable` preserving all Steps 1–3 tables and data.
- [x] Step 4: Implemented persistent cache module (`src/news_analysis/pipeline/cache.py`) keyed by `(operation, content_hash, provider, model, prompt_version)` for summary and claim extraction only.
- [x] Step 4: Wired caching into `summarize_article` and `extract_claims_for_article` so only successful validated outputs are cached, cache hits avoid model calls and `runs` records, claim cache hits always run the exact-substring grounding gate, and repeated extraction never duplicates claims or restores user-removed claims.
- [x] Step 4: Updated `ModelResponse`, `RunOut`, and `ClaimExtractionResponse` for nullable usage metadata and cache-hit reporting while preserving Steps 1–3 UI and API behavior.
- [x] Step 4: Added offline `unittest` suite (`tests/test_caching.py`) covering cache hits/misses across all key dimensions, non-caching of failed/invalid outputs, grounding re-execution on claim cache hits, non-duplication and persistence of user-removed claims, persistence across app reinitialization, run telemetry with nullable tokens/cost, and migration data preservation.
- [x] Step 4: Verified full 50-test `unittest` suite passes, Alembic migration upgrades cleanly to `0003_step4_cache_and_runs_nullable (head)`, and FastAPI app starts cleanly under Uvicorn.
- [x] Step 5: Added `EmbeddingConfig` loader (`config/models.yaml`), `EmbeddingClient` protocol with fail-explicit `UnavailableEmbeddingClient`, and `InvalidEmbeddingError` / `DeduplicationError` exceptions.
- [x] Step 5: Added `article_duplicates` ORM model (`canonical_article_id`, `duplicate_type`, `similarity`, `near_dedup_status`, `near_dedup_error`) and Alembic migration `0004_step5_deduplication` preserving all Steps 1–4 tables and data.
- [x] Step 5: Implemented code-only exact (`content_hash`) and near-duplicate (cosine similarity strictly `> 0.95`) detection (`src/news_analysis/pipeline/dedup.py`) with explicit invalid-vector handling, provider-unavailability surfacing while keeping exact dedup operational, and embedding run logging (`runs` with nullable `tokens`/`cost`, without expanding Step 4's cache scope).
- [x] Step 5: Exposed duplicate detection status, canonical article links, and run actions in the FastAPI JSON API (`/api/deduplication`, `/api/deduplication/run`) and server-rendered HTML UI (`/`, `/deduplication/run`, `/articles/{id}`) without discarding any article.
- [x] Step 5: Added Step 5 fixture articles (`fixtures/dedup_wire_original.txt`, `fixtures/dedup_wire_syndicated_edit.txt`, `fixtures/dedup_distinct_story.txt`) and 9 offline `unittest` tests (`tests/test_deduplication.py`) using `FakeEmbeddingClient`.
- [x] Step 5: Verified full 59-test `unittest` suite passes, Alembic migration upgrades cleanly to `0004_step5_deduplication (head)`, and FastAPI app starts cleanly under Uvicorn.
- [x] Step 6 (Harness & Schema): Audited repository and confirmed no complete human-labeled golden set exists (`0` events, `0` articles in `golden_set/golden_set.json`); did not invent articles, events, labels, or results.
- [x] Step 6 (Harness & Schema): Added documented machine-readable golden-set schema (`golden_set/golden_set.schema.json` and `golden_set/SCHEMA.md`).
- [x] Step 6 (Harness & Schema): Implemented offline code-only grounding evaluation harness (`src/news_analysis/pipeline/golden_eval.py`) running every labeled claim through `ground_claims`, enforcing 20 events × 5 articles (100 articles) and 100% quote-match rate, and verifying altered quotes and wrong paragraph indexes are rejected.
- [x] Step 6 (Harness & Schema): Added 6 offline unit tests (`tests/test_golden_eval.py`) using ephemeral test structures (no fake golden set persisted) and verified full 65-test `unittest` suite passes.
- [x] Step 7: Added `article_upload_provenance` ORM model (`source_filename`, `raw_file_hash`, `page_count`) and Alembic migration `0005_step7_pdf_provenance` preserving all Steps 1–6 tables and data without fabricating URLs.
- [x] Step 7: Implemented text-based PDF extraction (`src/news_analysis/ingest/pdf_extractor.py`) using `pypdf` and `ingest_pdf_article` (`src/news_analysis/ingest/service.py`) feeding extracted text through existing hashing, stable paragraph indexing, storage, exact deduplication, and summary flows (no OCR, no article-body export).
- [x] Step 7: Added PDF upload routes to the FastAPI JSON API (`POST /api/articles/pdf`) and server-rendered HTML UI (`POST /ingest/pdf`) surfacing explicit errors for invalid/empty/image-only PDFs and `ModelUnavailableError` without discarding stored articles.
- [x] Step 7: Added synthetic, non-copyrighted checked-in PDF fixtures (`fixtures/sample_article.pdf`, `fixtures/no_text_scan.pdf`) and 6 offline unit tests (`tests/test_pdf_ingestion.py`) using `FakeModelClient`.
- [x] Step 7: Verified full 71-test `unittest` suite passes, Alembic migration upgrades cleanly to `0005_step7_pdf_provenance (head)`, and FastAPI app starts cleanly under Uvicorn.
- [x] Step 8: Added `article_feed_provenance` ORM model (`feed_url`, `feed_title`, `entry_guid`, `is_partial_excerpt`, `fetch_error`) and Alembic migration `0006_step8_rss_provenance` preserving all Steps 1–7 tables and data.
- [x] Step 8: Implemented RSS feed fetcher/parser (`src/news_analysis/ingest/rss.py`) using `feedparser` and `ingest_rss_feed` (`src/news_analysis/ingest/service.py`) routing each item through existing URL ingestion, preserving available item metadata without fabrication, marking fallback RSS excerpts explicitly as partial (`is_partial_excerpt=True`, `status='partial'`), and surfacing per-item failures without hiding succeeded items.
- [x] Step 8: Added RSS ingestion routes to the FastAPI JSON API (`POST /api/articles/rss`) and server-rendered HTML UI (`POST /ingest/rss`) showing per-item outcomes, partial RSS excerpt warnings/badges, exact deduplication, and explicit `ModelUnavailableError` handling without discarding ingested articles or paragraphs.
- [x] Step 8: Added checked-in synthetic RSS fixtures (`fixtures/sample_feed.xml`, `fixtures/empty_feed.xml`) and 6 offline unit tests (`tests/test_rss_ingestion.py`) using `httpx.MockTransport` and `FakeModelClient`.
- [x] Step 8: Verified full 77-test `unittest` suite passes, Alembic migration upgrades cleanly to `0006_step8_rss_provenance (head)`, and FastAPI app starts cleanly under Uvicorn.
- [x] Step 9: Added typed non-retryable/permanent-input exceptions (`NonRetryableError`, `PermanentInputError`, `InvalidUrlError`, `InvalidFeedError`, `ClaimExtractionPreconditionError`, `ClaimClassificationPreconditionError`) and shared testable `RetryPolicy` + `execute_with_retry` (`src/news_analysis/core/retry.py`) with max 3 attempts (initial + 2 retries), short bounded delays, and injectable wait function.
- [x] Step 9: Added `ingestion_failures` ORM model and Alembic migration `0007_step9_ingestion_failures` preserving all Steps 1–8 tables and data so exhausted initial URL/RSS fetch failures retain a visible partial/failure record with submitted URL, attempts, and error.
- [x] Step 9: Applied the shared retry policy across URL fetch/extraction, RSS article fetches, summary generation, claim extraction, claim sourcing classification, and near-duplicate embedding generation — skipping retries on cache hits, malformed user input, precondition failures, and `ModelUnavailableError`, recording every actual model attempt in `runs` with NULL tokens/cost when unavailable, and marking articles `partial` with visible attempt count and error while preserving all stored data.
- [x] Step 9: Surfaced retry exhaustion, attempt counts, model run attempts, and retained URL ingestion failure records cleanly in the FastAPI JSON API (`/api/ingestion-failures` and pipeline endpoints) and server-rendered HTML UI without hiding successful RSS items.
- [x] Step 9: Added 16 offline unit tests (`tests/test_retry_and_failures.py`) with fake fetchers/model clients/embedding providers and zero-sleep wait injection, plus Alembic migration `0006` -> `0007` data-preservation test.
- [x] Step 9: Verified full 93-test `unittest` suite passes, Alembic migration upgrades cleanly to `0007_step9_ingestion_failures (head)`, and FastAPI app starts cleanly under Uvicorn.
- [x] Product UI: React/Vite workspace for ingestion, article review, claims, duplicate status, and ingestion failures.
- [x] Fact-check alerts: optional Google Fact Check Claim Search integration queries each grounded claim on demand and persists returned reviews with human-confirmed / rejected match status.
- [x] Add article fact-check summary fields and Alembic migration `0010_fact_check_scans`; migration applied during API startup.
- [x] Add fact-check dashboard and per-article scan / match-decision endpoints; calculate false-rated claim share only from human-confirmed, clearly true/false ratings, excluding mixed or conflicting ratings.
- [x] Add Fact-check alerts navigation and frontend with claim quotes, paragraph references, linked reviews, human match controls, and clear percentage denominator/caveat.
- [x] Verify Python compilation, `npm run typecheck`, `npm run build`, `/health`, `/api/fact-checks`, and home route.
- [ ] Configure `GOOGLE_FACTCHECK_API_KEY` and run a live fact-check search; until then the UI reports fact-check lookup as unconfigured.
- [x] Event groups: persistent clusters, user-reviewed local similarity suggestions, editable labels and article membership, and remove-group action (`0008_event_clusters`).
- [x] Add focused event tests for suggestion grouping, cluster create/edit/delete, duplicate/missing/conflicting membership rejection, and migration preservation (`tests/test_event_clustering.py`; 5 tests).
- [x] Keep tests that expect an unavailable model offline even when a developer Z.ai key exists in `.env`.
- [x] Current verification: all 99 offline tests from event-cluster work pass; `npm run typecheck`, `npm run build`, Python `compileall`, Alembic at `0008_event_clusters`, and live API startup checks pass. UI: `http://localhost:3000`.

## NEXT

- [x] Implement cross-outlet event comparison: agreements and differences cite saved grounded claims; possible coverage gaps identify articles with no matching claim in the reviewed ledger. Every citation is checked against the stored paragraph, and every model attempt is logged.
- [x] Add `POST /api/clusters/{cluster_id}/compare` and an Events UI comparison view with clickable Article ID / paragraph references; Python compile, frontend typecheck/build, and live OpenAPI route registration verified.
- [x] Assemble and persist the fixed report template from analyst-selected grounded claims: three situation lines, five cited developments, claim ledger, supported differences, open questions, tentative claim-ledger gaps, and dated source list.
- [x] Add report snapshots and selected claim references (`reports`, `report_items`) with Alembic migration `0009_event_reports`, report create/list/detail APIs, and a report review UI.
- [x] Export report snapshots to PDF/DOCX after revalidating every exact quote against its stored article paragraph; exports contain article/paragraph citations and omit source quotes and article bodies.
- [x] Add export tests for PDF/DOCX citation visibility, no body-text leakage, stale/altered quote rejection, and missing reports (`tests/test_report_exports.py`; 3 tests).
- [x] Current report verification: full offline suite passes (102 tests); frontend typecheck/build and Python compile pass; Alembic is at `0009_event_reports`; export API responds and rejects invalid citations with HTTP 409.
- [x] Add configurable per-report spend budget (`REPORT_COST_CAP_USD`, default `$0.15`) and record known cost, cost completeness, article count, elapsed time, 90-second target result, truncation reason, and model run IDs in every newly assembled report.
- [x] Gracefully omit model-backed report comparison/open-question/coverage-gap synthesis when the active provider has no verified price schedule; show the omitted sections and reason in the report UI, PDF, and DOCX rather than claiming no differences were found. Existing model-run logs keep provider-returned `runs.cost` where available and show `Unknown` where the adapter provides no price; no cost estimates are fabricated.
- [x] Add a synthetic 10-article report benchmark (`tests/test_report_cost_and_benchmark.py`); latest measured local report API assembly time: **0.011s**, below the PRD target of 90 seconds. This measures deterministic local assembly and does not measure live-provider latency.
- [x] Verify all **103** offline tests pass, frontend typecheck/build pass, and Python modules compile.
- [x] Add fresh-database startup and prior-milestone upgrade checks (`tests/test_startup_hardening.py`): startup reaches the single Alembic head, `/health` and `/` respond successfully, expected tables exist, and an existing article remains intact through automatic migration.
- [x] Walk through the UI using two synthetic rail-coverage fixtures: inspect ingestion options, review five paragraph-grounded claims, confirm their event group and label, assemble a cited report, verify visible budget truncation, and open both PDF and DOCX export controls. Export content and citation checks are covered by `tests/test_report_exports.py`.
- [x] Final hardening verification: **105** offline tests pass in 7.851s; `npm run typecheck`, `npm run build`, and Python compilation pass. The 10-article synthetic report benchmark measured **0.014s** in the final full-suite run.

The full human-labeled 20-event/100-article golden set is out of scope per the user's instruction. The optional evaluation harness may remain, but it is not a blocker for these tasks. Current configured Groq Qwen3.8-27B model availability was confirmed by `/health`. Fact-check search requires a separate optional Google Fact Check Tools API key; it is not currently configured.

Coverage gaps are presented as tentative gaps in the extracted claim ledger, not proof that the full article omitted a topic. The UI directs analysts to check the complete source text.

## Verification

### Step 0 Verification Command

```sh
python3 -c '
import tomllib
from pathlib import Path

root = Path("news-analysis-assistant")
expected_dirs = [
    "config",
    "src",
    "src/news_analysis",
    "src/news_analysis/api",
    "src/news_analysis/core",
    "src/news_analysis/db",
    "src/news_analysis/ingest",
    "src/news_analysis/pipeline",
    "src/news_analysis/reports",
    "tests",
    "fixtures",
]
expected_files = [
    "config/models.yaml",
    "src/news_analysis/__init__.py",
    "pyproject.toml",
    "PROGRESS.md",
]

for d in expected_dirs:
    p = root / d
    assert p.is_dir(), f"Missing directory: {p}"
for f in expected_files:
    p = root / f
    assert p.is_file(), f"Missing file: {p}"

with (root / "pyproject.toml").open("rb") as fh:
    data = tomllib.load(fh)

expected_deps = [
    "fastapi",
    "uvicorn",
    "sqlalchemy",
    "alembic",
    "pydantic-settings",
    "httpx",
    "trafilatura",
    "pypdf",
    "feedparser",
    "python-docx",
    "reportlab",
    "python-multipart",
    "pyyaml",
]
proj = data["project"]
assert proj["name"] == "news-analysis-assistant"
assert proj["requires-python"] == ">=3.12"
assert proj["dependencies"] == expected_deps
assert data["tool"]["setuptools"]["packages"]["find"]["where"] == ["src"]

name = proj["name"]
req_py = proj["requires-python"]
dep_count = len(proj["dependencies"])
print(f"OK: verified {len(expected_dirs)} directories, {len(expected_files)} files, and parsed pyproject.toml ({name}, requires-python={req_py}, {dep_count} dependencies)")
'
```

### Step 0 Result

Exit code: `0`

```text
OK: verified 11 directories, 4 files, and parsed pyproject.toml (news-analysis-assistant, requires-python=>=3.12, 13 dependencies)
```

### Step 1 Verification Commands

#### 1. Unit tests (inside isolated `.venv`, zero network calls or credentials)

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" python3 -m unittest discover -s tests -v
```

Result (exit code `0`):

```text
Ran 22 tests in 0.536s

OK
```

#### 2. Alembic migration and Uvicorn app startup verification

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" bash -c '
set -e
alembic upgrade head
alembic current
uvicorn news_analysis.api.app:app --host 127.0.0.1 --port 8011 --log-level warning &
UV_PID=$!
trap "kill $UV_PID 2>/dev/null || true; wait $UV_PID 2>/dev/null || true" EXIT
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8011/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.2
done
echo "HEALTH: $(curl -sS http://127.0.0.1:8011/health)"
echo "HOME_STATUS: $(curl -sS -o /dev/null -w "%{http_code}" http://127.0.0.1:8011/)"
'
```

Result (exit code `0`):

```text
0001_step1_initial_schema (head)
HEALTH: {"status":"ok","provider":"antigravity","model":"DeepSeek V4.1"}
HOME_STATUS: 200
```

### Step 2 Verification Commands

#### 1. Unit tests (offline, fake extractor, zero network calls or credentials)

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" python3 -m unittest discover -s tests -v
```

Result (exit code `0`):

```text
Ran 34 tests in 1.415s

OK
```

#### 2. Alembic migration upgrade and Uvicorn app startup verification

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" bash -c '
set -e
alembic upgrade head
alembic current
uvicorn news_analysis.api.app:app --host 127.0.0.1 --port 8012 --log-level warning &
UV_PID=$!
trap "kill $UV_PID 2>/dev/null || true; wait $UV_PID 2>/dev/null || true" EXIT
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8012/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.2
done
echo "HEALTH: $(curl -sS http://127.0.0.1:8012/health)"
echo "HOME_STATUS: $(curl -sS -o /dev/null -w "%{http_code}" http://127.0.0.1:8012/)"
'
```

Result (exit code `0`):

```text
0002_step2_claims (head)
HEALTH: {"status":"ok","provider":"antigravity","model":"DeepSeek V4.1"}
HOME_STATUS: 200
```

### Step 3 Verification Commands

#### 1. Unit tests (offline, fake classifier, zero network calls or credentials)

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" python3 -m unittest discover -s tests -v
```

Result (exit code `0`):

```text
Ran 42 tests in 1.806s

OK
```

#### 2. Alembic head check and Uvicorn app startup verification

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" bash -c '
set -e
alembic current
uvicorn news_analysis.api.app:app --host 127.0.0.1 --port 8013 --log-level warning &
UV_PID=$!
trap "kill $UV_PID 2>/dev/null || true; wait $UV_PID 2>/dev/null || true" EXIT
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8013/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.2
done
echo "HEALTH: $(curl -sS http://127.0.0.1:8013/health)"
echo "HOME_STATUS: $(curl -sS -o /dev/null -w "%{http_code}" http://127.0.0.1:8013/)"
'
```

Result (exit code `0`):

```text
0002_step2_claims (head)
HEALTH: {"status":"ok","provider":"antigravity","model":"DeepSeek V4.1"}
HOME_STATUS: 200
```

### Step 4 Verification Commands

#### 1. Unit tests (offline, fake model clients, zero network calls or credentials)

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" python3 -m unittest discover -s tests -v
```

Result (exit code `0`):

```text
Ran 50 tests in 2.782s

OK
```

#### 2. Alembic migration upgrade and Uvicorn app startup verification

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" bash -c '
set -e
alembic upgrade head
alembic current
uvicorn news_analysis.api.app:app --host 127.0.0.1 --port 8014 --log-level warning &
UV_PID=$!
trap "kill $UV_PID 2>/dev/null || true; wait $UV_PID 2>/dev/null || true" EXIT
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8014/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.2
done
echo "HEALTH: $(curl -sS http://127.0.0.1:8014/health)"
echo "HOME_STATUS: $(curl -sS -o /dev/null -w "%{http_code}" http://127.0.0.1:8014/)"
'
```

Result (exit code `0`):

```text
0003_step4_cache_and_runs_nullable (head)
HEALTH: {"status":"ok","provider":"antigravity","model":"DeepSeek V4.1"}
HOME_STATUS: 200
```

### Step 5 Verification Commands

#### 1. Unit tests (offline, fake embeddings, zero network calls or credentials)

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" python3 -m unittest discover -s tests -v
```

Result (exit code `0`):

```text
Ran 59 tests in 3.402s

OK
```

#### 2. Alembic migration upgrade and Uvicorn app startup verification

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" bash -c '
set -e
alembic upgrade head
alembic current
uvicorn news_analysis.api.app:app --host 127.0.0.1 --port 8015 --log-level warning &
UV_PID=$!
trap "kill $UV_PID 2>/dev/null || true; wait $UV_PID 2>/dev/null || true" EXIT
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8015/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.2
done
echo "HEALTH: $(curl -sS http://127.0.0.1:8015/health)"
echo "HOME_STATUS: $(curl -sS -o /dev/null -w "%{http_code}" http://127.0.0.1:8015/)"
echo "DEDUP_STATUS: $(curl -sS -o /dev/null -w "%{http_code}" http://127.0.0.1:8015/api/deduplication)"
'
```

Result (exit code `0`):

```text
0004_step5_deduplication (head)
HEALTH: {"status":"ok","provider":"antigravity","model":"DeepSeek V4.1"}
HOME_STATUS: 200
DEDUP_STATUS: 200
```

### Step 6 Verification Commands

#### 1. Unit tests (offline, zero network calls or credentials)

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" python3 -m unittest discover -s tests -v
```

Result (exit code `0`):

```text
Ran 65 tests in 3.850s

OK
```

#### 2. Grounding gate evaluation against default repository golden set path

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" python3 -m news_analysis.pipeline.golden_eval
```

Historical result at the time of the run (exit code `1`; the evaluator found no dataset). Per the later scope change above, this optional gate no longer blocks clustering or reports:

```text
dataset_exists: false
event_count: 0
article_count: 0
quote_match_rate: null
gate_passed: false
m3_cleared: false
```

### Step 7 Verification Commands

#### 1. Unit tests (offline, fake model client, zero network calls or credentials)

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" python3 -m unittest discover -s tests -v
```

Result (exit code `0`):

```text
Ran 71 tests in 4.913s

OK
```

#### 2. Alembic migration upgrade and Uvicorn app startup verification

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" bash -c '
set -e
alembic upgrade head
alembic current
uvicorn news_analysis.api.app:app --host 127.0.0.1 --port 8017 --log-level warning &
UV_PID=$!
trap "kill $UV_PID 2>/dev/null || true; wait $UV_PID 2>/dev/null || true" EXIT
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8017/health >/dev/null 2>&1; then
    break
  fi
  sleep 0.2
done
echo "HEALTH: $(curl -sS http://127.0.0.1:8017/health)"
echo "HOME_STATUS: $(curl -sS -o /dev/null -w "%{http_code}" http://127.0.0.1:8017/)"
'
```

Result (exit code `0`):

```text
0005_step7_pdf_provenance (head)
HEALTH: {"status":"ok","provider":"antigravity","model":"DeepSeek V4.1"}
HOME_STATUS: 200
```

### Step 8 Verification Commands

#### 1. Unit tests (offline, mocked HTTP + fake model client, zero network calls or credentials)

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" python3 -m unittest discover -s tests -v
```

Result (exit code `0`):

```text
Ran 77 tests in 6.404s

OK
```

#### 2. Alembic migration upgrade and Uvicorn app startup verification

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" bash -c 'alembic upgrade head && alembic current'
```

Result (exit code `0`):

```text
0006_step8_rss_provenance (head)
HEALTH: 200 {'status': 'ok', 'provider': 'antigravity', 'model': 'DeepSeek V4.1'}
HOME: 200 has_rss_form= True
```

### Step 9 Verification Commands

#### 1. Unit tests (offline, fake fetchers/model/embedding clients, zero-sleep wait injection)

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" python3 -m unittest discover -s tests -v
```

Result (exit code `0`):

```text
Ran 93 tests in 11.276s

OK
```

#### 2. Alembic migration upgrade and Uvicorn app startup verification

```sh
env -C news-analysis-assistant PATH="/app/applet/news-analysis-assistant/.venv/bin:$PATH" bash -c 'alembic upgrade head && alembic current'
```

Result (exit code `0`):

```text
0007_step9_ingestion_failures (head)
HEALTH: 200 {'status': 'ok', 'provider': 'antigravity', 'model': 'DeepSeek V4.1'}
HOME: 200
INGESTION_FAILURES: 200 []
```


