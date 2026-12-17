# A² Order Extractor (`a2_extractor`)

Production-grade, profile-driven handwritten order extraction system (Tamil, English, Tanglish, and mixed scripts) built for **SMJ Jewellery** and reusable for any business (including **A2 Hardware Supply**) via a single YAML profile.

---

## Step-by-Step Setup & Run Guide (Windows PowerShell)

### Step 1: Create and Activate Virtual Environment
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### Step 2: Install Exact Pinned Dependencies
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### Step 3: Configure `.env`
Copy `.env.example` to `.env` and fill in your `MYSQL_PASSWORD`, `GEMINI_API_KEY`, and optional backup keys (`GEMINI_API_KEYS`):
```powershell
Copy-Item .env.example .env
```
Example `.env` values to update:
```ini
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_USER=root
MYSQL_PASSWORD=YOUR_MYSQL_PASSWORD
MYSQL_DB=a2_extractor
AUTO_MIGRATE=true

GEMINI_API_KEY=YOUR_PRIMARY_GEMINI_KEY
GEMINI_API_KEYS=YOUR_BACKUP_KEY_2,YOUR_BACKUP_KEY_3
MODEL_PRIMARY=gemini-3.8-flash
MODEL_CHEAP=gemini-3.5-flash-lite
```

### Step 4: Convert SMJ Dataset, Create MySQL Database, Migrate & Seed
```powershell
# 1. Convert SMJ dataset (112 items) to JSON
.\.venv\Scripts\python.exe seed\convert_smj_dataset.py

# 2. Create MySQL database if absent and run Alembic migrations
.\.venv\Scripts\python.exe -c "from backend.app.db import create_database_if_absent, run_alembic_upgrade; create_database_if_absent(); run_alembic_upgrade()"

# 3. Seed SMJ (112 items + extra aliases) and Hardware (24 items) idempotently
.\.venv\Scripts\python.exe -c "from backend.app.db import session_scope; from backend.app.seed import seed_all; 
with session_scope() as s: print(seed_all(s))"
```

### Step 5: Start the FastAPI Backend (Terminal 1)
```powershell
.\.venv\Scripts\uvicorn.exe backend.app.main:app --host 127.0.0.1 --port 8000
```
Verify backend health: open `http://127.0.0.1:8000/health` (or `http://127.0.0.1:8000/docs` for Swagger API docs).

### Step 6: Start the Streamlit UI (Terminal 2)
```powershell
.\.venv\Scripts\streamlit.exe run ui/streamlit_app.py --server.port 8501
```
Open **`http://localhost:8501`** in your browser.

---

## Running Tests & Evaluation

### Run All Automated Tests
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

### Run Database Tests Against Real MySQL 8
```powershell
$env:MYSQL_TEST_URL="mysql+pymysql://root:YOUR_MYSQL_PASSWORD@127.0.0.1:3306/a2_extractor_test?charset=utf8mb4"
.\.venv\Scripts\python.exe -m pytest tests/test_db_seed.py -v
```

### Run Golden Evaluation Harness
```powershell
# Handwritten orders baseline
.\.venv\Scripts\python.exe eval/run_eval.py

# SMJ Supplier Bills evaluation
.\.venv\Scripts\python.exe eval/run_eval.py --profile smj_bills
```

### Backup MySQL Database
```powershell
.\.venv\Scripts\python.exe -m backend.app.db backup
```

---

## Features Overview

### 1. Handwritten Orders (`profiles/jewellery.yaml` or any custom YAML profile)
- Reads handwritten Tamil, English, Tanglish, and mixed order slips (including two-column splits).
- Extracts raw text, extracted number, English / Tamil / Tanglish names, type, quantity, unit price, and total amount.
- RAG retrieval matching (`gemini-embedding-001`) against the 112-item SMJ catalogue + learned aliases.
- Safe cross-image merging with reversible **Merged** / **Per-image** views and A²-branded Excel + Print export.

### 2. SMJ Supplier Bills (`profiles/smj_bills.yaml`)
- Select **Document type: Supplier bills** on the **Upload & Extract** page.
- Extracts supplier header, party/customer name, bill number, date, silver rate (BHAV), every printed/handwritten row (`Code`, `Item Name`, `Pcs`, `Gross Wt`, `Less Wt`, `Wt C`, `Net Wt`, `Touch %`, `Wstg %`, `Eff Touch %`, `Fine Wt`, `Labour Rate`, `Labour INR`, `Amount`, `US`, `Remark`, `Bag Wt`), plus footer totals and balances.
- **Deterministic Reconciliation**: flags `gross - less != net`, `net * eff_touch != fine`, labour mismatches, and printed-vs-computed totals without ever overwriting printed numbers.
- **Multi-Page & Merge**: automatically groups pages of the same bill and deduplicates re-photographed pages; includes a **Merge Multiple Bills** tool on `/bills` to combine any split pages into one reconciled bill.
- **Dynamic Non-Empty Columns & Exports**: hides all-null columns (keeping `0.0`), formats numbers naturally (no trailing `.000`), and exports **5-sheet Excel** (`Documents`, `Lines` with `=SUM(...)`, `Totals_Reconciliation`, `Needs_Review`, `Source_Images`), **CSV**, **JSON**, and **Print** (any paper size such as A4 or Half A4).

