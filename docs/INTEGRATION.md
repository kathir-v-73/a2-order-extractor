# Integrating `a2_extractor` into Another Website (React + TypeScript + Neon PostgreSQL)

`extraction_core/` is 100% profile-driven and has zero hard-coded business logic. To adapt it for any new business or app, create a new `profiles/<business>.yaml` file without changing core code.

---

## Architecture for Your Existing Website (React + TypeScript + Neon)

```text
React Frontend  ──(REST)──▶  TypeScript Backend  ──(SQL/ORM)──▶  Neon (PostgreSQL)
                                    │
                            (HTTP REST APIs)
                                    ▼
                        a2_extractor FastAPI Service
                    (extraction_core/ + profiles/*.yaml)
```

- Run the FastAPI extraction service (`uvicorn backend.app.main:app --host 0.0.0.0 --port 8000`) as an internal microservice.
- Your **TypeScript backend** proxies uploads to `a2_extractor`, polls until complete, stores the returned JSON in your **Neon (PostgreSQL)** database, and serves it to your **React frontend**.

---

## Step 1: TypeScript Backend Client (`extractorClient.ts`)

```ts
const EXTRACTOR_URL = process.env.EXTRACTOR_API_URL || "http://127.0.0.1:8000";
const EXTRACTOR_KEY = process.env.EXTRACTOR_API_KEY || "";

export async function extractDocument(files: File[], profileName: "jewellery" | "smj_bills" | string) {
  const form = new FormData();
  for (const f of files) form.append("files", f);
  form.append("profile_name", profileName);
  form.append("output_language", "both");

  const headers: Record<string, string> = EXTRACTOR_KEY ? { "X-API-Key": EXTRACTOR_KEY } : {};

  // 1. Start extraction job
  const startRes = await fetch(`${EXTRACTOR_URL}/api/v1/jobs`, { method: "POST", body: form, headers });
  if (!startRes.ok) throw new Error(await startRes.text());
  const { job_id } = await startRes.json();

  // 2. Poll until ready
  while (true) {
    await new Promise((r) => setTimeout(r, 1500));
    const jobRes = await fetch(`${EXTRACTOR_URL}/api/v1/jobs/${job_id}`, { headers });
    const job = await jobRes.json();
    if (["review", "partial", "confirmed"].includes(job.status)) break;
    if (["failed", "cancelled"].includes(job.status)) throw new Error(job.error_message || job.status);
  }

  // 3. Fetch structured result (bills or order lines)
  if (profileName === "smj_bills") {
    const billsRes = await fetch(`${EXTRACTOR_URL}/api/v1/bills?job_id=${job_id}`, { headers });
    const docs = await billsRes.json();
    return Promise.all(
      docs.map((d: { id: number }) => fetch(`${EXTRACTOR_URL}/api/v1/bills/${d.id}`, { headers }).then((r) => r.json()))
    );
  }
  const itemsRes = await fetch(`${EXTRACTOR_URL}/api/v1/jobs/${job_id}/items`, { headers });
  return itemsRes.json();
}
```

## Step 2: Save Extracted JSON into Neon (PostgreSQL)

In your TypeScript route handler (using `@neondatabase/serverless`, Drizzle, or Prisma):
- Store the bill header (`supplier_name`, `doc_no`, `doc_date`, `party_name`, `silver_rate`, `reconciliation_status`) in a `supplier_bills` table.
- Store `lines[]` in a `supplier_bill_lines` table (`DECIMAL(12,3)` for weights, `DECIMAL(14,2)` for INR amounts).
- Store `totals` JSONB in `supplier_bills.totals`.
- Expose `GET /api/bills`, `PUT /api/bills/:id`, and `POST /api/bills/merge` to your **React** frontend.

## Step 3: Reusing for Another Business (Zero Code Change)

1. Copy `profiles/jewellery.yaml` (order mode) or `profiles/smj_bills.yaml` (document/table mode) to `profiles/<new_client>.yaml`.
2. Edit `name`, `client_display_name`, `fields`, `merge_key`, and `unit_aliases`.
3. Pass `profile_name="<new_client>"` in `POST /api/v1/jobs`.

---

## Optional: Direct Python Integration (< 15 Lines)

```python
from pathlib import Path
from extraction_core.pipeline_bills import execute_bills_pipeline
from extraction_core.profile import load_profile
from extraction_core.schemas import ExtractionOptions

profile = load_profile("profiles/smj_bills.yaml")
images = [Path("bill_p1.jpg").read_bytes(), Path("bill_p2.jpg").read_bytes()]
docs, stats = execute_bills_pipeline(images=images, profile=profile, options=ExtractionOptions())
```
