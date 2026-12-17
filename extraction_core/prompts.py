"""Prompt builder from ProjectProfile and database-backed glossary."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.models import CatalogueItem, Client, Order, OrderItem
from extraction_core.profile import ProjectProfile


def get_prompt_version() -> str:
    return get_settings().prompt_version


def build_glossary(
    profile: ProjectProfile,
    session: Session | None = None,
    max_terms: int | None = None,
) -> list[str]:
    """Build a compact glossary (english | tamil | tanglish) capped at glossary_max_terms.

    Never dumps the whole catalogue. Combines profile pinned_terms with the most
    frequently confirmed items from previous orders for this profile.
    """
    limit = max_terms or profile.glossary_max_terms
    seen: set[str] = set()
    lines: list[str] = []

    if session is not None:
        client = session.scalar(select(Client).where(Client.profile_name == profile.name))
        if client is not None:
            # 1. Pinned terms from profile
            if profile.pinned_terms:
                pinned_rows = session.scalars(
                    select(CatalogueItem).where(
                        CatalogueItem.client_id == client.id,
                        CatalogueItem.english_name.in_(profile.pinned_terms),
                    )
                ).all()
                for item in pinned_rows:
                    if item.english_name not in seen and len(lines) < limit:
                        seen.add(item.english_name)
                        lines.append(f"{item.english_name} | {item.tamil_name} | {item.tanglish_name}")

            # 2. Most frequently confirmed items in previous orders
            freq_stmt = (
                select(CatalogueItem, func.count(OrderItem.id).label("cnt"))
                .join(OrderItem, OrderItem.catalogue_item_id == CatalogueItem.id)
                .join(Order, Order.id == OrderItem.order_id)
                .where(
                    CatalogueItem.client_id == client.id,
                    Order.status == "confirmed",
                )
                .group_by(CatalogueItem.id)
                .order_by(func.count(OrderItem.id).desc())
                .limit(limit)
            )
            for item, _cnt in session.execute(freq_stmt).all():
                if item.english_name not in seen and len(lines) < limit:
                    seen.add(item.english_name)
                    lines.append(f"{item.english_name} | {item.tamil_name} | {item.tanglish_name}")

    # Fallback: include pinned_terms as plain entries if DB wasn't queried
    for term in profile.pinned_terms:
        if term not in seen and len(lines) < limit:
            seen.add(term)
            lines.append(f"{term} | | ")

    return lines[:limit]


def build_extraction_prompt(
    profile: ProjectProfile,
    glossary_lines: list[str] | None = None,
    output_language: str | None = None,
) -> str:
    """Build the strict, token-compact extraction prompt from the profile."""
    lang = output_language or profile.default_output_language
    lang_label = {"en": "English", "ta": "Tamil", "both": "English and Tamil"}.get(lang, lang)
    glossary_block = "\n".join(glossary_lines) if glossary_lines else "(none)"
    examples_block = "\n".join(f"- {ex}" for ex in profile.examples[:3]) if profile.examples else "(none)"

    return (
        f"You read photos of handwritten order lists for a {profile.name} business in Tamil Nadu. "
        "Text may be Tamil, English, Tanglish (Tamil in English letters) or mixed.\n"
        "TASK: Transcribe EVERY written line, in reading order (left column top to bottom, then right column), "
        "and extract one item per line.\n"
        "HARD RULES\n"
        "1. Extract every item in reading order. If a line has multiple comma-separated items "
        "(e.g. 'ring 10, tumbler 10'), output each item separately. If an item wraps onto the next line "
        "(e.g. 'thanga valaiyal' followed by '4, silver ring 10'), attach '4' to 'thanga valaiyal' and "
        "extract 'silver ring 10' as the next item. If a quantity with an arrow/dash appears below an item "
        "(e.g. 'வளையல் கம்மல்' followed by '-> 10.' or 'L> 10'), attach 10 to the item above it and never "
        "output the arrow line as its own item. Never merge duplicate products; that is done later by code.\n"
        "2. Never invent. If a value is not written, return null. Never copy quantity into price or the reverse.\n"
        "3. When a line has `<item> - <qty> - <price>` (e.g. `kodi chain - 30 - 2000`), put `30` in `quantity` "
        "and `2000` in `unit_price`. When a line has `<item> - <qty>` (e.g. `kodi chain - 30`), put `30` in `quantity`. "
        "Only use `bare_number` if you truly cannot tell whether a single number is quantity or weight.\n"
        "4. Keep `raw_line_text` exactly as written (original script). Keep brand, size and grade as written.\n"
        f"5. Translate `product_name` to {lang_label} using the glossary; if no glossary match, "
        "translate literally and set confidence lower.\n"
        "6. If a character is unclear, give your best reading, set needs_review=true, "
        "and write the alternative in `alt_reading`.\n"
        "7. confidence is 0..1 and must be LOW (below 0.6) for any unclear or guessed line. Never output 1.0.\n"
        "8. Output `lines_detected` = the number of written lines you see on this image/strip.\n"
        "9. Return JSON only, matching the schema.\n"
        f"GLOSSARY (english | tamil | tanglish):\n{glossary_block}\n"
        f"EXAMPLES:\n{examples_block}"
    )


def build_repair_prompt(
    profile: ProjectProfile,
    raw_line_text: str,
    top_candidates: list[dict[str, str]],
    past_corrections: list[dict[str, str]] | None = None,
) -> str:
    """Build a grounded crop re-read prompt with top-5 catalogue candidates and past corrections."""
    cand_lines = "\n".join(
        f"- id={c.get('id')} | {c.get('english_name', '')} | {c.get('tamil_name', '')} | {c.get('tanglish_name', '')}"
        for c in top_candidates[:5]
    ) or "(none)"
    corr_lines = ""
    if past_corrections:
        corr_lines = "\nPAST OPERATOR CORRECTIONS:\n" + "\n".join(
            f"- '{c['raw_text']}' -> '{c['right_value']}'" for c in past_corrections[:3]
        )

    return (
        f"Re-read this cropped handwritten {profile.name} order line carefully.\n"
        f"Previous reading: {raw_line_text}\n"
        "Choose the best matching product from these real catalogue entries if applicable, "
        "or transcribe literally if none match:\n"
        f"{cand_lines}{corr_lines}\n"
        "Return JSON matching the schema with lines_detected=1."
    )


def build_constrained_verify_prompt(items_with_candidates: list[dict]) -> str:
    """Build ONE batched prompt for the cheap model to pick among supplied candidate IDs or 'none'."""
    blocks: list[str] = []
    for entry in items_with_candidates:
        cands = "\n".join(
            f"    - id={c['id']}: {c['english_name']} | {c['tamil_name']} | {c['tanglish_name']}"
            for c in entry["candidates"]
        )
        blocks.append(
            f"Line {entry['line_key']}: raw='{entry['raw_line_text']}', reading='{entry['reading']}'\n"
            f"  Candidates:\n{cands}"
        )
    return (
        "For each line below, choose the matching candidate `chosen_id` ONLY from the supplied candidate IDs, "
        "or return 'none' if none match. Never invent a new name.\n\n"
        + "\n".join(blocks)
    )


def get_bills_prompt_version() -> str:
    return get_settings().bills_prompt_version


def build_bill_extraction_prompt(profile: ProjectProfile) -> str:
    """Build the SMJ Bills / Supplier Estimates / On-Approval Vouchers extraction prompt."""
    return (
        f"You are a meticulous data-entry clerk reading PHOTOS of silver-jewellery supplier bills, estimates and\n"
        f"on-approval vouchers for {profile.client_display_name}. The page may be printed or handwritten, English\n"
        "with occasional Tamil/other-script handwriting, photographed at an angle, possibly rotated. Reading accuracy\n"
        "of WEIGHTS, MONEY and PIECES matters far more than item descriptions.\n\n"
        "OUTPUT: JSON only, exactly matching the schema. Output nothing else.\n\n"
        "STEP 1 — DOCUMENT HEADER (once per page)\n"
        "Read the top and bottom of the page: supplier/issuer name (printed company title, header, footer brand or logo text; e.g. Rajesh Silver Pvt Ltd, Kovai Silver, Shree, AS; if only a logo, give what is legible, else null), document type (estimate_slip|bill|on_approval|estimate|issue_voucher|sales_estimate),\n"
        "document / bill / voucher / estimate number, date (dd/mm/yyyy in date_raw and best ISO in doc_date), and the CUSTOMER\n"
        'or PARTY: any of "Customer Name", "Party Name", "To", "Name", "M/S" (never put the customer/firm like S M J JEWELLERS into supplier_name when labeled Customer/Party/Firm/To), plus firm name, city and mobile number if\n'
        'shown. Copy names and numbers exactly as printed (do not translate, expand or "correct" spellings). If a field is\n'
        "not on the page return null. Also return silver rate / BHAV if printed, with its unit (per_g or per_kg).\n\n"
        "STEP 2 — COLUMN MAP\n"
        "Read EVERY printed column heading on the page and map each to a schema field (do NOT skip any column):\n"
        "  item: Description | Item Name | Particulars | Item          code: Code | BCode\n"
        "  pieces: Pcs | Pcs. | Number of Items | Qty (only when the row is a count)\n"
        "  weights: Gross | Gr. Wt. | Grows Weight -> gross_wt ; T.Less | Less Wt | Bag Wt -> less_wt ; Wt C -> wt_c ; NWet | Net Wt | Nett. Wt. | Weight -> net_wt\n"
        '  purity: Tunch | Touch | P -> touch_pct ; Wstg or the small number before "Hishob" -> wastage_pct ; Hishob | "a + b = c" -> effective_touch_pct\n'
        "  fine: Pure | Fine\n"
        "  labour rate: @LRate | Rate/gm | Making Charge per gm/pc -> labour_rate + labour_basis\n"
        "  labour money (separate column after Fine/Rate): Labour | MC | Making Charge (rupee total) -> labour_amount\n"
        "  metal rate & money: Rate | @ -> metal_rate ; Amount | Rupees -> amount\n"
        '  audit: Remark -> remark ; Bag Wt expr (e.g. "1X12") -> bag_wt_expr ; US (the rightmost code/number column) -> us_code\n'
        "CRITICAL: NEVER leave a printed numeric column null if a number is printed in that column! Populate EVERY printed column in its JSON field (gross_wt, less_wt, wt_c, net_wt, wastage_pct, effective_touch_pct, touch_pct, fine_wt, labour_rate, labour_basis, labour_amount, amount, us_code), not just in raw_row_text. Only return null if the column heading does not exist or the cell is blank.\n\n"
        "STEP 3 — ROWS\n"
        "Extract EVERY printed row, top to bottom, one JSON row per printed row, even if two rows have identical names\n"
        "(identical names with different weights are different rows — never merge or skip). If an item name wraps over two\n"
        'lines inside one row, join the lines with " / ". Ignore ticks, circles, strike-throughs and stamps for the data\n'
        'fields but write what you see in `annotations` (e.g. "circled 9 beside name", "tick", "RECEIVED stamp").\n'
        "If a handwritten number is written over / into a printed numeric cell, return the number you can read, set\n"
        "has_handwritten_overwrite=true and needs_review=true.\n\n"
        "STEP 4 — NUMBER RULES (critical)\n"
        "1. Copy printed values exactly. NEVER calculate, estimate or correct a value; NEVER fill a blank from other\n"
        "   columns. If gross - less does not equal net on the paper, still return the printed numbers.\n"
        '2. Remove thousands separators ("1,318" -> 1318). Weights are grams unless the heading says kg.\n'
        '3. In HANDWRITTEN weight cells a slash between digits is the decimal point ("95/675" = 95.675, "1344/480" = 1344.480).\n'
        '   A slash inside an item name (e.g. "G.R. 9/12 stone") is text.\n'
        '4. A touch written as "63.88 + 8.00 = 71.88" -> touch_pct 63.88, wastage_pct 8.00, effective_touch_pct 71.88.\n'
        '   Where Hishob shows "12.50 | 76.50 | 64.00" for [wastage | effective | touch], map in that order; effective = touch + wastage.\n'
        '5. A rate cell such as "5.00 PCS", "11.50 GM" or "600 KG" -> labour_rate (number) + labour_basis (per_pc | per_g | per_kg).\n'
        '6. If one "Qty" column mixes pieces and grams without a unit, decide per row: whole numbers that add up to the\n'
        '   footer "TOTAL PCS" are pieces (unit "pcs"); decimal quantities with 3 decimals that add up to the footer\n'
        "   total weight are grams (unit \"g\"). State the unit per row.\n"
        "7. Pieces (Pcs): Read ONLY inside the Pcs column (ignore circled numbers in the Item Name column!). If a printed 0 inside the Pcs column has a handwritten number written directly ABOVE, BELOW, or OVER that 0 (e.g. 14 above 0, or 57 below 0 — especially check the last/bottom row!), extract that handwritten replacement number (14 or 57), set has_handwritten_overwrite=true and needs_review=true, and note it in annotations. Only return 0 if 0 is printed with NO handwritten number above/below/over it. Blank -> null.\n"
        "8. Unreadable or doubtful digit: give your best reading, lower confidence (<0.6), needs_review=true, and put the\n"
        "   other candidate in alt_reading. Confidence is 0..0.99 and must never be 1.0.\n\n"
        "STEP 5 — TOTALS\n"
        "If a totals / footer block is visible (total row, closing balance, old balance, bhav, cash, GST, discount,\n"
        'net amount, total pcs, total kg), read it into `totals` exactly as printed. If it is not on this page, return null\n'
        'for totals and set page_no / page_count if the page says "Page 1 of 3" or you can infer it.\n\n'
        "STEP 6 — SELF-CHECK BEFORE ANSWERING\n"
        "Count the printed rows and return rows_detected. Make sure len(rows) == rows_detected. Do not add summary rows\n"
        "(Total, Balance, S.Silver Bhav) to the rows list.\n"
        "Return JSON only."
    )