---

## Docker (Optional)
```powershell
docker build -t a2-extractor .
docker run --env-file .env -p 8000:8000 a2-extractor
```

---

## Integrating into Your Existing Website (React + TypeScript + Neon)

### Files Needed for Integration
- **Core Extraction Engine (required):**
  - `extraction_core/` (entire folder: `pipeline.py`, `pipeline_bills.py`, `gemini_client.py`, `preprocess.py`, `prompts.py`, `schemas.py`, `schemas_bills.py`, `validators.py`, `validators_bills.py`, `profile.py`, `nlp.py`, `matcher.py`, `merger.py`, `embeddings.py`, `retrieval.py`, `tokens.py`, `jobs.py`)
  - `profiles/` (`jewellery.yaml`, `smj_bills.yaml`, or your new business `.yaml`)
  - `config/pricing.yaml`
- **REST API Microservice (if calling from React + TypeScript):**
  - `backend/app/` (`main.py`, `config.py`, `db.py`, `models.py`, `auth.py`, `routers/jobs.py`, `routers/bills.py`, `routers/catalogue_orders.py`, `services/`)
  - `seed/` (`smj_catalogue.json`, `smj_extra_aliases.csv`)
  - `requirements.txt`

### How to Integrate (React + TypeScript + Neon REST Flow)
1. Run `a2_extractor` as a FastAPI service (`uvicorn backend.app.main:app --host 0.0.0.0 --port 8000`) or in Docker (`docker build -t a2-extractor .`).
2. In your **TypeScript backend**, call the REST APIs (`POST /api/v1/jobs`, poll `GET /api/v1/jobs/{job_id}`, fetch `GET /api/v1/bills/{doc_id}` or `GET /api/v1/jobs/{job_id}/items`, merge via `POST /api/v1/bills/merge`, export via `GET /api/v1/bills/{doc_id}/export/{excel|csv|json|print}`). See [docs/INTEGRATION.md](docs/INTEGRATION.md) for the ready-to-paste `extractorClient.ts` code.
3. Save the returned JSON into your **Neon (PostgreSQL)** tables and serve them to your **React** frontend.

### Migrating Data / Schema from MySQL 8 to Neon (PostgreSQL)
1. **Option 1 — Point `a2_extractor` directly at Neon or keep Neon in TypeScript:**
   - If your TypeScript backend owns Neon, store the JSON returned by `GET /api/v1/bills/{id}` directly into Neon PostgreSQL tables (`supplier_bills` + `supplier_bill_lines`) using Drizzle, Prisma, or `@neondatabase/serverless`.
   - Column type mapping from MySQL (`backend/app/models.py`) to Neon PostgreSQL:
     - `Numeric(12, 3)` / `Numeric(14, 2)` → `NUMERIC(12, 3)` / `NUMERIC(14, 2)`
     - `LONGTEXT` JSON columns (`source_images_json`, `totals_json`, `flags_json`) → `JSONB`
     - `TINYINT(1)` / `Boolean` → `BOOLEAN`
     - `DateTime` → `TIMESTAMPTZ`
     - `INT AUTO_INCREMENT` → `SERIAL` or `GENERATED ALWAYS AS IDENTITY`
2. **Option 2 — Migrate existing SMJ catalogue / extracted records:**
   - Export `catalogue_items` + `catalogue_aliases` from MySQL as CSV/JSON (or re-seed from `seed/smj_catalogue.json` + `seed/smj_extra_aliases.csv` directly into Neon).
   - Export existing bills/orders as JSON (`GET /api/v1/bills/{id}/export/json`) and bulk-insert into Neon.

---

## Rollback / Extracting the Old Version (`v1.0.0`)

The previous version (Handwritten Orders only, before SMJ Supplier Bills) is preserved in Git commit `ab00d5a` (`Initial commit: A2 Order Extractor`). You can extract or restore it at any time:

```powershell
# Export the old version into a clean zip without changing your current workspace:
git archive --format=zip -o a2_extractor_v1_old.zip ab00d5a

# Or switch a separate folder / branch to the old version:
git checkout -b old-v1 ab00d5a
```

---

## Documentation
- [Integration Guide (React + TypeScript + Neon)](docs/INTEGRATION.md)
- [Easy Integration & Skill Guide](docs/EASY_INTEGRATION_AND_SKILL_GUIDE.md)
- [Architecture Assumptions](docs/ASSUMPTIONS.md)
- [Navigation Test Report](docs/NAVIGATION_TEST_REPORT.md)
