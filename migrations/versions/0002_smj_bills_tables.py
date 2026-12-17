"""Add SMJ Bills tables (bill_documents, bill_lines, bill_totals, bill_corrections, bill_audit_log).

Revision ID: 0002_smj_bills_tables
Revises: 0001_initial_schema
Create Date: 2026-12-15 00:00:00
"""

from __future__ import annotations

from alembic import op
from backend.app.models import (
    BillAuditLog,
    BillCorrection,
    BillDocument,
    BillLineRow,
    BillTotalRow,
)

revision = "0002_smj_bills_tables"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    for tbl in (
        BillDocument.__table__,
        BillLineRow.__table__,
        BillTotalRow.__table__,
        BillCorrection.__table__,
        BillAuditLog.__table__,
    ):
        tbl.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    for tbl in (
        BillAuditLog.__table__,
        BillCorrection.__table__,
        BillTotalRow.__table__,
        BillLineRow.__table__,
        BillDocument.__table__,
    ):
        tbl.drop(bind=bind, checkfirst=True)
