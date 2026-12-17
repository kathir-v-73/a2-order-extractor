# Design Assumptions & Decisions

1. **Workspace Root Layout**: Project directories (`extraction_core/`, `profiles/`, `backend/`, `ui/`, `seed/`, `migrations/`, `eval/`, `tests/`, `docs/`, `config/`) live directly at the repository root (`e:\A2 Extraction Project`) rather than nested inside an extra `a2_extractor/` subdirectory, so `python -m backend.app.db`, `uvicorn backend.app.main:app`, `python eval/run_eval.py`, and `pytest` execute cleanly from the root.
2. **SMJ Dataset Seed**: The 112-item `JEWELLERY_DATASET` provided by the owner is saved at `seed/smj_jewellery_dataset.py` and converted to `seed/smj_catalogue.json` via `seed/convert_smj_dataset.py`. Items without a Tamil spelling in `seed/smj_extra_aliases.csv` leave `tamil_name` empty and are stored with `verified=false`.
3. **Database Primary vs Test**: MySQL 8 (`utf8mb4` / `utf8mb4_unicode_ci`) via `PyMySQL` + `cryptography` is the primary database. SQLite is used only in automated tests when `MYSQL_TEST_URL` is not set.
4. **Prompt & Pricing Configuration**: Model IDs are read exclusively from `.env` (via `pydantic-settings`). Token pricing is externalised in `config/pricing.yaml` so rates can be updated without code changes.
5. **Tamil Normalisation**: `normalize_tamil()` applies Unicode NFC normalisation, removes zero-width characters (`\u200b`, `\u200c`, `\u200d`, `\ufeff`), and reorders visually-inverted Tamil vowel signs (`ெ`, `ே`, `ை` before a consonant+pulli or base consonant) to canonical logical order (`consonant + vowel_sign`) so OCR/PDF text like `"ெகா"` normalises to `"கொ"`.

## SMJ Bills Mode Assumptions
6. **Circled Numbers / Ticks (`corrected`)**: Added an empty, operator-editable `corrected` column on bill lines so staff can enter physical-count/corrected notes if needed; never auto-filled.
7. **`US` and `Wt C` Columns**: Preserved as optional audit fields (`us_code`, `wt_c`), extracted when printed and `null` when absent.
8. **`M/S Silar Basha` Role**: Treated as `supplier_name` when printed in the estimate header (`NO: 05 M/S Silar Basha`), editable in the Bills Review UI.
9. **Fine Weight to Price Conversion**: Both printed `amount`/`labour_amount` and computed `fine_value_rs` (`fine_wt × silver_rate_per_g` when silver rate / BHAV is printed) are exposed and highlighted alongside quantity, weight, unit rate, and printed/computed totals.
10. **Mobile Numbers & Supplier Names**: Stored verbatim as printed per document (never merged across documents).
