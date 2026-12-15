# Navigation & Button Test Report

Automated via `streamlit.testing.v1.AppTest` in `tests/test_navigation.py`.

| Page | Control / Scenario | Expected Destination / Behaviour | Result |
| :--- | :--- | :--- | :--- |
| `/upload` | Back button (`back_btn_Upload & Extract`) | Navigates to `/orders` | PASS |
| `/review` | Open without `?job=` | Redirects to `/upload` | PASS |
| `/review` | Open with unknown/deleted `?job=does-not-exist` | Redirects to `/upload` with message | PASS |
| `/review` | `Save draft` (`save_draft_btn`) | Calls `PUT /api/v1/jobs/{id}/items`, stays on `/review` | PASS |
| `/review` | `Confirm order` (`confirm_order_btn`) | Calls `POST /confirm`, navigates to `/order?order=1` | PASS |
| `/order` | Back button (`back_btn_Order Detail`) | Navigates to `/orders` | PASS |
| `/order` | Open with unknown `?order=999999` | Redirects to `/orders` | PASS |
| `/orders` | Back button (`back_btn_Orders`) | Navigates to `/upload` | PASS |
| `/catalogue` | Back button (`back_btn_Catalogue`) | Navigates to `/orders` | PASS |
| `/compressor` | Back button (`back_btn_Compressor Tool`) | Navigates to `/upload` | PASS |
| `/usage` | Back button (`back_btn_Token Usage`) | Navigates to `/orders` | PASS |
| `/settings` | Back button (`back_btn_Settings`) | Navigates to `/upload` | PASS |

## Manual Browser Checklist (Back / Forward / Refresh)

1. Navigate `/upload` -> `/orders` -> `/order?order=1`, then click Browser **Back**: verify `/orders` loads cleanly without losing state.
2. Click Browser **Forward**: verify `/order?order=1` reloads from DB.
3. On `/review?job=ID`, press **F5 / Refresh**: verify the same draft order rows reload from FastAPI/MySQL.
4. On `/review?job=ID` during an active extraction, click **Cancel extraction** -> **Yes, cancel**, then test both **Keep partial results** (`/review?job=ID`) and **Discard everything** (`/upload`).
