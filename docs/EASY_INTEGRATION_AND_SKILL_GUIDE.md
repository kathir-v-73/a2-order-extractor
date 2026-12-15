# Easy Guide: Plugging A² Order Extractor Into Any Website (and Turning It Into an AI Skill!)

> **Who is this guide for?** Anyone! Even if you have never connected two apps together before, you can follow these steps one by one.

Think of this project like **LEGO blocks**:
- **`extraction_core/`** is **The Brain** — it looks at photos of handwritten or printed order slips, cleans up blurry/tilted photos, reads the items, checks the math, and fixes spelling.
- **`profiles/`** is **The Recipe Card** — a tiny text file (`.yaml`) that tells The Brain what kind of shop you have (for example: *jewellery*, *hardware*, *grocery*, *pharmacy*, or *bakery*).
- **`backend/` + `ui/`** is **The Storefront** — a ready-made API and web page if you want to run it as its own app.

You can plug **The Brain + Recipe Card** into *any* website (React, Next.js, Django, FastAPI, Flask, WordPress, Shopify, or a plain HTML site), put it on GitHub, and even teach an AI chatbot to wire it up for you automatically!

---

## Part 1: How to Copy `extraction_core/` + `profiles/` Into Another Website or GitHub Repo

There are **two easy ways** to use this in another website. Pick the one that matches your website:

### Option A: Your website is NOT Python (React, Next.js, PHP, WordPress, Node.js, etc.)
**Don't copy Python files into a JavaScript/PHP site!** Instead, run A² Extractor as its own helper server and let your website talk to it over HTTP:

1. Keep this project running (locally or on a server) with:
   ```bash
   uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
   ```
2. In your website's upload button, send the photo to `POST http://your-extractor-server:8000/api/v1/jobs` (with header `X-API-Key: <your API_KEY>`).
3. Poll `GET /api/v1/jobs/{job_id}` until `status` is `"completed"`, then fetch the extracted rows from `GET /api/v1/jobs/{job_id}/items`.

---

### Option B: Your website IS Python (FastAPI, Flask, Django, Streamlit)
You can copy the Brain and Recipe Card right into your website's folder!

> **Important note:** Right now, `extraction_core/` imports settings and database models from `backend/app/config.py` and `backend/app/models.py`, and reads model prices from `config/pricing.yaml`. So copy those helper files too!

#### Step 1: Copy the folders into your target repository
From the root of your **target website repo**, copy these items from `A2 Extraction Project`:

```text
your-other-website/
├── extraction_core/          <-- Copy the whole folder (The Brain)
├── profiles/                 <-- Copy the folder (Recipe Cards)
├── config/
│   └── pricing.yaml          <-- Copy (token cost lookup)
└── backend/
    └── app/
        ├── __init__.py
        ├── config.py         <-- Copy (reads .env settings)
        ├── db.py             <-- Copy (database session helper)
        └── models.py         <-- Copy (SQLAlchemy tables)
```

