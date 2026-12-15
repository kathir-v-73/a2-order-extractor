"""Tests for database schema, constraints, cascade delete, Tamil round-trip, and idempotent seeding."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.db import build_engine
from backend.app.models import (
    Base,
    CatalogueAlias,
    CatalogueItem,
    Client,
    Job,
    JobImage,
    Order,
)
from backend.app.seed import seed_all
from seed.convert_smj_dataset import convert_dataset


@pytest.fixture()
def db_session(tmp_path: Path):
    url = os.environ.get("MYSQL_TEST_URL") or f"sqlite:///{tmp_path / 'test.db'}"
    engine = build_engine(url)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def test_convert_and_idempotent_seeding(db_session: Session, tmp_path: Path):
    items = convert_dataset()
    assert len(items) == 112

    summary1 = seed_all(db_session)
    assert summary1["smj_items"] == 112
    assert summary1["hardware_items"] > 0

    smj_client = db_session.scalar(select(Client).where(Client.profile_name == "jewellery"))
    assert smj_client is not None

    count_1 = db_session.scalar(
        select(func.count()).select_from(CatalogueItem).where(CatalogueItem.client_id == smj_client.id)
    )
    aliases_1 = db_session.scalar(select(func.count()).select_from(CatalogueAlias))

    # Second run must be completely idempotent
    seed_all(db_session)
    count_2 = db_session.scalar(
        select(func.count()).select_from(CatalogueItem).where(CatalogueItem.client_id == smj_client.id)
    )
    aliases_2 = db_session.scalar(select(func.count()).select_from(CatalogueAlias))

    assert count_1 == count_2
    assert aliases_1 == aliases_2

    # Net-new extra aliases must be present and marked verified=False
    unverified = db_session.scalars(
        select(CatalogueAlias).where(CatalogueAlias.verified.is_(False))
    ).all()
    assert len(unverified) >= 5
    unverified_keys = {a.alias_key for a in unverified}
    assert "pavadai chain" in unverified_keys
    assert "kadi chain" in unverified_keys
    assert "kodi kammal" in unverified_keys


def test_tamil_text_roundtrip(db_session: Session):
    seed_all(db_session)
    smj_client = db_session.scalar(select(Client).where(Client.profile_name == "jewellery"))
    anklet = db_session.scalar(
        select(CatalogueItem).where(
            CatalogueItem.client_id == smj_client.id,
            CatalogueItem.name_key == "anklet",
        )
    )
    assert anklet is not None
    assert anklet.tamil_name == "கொலுசு"


def test_unique_order_number_constraint(db_session: Session):
    seed_all(db_session)
    client = db_session.scalar(select(Client).where(Client.profile_name == "jewellery"))
    job = Job(
        id="job-1",
        client_id=client.id,
        profile_name="jewellery",
        profile_hash="abc",
        prompt_version="v1",
    )
    db_session.add(job)
    db_session.flush()

    db_session.add(Order(job_id="job-1", order_number="SMJ-20261209-001"))
    db_session.flush()

    db_session.add(Order(job_id="job-1", order_number="SMJ-20261209-001"))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_cascade_delete_job_removes_images(db_session: Session):
    seed_all(db_session)
    client = db_session.scalar(select(Client).where(Client.profile_name == "jewellery"))
    job = Job(
        id="job-cascade",
        client_id=client.id,
        profile_name="jewellery",
        profile_hash="abc",
        prompt_version="v1",
    )
    db_session.add(job)
    db_session.flush()
    db_session.add(
        JobImage(
            job_id="job-cascade",
            original_name="slip.jpg",
            image_hash="deadbeef",
            stored_path="uploads/slip.jpg",
        )
    )
    db_session.commit()

    db_session.delete(job)
    db_session.commit()

    remaining = db_session.scalar(select(func.count()).select_from(JobImage).where(JobImage.job_id == "job-cascade"))
    assert remaining == 0
