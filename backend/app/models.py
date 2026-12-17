"""SQLAlchemy 2 ORM models for MySQL 8 (utf8mb4, utf8mb4_unicode_ci) and SQLite tests."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import LONGBLOB, LONGTEXT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    """Return timezone-naive UTC datetime for portable SQLAlchemy storage."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Use LONGTEXT/LONGBLOB on MySQL, falling back to Text/LargeBinary on SQLite
LONG_TEXT_TYPE = Text().with_variant(LONGTEXT(), "mysql")
LONG_BLOB_TYPE = LargeBinary().with_variant(LONGBLOB(), "mysql")

MYSQL_TABLE_ARGS = {
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


class Base(DeclarativeBase):
    """Declarative base with MySQL utf8mb4 defaults."""


class Client(Base):
    __tablename__ = "clients"
    __table_args__ = (
        UniqueConstraint("profile_name", name="uq_clients_profile_name"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    profile_name: Mapped[str] = mapped_column(String(100), nullable=False)
    logo_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (
        Index("ix_customers_client_id", "client_id"),
        Index("ix_customers_name", "name"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_client_id", "client_id"),
        Index("ix_jobs_status", "status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    profile_name: Mapped[str] = mapped_column(String(100), nullable=False)
    profile_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    output_language: Mapped[str] = mapped_column(String(10), default="both", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    progress_percent: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    image_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_cost: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cache_hits: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    repairs_made: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    images: Mapped[list["JobImage"]] = relationship(back_populates="job", cascade="all, delete-orphan")


class JobImage(Base):
    __tablename__ = "job_images"
    __table_args__ = (
        Index("ix_job_images_job_id", "job_id"),
        Index("ix_job_images_image_hash", "image_hash"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    original_name: Mapped[str] = mapped_column(String(255), nullable=False)
    image_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    stored_path: Mapped[str] = mapped_column(String(500), nullable=False)
    before_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    after_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chunk_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    lines_detected: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    from_cache: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    job: Mapped["Job"] = relationship(back_populates="images")


class CatalogueItem(Base):
    __tablename__ = "catalogue_items"
    __table_args__ = (
        UniqueConstraint("client_id", "name_key", name="uq_catalogue_items_client_name_key"),
        Index("ix_catalogue_items_client_id", "client_id"),
        Index("ix_catalogue_items_category", "category"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), nullable=False)
    english_name: Mapped[str] = mapped_column(String(255), nullable=False)
    name_key: Mapped[str] = mapped_column(String(255), nullable=False)
    tamil_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    tanglish_name: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    category: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    verified: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="seed", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    aliases: Mapped[list["CatalogueAlias"]] = relationship(back_populates="item", cascade="all, delete-orphan")


class CatalogueAlias(Base):
    __tablename__ = "catalogue_aliases"
    __table_args__ = (
        UniqueConstraint("catalogue_item_id", "alias_key", name="uq_catalogue_aliases_item_alias_key"),
        Index("ix_catalogue_aliases_item_id", "catalogue_item_id"),
        Index("ix_catalogue_aliases_alias_key", "alias_key"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    catalogue_item_id: Mapped[int] = mapped_column(ForeignKey("catalogue_items.id", ondelete="CASCADE"), nullable=False)
    alias_text: Mapped[str] = mapped_column(String(255), nullable=False)
    alias_key: Mapped[str] = mapped_column(String(255), nullable=False)
    script: Mapped[str] = mapped_column(String(16), default="latin", nullable=False)
    kind: Mapped[str] = mapped_column(String(32), default="english", nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="seed", nullable=False)
    verified: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    item: Mapped["CatalogueItem"] = relationship(back_populates="aliases")


class CatalogueEmbedding(Base):
    __tablename__ = "catalogue_embeddings"
    __table_args__ = (
        UniqueConstraint("alias_id", "model", name="uq_catalogue_embeddings_alias_model"),
        Index("ix_catalogue_embeddings_alias_id", "alias_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    alias_id: Mapped[int] = mapped_column(ForeignKey("catalogue_aliases.id", ondelete="CASCADE"), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    dims: Mapped[int] = mapped_column(Integer, nullable=False)
    vector: Mapped[bytes] = mapped_column(LONG_BLOB_TYPE, nullable=False)
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class QueryEmbeddingCache(Base):
    __tablename__ = "query_embedding_cache"
    __table_args__ = (
        UniqueConstraint("text_hash", "model", name="uq_query_embedding_cache_hash_model"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    vector: Mapped[bytes] = mapped_column(LONG_BLOB_TYPE, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class ExtractedLine(Base):
    __tablename__ = "extracted_lines"
    __table_args__ = (
        Index("ix_extracted_lines_job_id", "job_id"),
        Index("ix_extracted_lines_image_id", "image_id"),
        Index("ix_extracted_lines_catalogue_item_id", "catalogue_item_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    image_id: Mapped[int] = mapped_column(ForeignKey("job_images.id", ondelete="CASCADE"), nullable=False)
    chunk_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_line_text: Mapped[str] = mapped_column(Text, nullable=False)
    name_en: Mapped[str | None] = mapped_column(String(255), nullable=True)
    name_ta: Mapped[str | None] = mapped_column(String(255), nullable=True)
    name_tanglish: Mapped[str | None] = mapped_column(String(255), nullable=True)
    original_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    qualifier: Mapped[str | None] = mapped_column(String(100), nullable=True)
    category: Mapped[str | None] = mapped_column(String(100), nullable=True)
    brand: Mapped[str | None] = mapped_column(String(100), nullable=True)
    size_spec: Mapped[str | None] = mapped_column(String(100), nullable=True)
    grade: Mapped[str | None] = mapped_column(String(100), nullable=True)
    purity: Mapped[str | None] = mapped_column(String(50), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    quantity: Mapped[float | None] = mapped_column(Float, nullable=True)
    individual_weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    bare_number: Mapped[float | None] = mapped_column(Float, nullable=True)
    catalogue_item_id: Mapped[int | None] = mapped_column(ForeignKey("catalogue_items.id", ondelete="SET NULL"), nullable=True)
    match_method: Mapped[str] = mapped_column(String(32), default="none", nullable=False)
    match_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    suggested_catalogue_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("catalogue_items.id", ondelete="SET NULL"), nullable=True
    )
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    review_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    alt_reading: Mapped[str | None] = mapped_column(String(255), nullable=True)
    edited_by_user: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("order_number", name="uq_orders_order_number"),
        Index("ix_orders_job_id", "job_id"),
        Index("ix_orders_customer_id", "customer_id"),
        Index("ix_orders_status", "status"),
        Index("ix_orders_order_number", "order_number"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    order_number: Mapped[str] = mapped_column(String(64), nullable=False)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id", ondelete="SET NULL"), nullable=True)
    customer_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    order_date: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    language: Mapped[str] = mapped_column(String(10), default="both", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)
    bare_number_meaning: Mapped[str] = mapped_column(String(16), default="ask", nullable=False)
    overall_confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    items: Mapped[list["OrderItem"]] = relationship(back_populates="order", cascade="all, delete-orphan")


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        Index("ix_order_items_order_id", "order_id"),
        Index("ix_order_items_catalogue_item_id", "catalogue_item_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    row_order: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    raw_line_text: Mapped[str] = mapped_column(Text, nullable=False)
    name_en: Mapped[str | None] = mapped_column(String(255), nullable=True)
    name_ta: Mapped[str | None] = mapped_column(String(255), nullable=True)
    name_tanglish: Mapped[str | None] = mapped_column(String(255), nullable=True)
    original_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    qualifier: Mapped[str | None] = mapped_column(String(100), nullable=True)
    category: Mapped[str | None] = mapped_column(String(100), nullable=True)
    brand: Mapped[str | None] = mapped_column(String(100), nullable=True)
    size_spec: Mapped[str | None] = mapped_column(String(100), nullable=True)
    grade: Mapped[str | None] = mapped_column(String(100), nullable=True)
    purity: Mapped[str | None] = mapped_column(String(50), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    quantity: Mapped[float | None] = mapped_column(Float, nullable=True)
    individual_weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    bare_number: Mapped[float | None] = mapped_column(Float, nullable=True)
    catalogue_item_id: Mapped[int | None] = mapped_column(ForeignKey("catalogue_items.id", ondelete="SET NULL"), nullable=True)
    match_method: Mapped[str] = mapped_column(String(32), default="none", nullable=False)
    match_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    suggested_catalogue_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("catalogue_items.id", ondelete="SET NULL"), nullable=True
    )
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    review_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    alt_reading: Mapped[str | None] = mapped_column(String(255), nullable=True)
    edited_by_user: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    group_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    merged_from: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    order: Mapped["Order"] = relationship(back_populates="items")
    sources: Mapped[list["OrderItemSource"]] = relationship(back_populates="order_item", cascade="all, delete-orphan")


class OrderItemSource(Base):
    __tablename__ = "order_item_sources"
    __table_args__ = (
        Index("ix_order_item_sources_order_item_id", "order_item_id"),
        Index("ix_order_item_sources_extracted_line_id", "extracted_line_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_item_id: Mapped[int] = mapped_column(ForeignKey("order_items.id", ondelete="CASCADE"), nullable=False)
    extracted_line_id: Mapped[int] = mapped_column(ForeignKey("extracted_lines.id", ondelete="CASCADE"), nullable=False)
    image_id: Mapped[int] = mapped_column(ForeignKey("job_images.id", ondelete="CASCADE"), nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)

    order_item: Mapped["OrderItem"] = relationship(back_populates="sources")


class Correction(Base):
    __tablename__ = "corrections"
    __table_args__ = (
        Index("ix_corrections_order_item_id", "order_item_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_item_id: Mapped[int] = mapped_column(ForeignKey("order_items.id", ondelete="CASCADE"), nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    wrong_value: Mapped[str] = mapped_column(String(255), nullable=False)
    right_value: Mapped[str] = mapped_column(String(255), nullable=False)
    approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class ExtractionCache(Base):
    __tablename__ = "extraction_cache"
    __table_args__ = (
        UniqueConstraint(
            "image_hash",
            "profile_hash",
            "prompt_version",
            "model",
            "preprocess_opts_hash",
            name="uq_extraction_cache_key",
        ),
        Index("ix_extraction_cache_image_hash", "image_hash"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    image_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    profile_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    preprocess_opts_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    result_json: Mapped[str] = mapped_column(LONG_TEXT_TYPE, nullable=False)
    tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    last_used_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class UsageLog(Base):
    __tablename__ = "usage_log"
    __table_args__ = (
        Index("ix_usage_log_job_id", "job_id"),
        Index("ix_usage_log_image_hash", "image_hash"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    image_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    chunk_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    thinking_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="ok", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_order_id", "order_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), nullable=False)
    item_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    field: Mapped[str] = mapped_column(String(100), nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class BillDocument(Base):
    __tablename__ = "bill_documents"
    __table_args__ = (
        Index("ix_bill_documents_job_id", "job_id"),
        Index("ix_bill_documents_doc_no", "doc_no"),
        Index("ix_bill_documents_status", "status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    doc_uid: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    supplier_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    doc_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    doc_no: Mapped[str | None] = mapped_column(String(100), nullable=True)
    serial_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cust_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    doc_date: Mapped[str | None] = mapped_column(String(32), nullable=True)
    date_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    doc_time: Mapped[str | None] = mapped_column(String(32), nullable=True)
    party_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    firm_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    mobile: Mapped[str | None] = mapped_column(String(64), nullable=True)
    page_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    silver_rate: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    silver_rate_unit: Mapped[str | None] = mapped_column(String(16), nullable=True)
    rate_basis_note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_images_json: Mapped[str] = mapped_column(LONG_TEXT_TYPE, default="[]", nullable=False)
    duplicate_images_json: Mapped[str] = mapped_column(LONG_TEXT_TYPE, default="[]", nullable=False)
    annotations: Mapped[str | None] = mapped_column(Text, nullable=True)
    overall_confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    reconciliation_status: Mapped[str] = mapped_column(String(16), default="warn", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    lines: Mapped[list["BillLineRow"]] = relationship(back_populates="document", cascade="all, delete-orphan")
    totals: Mapped["BillTotalRow | None"] = relationship(back_populates="document", cascade="all, delete-orphan", uselist=False)


class BillLineRow(Base):
    __tablename__ = "bill_lines"
    __table_args__ = (
        Index("ix_bill_lines_document_id", "document_id"),
        Index("ix_bill_lines_image_id", "image_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("bill_documents.id", ondelete="CASCADE"), nullable=False)
    image_id: Mapped[int | None] = mapped_column(ForeignKey("job_images.id", ondelete="SET NULL"), nullable=True)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    page_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    item_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    item_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    pcs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unit: Mapped[str | None] = mapped_column(String(16), nullable=True)
    gross_wt: Mapped[float | None] = mapped_column(Numeric(12, 3), nullable=True)
    less_wt: Mapped[float | None] = mapped_column(Numeric(12, 3), nullable=True)
    net_wt: Mapped[float | None] = mapped_column(Numeric(12, 3), nullable=True)
    touch_pct: Mapped[float | None] = mapped_column(Numeric(12, 3), nullable=True)
    wastage_pct: Mapped[float | None] = mapped_column(Numeric(12, 3), nullable=True)
    effective_touch_pct: Mapped[float | None] = mapped_column(Numeric(12, 3), nullable=True)
    fine_wt: Mapped[float | None] = mapped_column(Numeric(12, 3), nullable=True)
    metal_rate: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    metal_rate_unit: Mapped[str | None] = mapped_column(String(16), nullable=True)
    labour_rate: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    labour_basis: Mapped[str | None] = mapped_column(String(16), nullable=True)
    labour_amount: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    amount: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    fine_value_rs: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    remark: Mapped[str | None] = mapped_column(String(255), nullable=True)
    wt_c: Mapped[float | None] = mapped_column(Numeric(12, 3), nullable=True)
    bag_wt_expr: Mapped[str | None] = mapped_column(String(100), nullable=True)
    us_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    raw_row_text: Mapped[str] = mapped_column(Text, nullable=False)
    annotations: Mapped[str | None] = mapped_column(Text, nullable=True)
    has_handwritten_overwrite: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    corrected: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    review_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    alt_reading: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_image: Mapped[str | None] = mapped_column(String(255), nullable=True)
    flags_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    document: Mapped["BillDocument"] = relationship(back_populates="lines")


class BillTotalRow(Base):
    __tablename__ = "bill_totals"
    __table_args__ = (
        UniqueConstraint("document_id", name="uq_bill_totals_document_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("bill_documents.id", ondelete="CASCADE"), nullable=False)
    totals_json: Mapped[str] = mapped_column(LONG_TEXT_TYPE, nullable=False)

    document: Mapped["BillDocument"] = relationship(back_populates="totals")


class BillCorrection(Base):
    __tablename__ = "bill_corrections"
    __table_args__ = (
        Index("ix_bill_corrections_line_id", "bill_line_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    bill_line_id: Mapped[int] = mapped_column(ForeignKey("bill_lines.id", ondelete="CASCADE"), nullable=False)
    field_name: Mapped[str] = mapped_column(String(64), nullable=False)
    old_value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    new_value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class BillAuditLog(Base):
    __tablename__ = "bill_audit_log"
    __table_args__ = (
        Index("ix_bill_audit_log_document_id", "document_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("bill_documents.id", ondelete="CASCADE"), nullable=False)
    bill_line_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    field: Mapped[str] = mapped_column(String(100), nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
