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
.\.venv\Scripts\python.exe eval/run_eval.py
```

### Backup MySQL Database
```powershell
.\.venv\Scripts\python.exe -m backend.app.db backup
```

---

## Docker (Optional)
```powershell
docker build -t a2-extractor .
docker run --env-file .env -p 8000:8000 a2-extractor
```

---

## Documentation
- [docs/EASY_INTEGRATION_AND_SKILL_GUIDE.md](docs/EASY_INTEGRATION_AND_SKILL_GUIDE.md) — Beginner-friendly guide + ready-to-copy `SKILL.md` for reusing in any website or GitHub repo
- [docs/INTEGRATION.md](docs/INTEGRATION.md) — Minimal Python integration (`run_extraction()`)
- [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md) — Design decisions & Tamil normalisation notes
- [docs/NAVIGATION_TEST_REPORT.md](docs/NAVIGATION_TEST_REPORT.md) — UI navigation & Back-button verification report