*(If your target repo already has a `backend/` folder, either rename A²'s `backend` or ask the AI Skill in Part 3 to merge them cleanly!)*

#### Step 2: Install the Python packages
Add the packages from `requirements.txt` into your target project and install them:

```bash
pip install -r requirements.txt
```

#### Step 3: Add your secret keys to `.env`
Copy `.env.example` to `.env` in your target repo and fill in your Gemini API key:

```env
GEMINI_API_KEY=your-real-gemini-api-key
DEFAULT_PROFILE=my_shop
```

#### Step 4: Create a Recipe Card (`profiles/my_shop.yaml`)
Copy `profiles/hardware.yaml` or `profiles/jewellery.yaml`, rename it to `profiles/my_shop.yaml`, and change the `fields`, `unit_aliases`, `number_words`, and `examples` to match your shop.

#### Step 5: Call `run_extraction()` in 6 lines of Python!
Anywhere in your website's backend, run:

```python
from pathlib import Path
from extraction_core import ExtractionOptions, load_profile, run_extraction

profile = load_profile("profiles/my_shop.yaml")
images = [Path("slip_page1.jpg").read_bytes(), Path("slip_page2.jpg").read_bytes()]
result = run_extraction(
    images=images,
    profile=profile,
    options=ExtractionOptions(output_language="en"),
)

for line in result.lines:
    print(line.line_no, line.name_en or line.product_name, line.quantity, line.unit)
```

That's it! `result.lines` gives you clean, structured rows ready to save or display on your website.

---

## Part 2: How to Deploy This Project to GitHub and Reuse It Across Multiple Websites

Putting this project on GitHub lets you back it up, share it, and reuse it on **as many websites as you want**.

### Step 1: Check `.gitignore` (Keep Secrets Safe!)
Never upload `.env`, `uploads/`, or `.venv/` to GitHub. Check that your `.gitignore` includes:
- `.env`
- `.venv/`
- `uploads/`
- `__pycache__/`

### Step 2: Push to GitHub
1. Go to [github.com](https://github.com) and click **New repository** (name it e.g. `a2-order-extractor`). Do **not** add a README if you already have one locally.
2. Open a terminal in `e:\A2 Extraction Project` and run:

```bash
git init
git add .
git commit -m "Initial commit: A2 Order Extractor"
git branch -M main
git remote add origin https://github.com/<YOUR-USERNAME>/a2-order-extractor.git
git push -u origin main
```

### Step 3: Reuse It Across Multiple Websites
Once it's on GitHub, you have **two ways** to power 2, 5, or 50 different websites:

#### Pattern 1: One Central Extraction Server (Easiest to Maintain)
1. Deploy your GitHub repo **once** using the included `Dockerfile` (to Railway, Render, Fly.io, Google Cloud Run, or your own VPS).
2. Put **all** your shop recipe cards inside `profiles/` (e.g., `profiles/jewellery.yaml`, `profiles/hardware.yaml`, `profiles/bakery.yaml`, `profiles/pharmacy.yaml`).
3. Website A calls the server with `profile_name="jewellery"`.
4. Website B calls the same server with `profile_name="bakery"`.
5. When you improve `extraction_core/`, **every website gets smarter at once!**

#### Pattern 2: Git Submodule (For Separate Python Repos)
If each website wants its own private copy of `extraction_core/` linked to your GitHub repo:

```bash
# Inside website-b repo:
git submodule add https://github.com/<YOUR-USERNAME>/a2-order-extractor.git vendor/a2-extractor
```

Then each website keeps its own `profiles/website_b.yaml` and imports `extraction_core` from `vendor/a2-extractor`. To pull updates later, just run `git submodule update --remote`.

---

## Part 3: How to Turn This Into an AI Chatbot Skill (`SKILL.md`)

Instead of wiring everything by hand for every new website, you can save a **Skill** (`SKILL.md`).
When you give this Skill to an AI coding agent (like **Antigravity**, **Claude Code**, **Cursor**, or **Codex**), the chatbot will automatically:
1. **Read** your target website's files (to see if it uses Next.js, Django, FastAPI, React, MySQL, Postgres, etc.).
2. **Create or adapt** `profiles/<business>.yaml` and `seed/<business>_catalogue.json` for that website's products.
3. **Wire up** the API endpoint and frontend upload/review UI.
4. **Optimize** image compression, language settings, token budgets, and tests for that website.

### Where to Save the Skill
- **For one project only:** Save it inside that project at `.agent/skills/a2-extractor-integrator/SKILL.md` (or `.claude/skills/a2-extractor-integrator/SKILL.md`).
- **For ALL your projects (global):** Save it in your user skills folder, e.g. `~/.gemini/antigravity/skills/a2-extractor-integrator/SKILL.md`.
- **In any web chatbot:** Simply paste the `SKILL.md` text at the top of your chat and say: *"Use this skill to integrate A² Order Extractor into my website."*

---

## Part 4: Ready-to-Copy `SKILL.md` Template

Copy everything inside the box below and save it as `SKILL.md`:

````markdown
---
name: a2-extractor-integrator
description: Automatically integrate, adapt, and optimize the A2 Order Extractor (extraction_core + profiles) into any target website or repository. Reads the target codebase, generates a tailored profile YAML and seed catalogue, wires up backend API routes and frontend upload/review UI, and verifies with tests.
---

# A² Order Extractor Integrator Skill

Use this skill whenever the user asks to integrate, embed, or adapt the **A² Order Extractor** (`extraction_core/` + `profiles/`) into a target website, app, or repository.

## Goals
1. Inspect the target website's stack, data models, and UI patterns before writing any code.
2. Choose the cleanest integration mode (embedded Python module vs. HTTP microservice).
3. Create or adapt `profiles/<business>.yaml` (and optional catalogue seed data) to match the target website's domain.
4. Wire up the upload -> extract -> review -> save flow end-to-end.
5. Optimize performance, token cost, and accuracy, then verify with automated tests.

---

## Step 1: Inspect the Target Website
Read the target repository structure first (do not guess):
- Identify the **backend framework** (e.g., FastAPI, Django, Flask, Next.js API routes, Express, Laravel) and **language**.
- Identify the **frontend framework** (e.g., React, Next.js, Streamlit, Vue, plain HTML/Jinja).
- Identify the **database** (MySQL, PostgreSQL, SQLite, Prisma, Mongoose, etc.) and existing **Order / Product / LineItem** tables or schemas.
- Check if `extraction_core/` and `profiles/` are already present in the repo, or if the user wants to connect to a deployed A² Extractor API URL.

## Step 2: Choose the Integration Mode
- **Mode A — Python Backend (FastAPI / Django / Flask / Streamlit):**
  - Copy `extraction_core/`, `profiles/`, `config/pricing.yaml`, and (if needed) `backend/app/config.py`, `backend/app/db.py`, `backend/app/models.py` into the target repo (or import from a submodule/package).
  - If `backend.app.*` conflicts with the target repo's existing `backend/` package, either namespace A²'s package (e.g. `a2_backend/`) and update imports in `extraction_core/`, or wire `Settings` / SQLAlchemy models to the target repo's own config and DB session.
  - Call `run_extraction(images=..., profile=load_profile("profiles/<business>.yaml"), options=ExtractionOptions(...))`.
- **Mode B — Non-Python Website (Next.js / React / Node / PHP / Shopify):**
  - Do **not** force Python into a JS/PHP runtime.
  - Configure the target website to call the A² Extractor REST API (`POST /api/v1/jobs`, `GET /api/v1/jobs/{id}`, `GET /api/v1/jobs/{id}/items`, `POST /api/v1/jobs/{id}/confirm`) using `BACKEND_URL` and `X-API-Key`.
  - Create a thin proxy route in the target backend so `API_KEY` is never exposed to the browser.

## Step 3: Build & Adapt `profiles/<business>.yaml`
Create a domain-specific profile (using `profiles/jewellery.yaml` or `profiles/hardware.yaml` as reference) tailored to the target website:
1. Set `name`, `client_display_name`, `order_prefix`, `default_output_language` (`en`, `ta`, or `both`), and `currency`.
2. Define `fields` matching the target website's order/invoice columns (include `required: true`, `enum` values, and `formula` where applicable, e.g., `quantity*unit_price` or `quantity*individual_weight`).
3. Set `merge_key` and `sum_fields` so duplicate items across multiple slip photos merge accurately.
4. Set realistic `sanity_ranges` (min/max for quantity, weight, price, amount).
5. Add domain `unit_aliases`, `purity_aliases` (or grade/size aliases), `number_words` (local languages/transliterations), `pinned_terms`, and 3–5 concrete `examples` showing clean lines, bare numbers, and qualified lines.
6. If the target website already has a product catalogue in its DB or CSV/JSON, wire or export it as `catalogue_file` / `extra_aliases_file` so `CatalogueRetriever` matches the site's real SKUs.

## Step 4: Wire Backend API & Persistence
- Create or connect the upload endpoint to accept 1–20 images (`jpg`, `jpeg`, `png`, `webp`, `heic`).
- Map `ExtractionResult.lines` fields to the target website's Order / LineItem schema.
- Preserve human-in-the-loop review flags: `confidence`, `needs_review`, `review_reason`, and `alt_reading`.
- Never hardcode `GEMINI_API_KEY` or `API_KEY` in source files; load them from `.env` / environment variables and ensure `.env` is in `.gitignore`.

## Step 5: Wire Frontend Upload & Review UI
- Add a multi-image upload control (showing compression/progress if available).
- Render extracted rows in an editable table/grid:
  - Highlight rows where `needs_review == true` or `confidence < 0.85`.
  - Allow switching between **Merged** view and **Per-image** view when multiple photos are uploaded.
  - Support **Save Draft**, **Confirm / Submit Order**, and **Export (CSV / Excel)** matching the target site's design system.

## Step 6: Optimize for the Target Website
- **Image preprocessing:** Keep `max_image_side=2000` (or lower to `1400–1600` for fast mobile uploads) and `deskew=True`.
- **Language & prompts:** Set `output_language` to match the website's users (`en`, `ta`, or `both`) to avoid wasted output tokens.
- **Cost & reliability:** Configure `JOB_TOKEN_CAP`, `DAILY_TOKEN_CAP`, and `TWO_PASS_MODE=false` by default; enable `ENABLE_ESCALATION=true` only if the site processes very messy handwriting.
- **Scale:** If the target website has >50,000 catalogue aliases, recommend swapping `EmbeddingIndex` in `extraction_core/embeddings.py` to pgvector or Qdrant while keeping `CatalogueRetriever` unchanged.

## Step 7: Verify Before Finishing
1. Run the target project's test suite and any profile/extraction tests (`pytest`).
2. Test `load_profile("profiles/<business>.yaml")` to confirm schema validation passes with zero errors.
3. Run a smoke test (or mocked pipeline test) with a sample image and verify extracted rows map cleanly into the target website's database/UI.
4. Report exact files changed, env vars required, and observed test results.
````

---

## Quick Checklist Before You Go
- [ ] Copied `extraction_core/`, `profiles/`, `config/pricing.yaml` (and `backend/app/{config,db,models}.py` if embedding in Python)
- [ ] Added `GEMINI_API_KEY` to `.env` (and verified `.env` is in `.gitignore`)
- [ ] Created your own `profiles/<my_business>.yaml`
- [ ] Pushed to GitHub (without `.env` or `uploads/`)
- [ ] Saved `SKILL.md` so your AI chatbot can do this automatically for your next website!
