"""Tests for Phase 4: NLP, RAG retrieval, leave-one-out, learning loop, and cross-image merger."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.db import build_engine
from backend.app.models import Base, CatalogueAlias, CatalogueItem, Client
from backend.app.seed import seed_all
from extraction_core.matcher import apply_catalogue_matching
from extraction_core.merger import SourceLineRef, merge_order_lines
from extraction_core.nlp import convert_unit_value, detect_language, normalize_purity
from extraction_core.profile import load_profile
from extraction_core.retrieval import CatalogueRetriever, approve_learned_alias
from extraction_core.schemas import ExtractedLineSchema


@pytest.fixture()
def smj_db(tmp_path: Path):
    engine = build_engine(f"sqlite:///{tmp_path / 'rag.db'}")
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        seed_all(session)
        client = session.scalar(select(Client).where(Client.profile_name == "jewellery"))
        yield session, client.id
    engine.dispose()


def test_language_detection_and_purity():
    profile = load_profile("jewellery")
    assert detect_language("Gold Ring 2 pcs") == "en"
    assert detect_language("தங்க மோதிரம்") == "ta"
    assert detect_language("thanga mothiram 2") == "tanglish"
    assert detect_language("Gold மோதிரம்") == "mixed"
    assert normalize_purity("916", profile) == "22K"
    assert normalize_purity("இருபத்தி ரெண்டு", profile) == "22K"


def test_three_spellings_resolve_to_same_item(smj_db):
    session, client_id = smj_db
    profile = load_profile("jewellery")
    retriever = CatalogueRetriever(session=session, client_id=client_id, profile=profile)

    for variant in ["kolusu", "golusu", "\u0bc6\u0b95\u0bbeலுசு"]:
        outcome, _cands = retriever.retrieve_candidates(variant)
        assert outcome.catalogue_item_id is not None
        assert outcome.english_name == "Anklet"


def test_silver_anklet_never_loses_qualifier(smj_db):
    session, client_id = smj_db
    profile = load_profile("jewellery")
    lines = [
        ExtractedLineSchema(line_no=1, raw_line_text="Silver Anklet 2 pair", product_name="Silver Anklet", quantity=2, unit="pair")
    ]
    matched = apply_catalogue_matching(lines, session=session, client_id=client_id, profile=profile)
    assert len(matched) == 1
    assert matched[0].line.qualifier == "Silver"
    assert matched[0].line.name_en == "Silver Anklet"
    assert matched[0].line.name_en != "Anklet"


def test_leave_one_out_retrieval_smj(smj_db):
    session, client_id = smj_db
    profile = load_profile("jewellery")
    retriever = CatalogueRetriever(session=session, client_id=client_id, profile=profile)

    # Hide one alias ("mothiram") from exact_map and aliases, verify Gold Ring is still in top-3
    target_alias = "mothiram"
    retriever.exact_map.pop(target_alias, None)
    retriever.aliases = [a for a in retriever.aliases if a.alias_key != target_alias]

    _outcome, cands = retriever.retrieve_candidates(target_alias, top_k=3)
    top3_names = [c.english_name for c in cands[:3]]
    assert "Gold Ring" in top3_names


def test_learning_loop_requires_approval(smj_db):
    session, client_id = smj_db
    anklet = session.scalar(
        select(CatalogueItem).where(CatalogueItem.client_id == client_id, CatalogueItem.name_key == "anklet")
    )
    alias = approve_learned_alias(session, catalogue_item_id=anklet.id, alias_text="kaal kolusu special")
    assert alias.kind == "learned"
    assert alias.source == "operator"
    assert alias.verified is True


def _make_generic_profile():
    from extraction_core.profile import FieldSpec, ProjectProfile

    return ProjectProfile(
        name="generic_test",
        client_display_name="Generic Test",
        default_output_language="en",
        fields=[
            FieldSpec(key="product_name", label="Product Name", type="text", required=True),
            FieldSpec(key="brand", label="Brand", type="text"),
            FieldSpec(key="size_spec", label="Size", type="text"),
            FieldSpec(key="grade", label="Grade", type="text"),
            FieldSpec(key="unit", label="Unit", type="enum", values=["pcs", "kg", "g"]),
            FieldSpec(key="quantity", label="Qty", type="number"),
            FieldSpec(key="unit_price", label="Unit Price", type="number"),
        ],
        merge_key=["product_name", "brand", "size_spec", "grade", "unit", "unit_price"],
    )


def test_merger_same_product_different_price_stays_separate():
    profile = _make_generic_profile()
    s1 = SourceLineRef(
        extracted_line_id=1,
        image_id=1,
        image_name="img1.jpg",
        line_no=1,
        line=ExtractedLineSchema(line_no=1, raw_line_text="Hex Bolt 10 pcs @ 12", product_name="Hex Bolt", unit="pcs", quantity=10, unit_price=12.0),
    )
    s2 = SourceLineRef(
        extracted_line_id=2,
        image_id=2,
        image_name="img2.jpg",
        line_no=1,
        line=ExtractedLineSchema(line_no=1, raw_line_text="Hex Bolt 5 pcs @ 15", product_name="Hex Bolt", unit="pcs", quantity=5, unit_price=15.0),
    )
    merged, _sugg = merge_order_lines([s1, s2], profile)
    assert len(merged) == 2
    assert merged[0].group_id is not None
    assert merged[0].group_id == merged[1].group_id


def test_merger_same_product_same_price_three_images_sums():
    profile = _make_generic_profile()
    sources = [
        SourceLineRef(
            extracted_line_id=i,
            image_id=i,
            image_name=f"img{i}.jpg",
            line_no=1,
            line=ExtractedLineSchema(
                line_no=1,
                raw_line_text=f"Hex Bolt {i*2} pcs @ 12",
                product_name="Hex Bolt",
                brand="TVS",
                size_spec="10mm",
                grade="SS",
                unit="pcs",
                quantity=float(i * 2),
                unit_price=12.0,
            ),
        )
        for i in (1, 2, 3)
    ]
    merged, _ = merge_order_lines(sources, profile)
    assert len(merged) == 1
    assert merged[0].merged_from == 3
    assert merged[0].line.quantity == 12.0
    assert merged[0].line.amount == 144.0


def test_merger_null_vs_value_creates_suggestion():
    profile = _make_generic_profile()
    s1 = SourceLineRef(
        extracted_line_id=1,
        image_id=1,
        image_name="img1.jpg",
        line_no=1,
        line=ExtractedLineSchema(line_no=1, raw_line_text="Hex Bolt 10 pcs", product_name="Hex Bolt", unit="pcs", quantity=10, unit_price=None),
    )
    s2 = SourceLineRef(
        extracted_line_id=2,
        image_id=2,
        image_name="img2.jpg",
        line_no=1,
        line=ExtractedLineSchema(line_no=1, raw_line_text="Hex Bolt 5 pcs @ 12", product_name="Hex Bolt", unit="pcs", quantity=5, unit_price=12.0),
    )
    merged, suggestions = merge_order_lines([s1, s2], profile)
    assert len(merged) == 2
    assert len(suggestions) == 1
    assert suggestions[0]["type"] == "possible_duplicate"


def test_merger_unit_conversion_1_2kg_plus_300g():
    profile = _make_generic_profile()
    s1 = SourceLineRef(
        extracted_line_id=1,
        image_id=1,
        image_name="img1.jpg",
        line_no=1,
        line=ExtractedLineSchema(line_no=1, raw_line_text="Wire 1.2 kg", product_name="Electrical Wire", unit="kg", quantity=1.2, unit_price=500.0),
    )
    s2 = SourceLineRef(
        extracted_line_id=2,
        image_id=2,
        image_name="img2.jpg",
        line_no=1,
        line=ExtractedLineSchema(line_no=1, raw_line_text="Wire 300 g", product_name="Electrical Wire", unit="g", quantity=300.0, unit_price=500.0),
    )
    merged, _ = merge_order_lines([s1, s2], profile)
    assert len(merged) == 1
    assert merged[0].line.unit == "kg"
    assert merged[0].line.quantity == pytest.approx(1.5, rel=1e-4)
    val, unit = convert_unit_value(300, "g", "kg")
    assert val == pytest.approx(0.3) and unit == "kg"


def test_new_aliases_kumkum_box_and_ladies_silver_anklets(smj_db):
    session, client_id = smj_db
    profile = load_profile("jewellery")
    retriever = CatalogueRetriever(session=session, client_id=client_id, profile=profile)

    for alias in ["silver kumkum box", "kumkum box", "kunkum box"]:
        outcome, _ = retriever.retrieve_candidates(alias)
        assert outcome.catalogue_item_id is not None
        assert outcome.english_name == "Silver Bowl"
        assert outcome.category == "Silverware"

    outcome, _ = retriever.retrieve_candidates("ladies silver anklets")
    assert outcome.catalogue_item_id is not None
    assert outcome.english_name == "Anklet"
    assert outcome.category == "Anklet"
