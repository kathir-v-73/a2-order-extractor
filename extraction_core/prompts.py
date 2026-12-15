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
