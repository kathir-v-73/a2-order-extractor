"""Idempotent database seeding for clients, SMJ catalogue (112 items), extra aliases, and hardware."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import CatalogueAlias, CatalogueItem, Client
from extraction_core.nlp import normalize_alias_key, normalize_tamil

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
SEED_DIR = ROOT_DIR / "seed"


def _detect_script(text: str) -> str:
    for ch in text:
        if "\u0b80" <= ch <= "\u0bff":
            return "tamil"
    return "latin"


def _upsert_client(session: Session, name: str, profile_name: str) -> Client:
    client = session.scalar(select(Client).where(Client.profile_name == profile_name))
    if client is None:
        client = Client(name=name, profile_name=profile_name)
        session.add(client)
        session.flush()
    return client


def _ensure_alias(
    session: Session,
    item_id: int,
    alias_text: str,
    kind: str,
    source: str,
    verified: bool,
) -> None:
    cleaned = normalize_tamil(alias_text)
    key = normalize_alias_key(cleaned)
    if not key:
        return
    existing = session.scalar(
        select(CatalogueAlias).where(
            CatalogueAlias.catalogue_item_id == item_id,
            CatalogueAlias.alias_key == key,
        )
    )
    if existing is None:
        session.add(
            CatalogueAlias(
                catalogue_item_id=item_id,
                alias_text=cleaned,
                alias_key=key,
                script=_detect_script(cleaned),
                kind=kind,
                source=source,
                verified=verified,
            )
        )
        session.flush()


def _upsert_catalogue_item(
    session: Session,
    client_id: int,
    english_name: str,
    tamil_name: str,
    tanglish_names: str,
    category: str,
    synonyms: str,
    source: str = "seed",
    verified: bool = True,
) -> CatalogueItem:
    eng_clean = normalize_tamil(english_name)
    name_key = normalize_alias_key(eng_clean)
    tanglish_list = [t.strip() for t in tanglish_names.split(",") if t.strip()]
    primary_tanglish = tanglish_list[0] if tanglish_list else ""

    item = session.scalar(
        select(CatalogueItem).where(
            CatalogueItem.client_id == client_id,
            CatalogueItem.name_key == name_key,
        )
    )
    if item is None:
        item = CatalogueItem(
            client_id=client_id,
            english_name=eng_clean,
            name_key=name_key,
            tamil_name=normalize_tamil(tamil_name),
            tanglish_name=primary_tanglish,
            category=category.strip(),
            active=True,
            verified=verified,
            source=source,
        )
        session.add(item)
        session.flush()
    elif source == "seed" and tamil_name.strip():
        clean_ta = normalize_tamil(tamil_name)
        if item.tamil_name != clean_ta:
            item.tamil_name = clean_ta
            session.flush()

    _ensure_alias(session, item.id, eng_clean, kind="english", source=source, verified=verified)
    if tamil_name.strip():
        _ensure_alias(session, item.id, tamil_name, kind="tamil", source=source, verified=verified)
    for t in tanglish_list:
        _ensure_alias(session, item.id, t, kind="tanglish", source=source, verified=verified)
    for s in [x.strip() for x in synonyms.split(",") if x.strip()]:
        _ensure_alias(session, item.id, s, kind="synonym", source=source, verified=verified)

    return item


def seed_smj_catalogue(session: Session, seed_dir: Path = SEED_DIR) -> tuple[int, int]:
    """Idempotently seed SMJ Jewellery client, 112 catalogue items, and extra aliases."""
    json_path = seed_dir / "smj_catalogue.json"
    if not json_path.exists():
        raise FileNotFoundError(f"Missing {json_path}. Run seed/convert_smj_dataset.py first.")

    client = _upsert_client(session, name="SMJ Jewellery", profile_name="jewellery")
    records = json.loads(json_path.read_text(encoding="utf-8"))

    item_count = 0
    for rec in records:
        _upsert_catalogue_item(
            session=session,
            client_id=client.id,
            english_name=rec["english_name"],
            tamil_name=rec.get("tamil_name", ""),
            tanglish_names=rec.get("tanglish_names", ""),
            category=rec.get("category", ""),
            synonyms=rec.get("synonyms", ""),
            source="seed",
            verified=True,
        )
        item_count += 1

    extra_path = seed_dir / "smj_extra_aliases.csv"
    extra_count = 0
    if extra_path.exists():
        with extra_path.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                eng_name = row["english_name"].strip()
                item = session.scalar(
                    select(CatalogueItem).where(
                        CatalogueItem.client_id == client.id,
                        CatalogueItem.name_key == normalize_alias_key(eng_name),
                    )
                )
                if item is None:
                    item = _upsert_catalogue_item(
                        session=session,
                        client_id=client.id,
                        english_name=eng_name,
                        tamil_name=row.get("tamil_name", ""),
                        tanglish_names="",
                        category=row.get("category", ""),
                        synonyms="",
                        source="seed",
                        verified=False,
                    )
                _ensure_alias(
                    session=session,
                    item_id=item.id,
                    alias_text=row["alias_text"],
                    kind=row.get("kind", "tanglish").strip() or "tanglish",
                    source="seed",
                    verified=row.get("verified", "false").strip().lower() == "true",
                )
                extra_count += 1

    session.commit()
    return item_count, extra_count


def seed_hardware_catalogue(session: Session, seed_dir: Path = SEED_DIR) -> int:
    """Idempotently seed A2 Hardware Supply client and catalogue items."""
    csv_path = seed_dir / "hardware_catalogue.csv"
    client = _upsert_client(session, name="A2 Hardware Supply", profile_name="hardware")
    if not csv_path.exists():
        session.commit()
        return 0

    count = 0
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            _upsert_catalogue_item(
                session=session,
                client_id=client.id,
                english_name=row["english_name"],
                tamil_name=row.get("tamil_name", ""),
                tanglish_names=row.get("tanglish_names", ""),
                category=row.get("category", ""),
                synonyms=row.get("synonyms", ""),
                source="seed",
                verified=True,
            )
            count += 1

    session.commit()
    return count


def seed_all(session: Session, seed_dir: Path = SEED_DIR) -> dict[str, int]:
    """Run all idempotent seeders."""
    smj_items, smj_extra = seed_smj_catalogue(session, seed_dir=seed_dir)
    hw_items = seed_hardware_catalogue(session, seed_dir=seed_dir)
    return {
        "smj_items": smj_items,
        "smj_extra_aliases": smj_extra,
        "hardware_items": hw_items,
    }
