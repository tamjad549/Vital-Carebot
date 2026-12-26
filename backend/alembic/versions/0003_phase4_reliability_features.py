"""Phase 4 reliability: normalized doctor keys, exceptions/holidays, message citations, WA retries, FAQ timestamps.

Revision ID: 0003_phase4_reliability
Revises: 0002_phase3_security
Create Date: 2026-12-26
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_phase4_reliability"
down_revision: Union[str, None] = "0002_phase3_security"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Appointments: case-insensitive normalized doctor_key + partial unique index.
    with op.batch_alter_table("appointments") as batch_op:
        batch_op.add_column(sa.Column("doctor_key", sa.String(length=120), nullable=True, server_default=""))
    op.execute("UPDATE appointments SET doctor_key = LOWER(TRIM(doctor)) WHERE doctor_key IS NULL OR doctor_key = ''")
    with op.batch_alter_table("appointments") as batch_op:
        batch_op.alter_column("doctor_key", existing_type=sa.String(length=120), nullable=False, server_default="")
        batch_op.drop_index("uq_active_doctor_slot")
        batch_op.create_index("ix_appointments_doctor_key", ["doctor_key"], unique=False)
        batch_op.create_index(
            "uq_active_doctor_key_slot",
            ["doctor_key", "starts_at"],
            unique=True,
            sqlite_where=sa.text("status != 'cancelled'"),
            postgresql_where=sa.text("status != 'cancelled'"),
        )

    # 2. Doctor availability: normalized doctor_key + updated unique constraint.
    with op.batch_alter_table("doctor_availability") as batch_op:
        batch_op.add_column(sa.Column("doctor_key", sa.String(length=120), nullable=True, server_default=""))
    op.execute("UPDATE doctor_availability SET doctor_key = LOWER(TRIM(doctor)) WHERE doctor_key IS NULL OR doctor_key = ''")
    with op.batch_alter_table("doctor_availability") as batch_op:
        batch_op.alter_column("doctor_key", existing_type=sa.String(length=120), nullable=False, server_default="")
        batch_op.drop_constraint("uq_doctor_availability_window", type_="unique")
        batch_op.create_unique_constraint(
            "uq_doctor_key_availability_window",
            ["doctor_key", "day_of_week", "start_time", "end_time"],
        )
        batch_op.create_index("ix_doctor_availability_doctor_key", ["doctor_key"], unique=False)

    # 3. Doctor exceptions (holidays, breaks, leave dates).
    op.create_table(
        "doctor_exceptions",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("doctor", sa.String(length=120), nullable=False, server_default="All providers"),
        sa.Column("doctor_key", sa.String(length=120), nullable=False, server_default="*"),
        sa.Column("exception_date", sa.String(length=10), nullable=False),
        sa.Column("start_time", sa.String(length=5), nullable=True),
        sa.Column("end_time", sa.String(length=5), nullable=True),
        sa.Column("reason", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_doctor_exceptions_doctor_key", "doctor_exceptions", ["doctor_key"], unique=False)
    op.create_index("ix_doctor_exceptions_exception_date", "doctor_exceptions", ["exception_date"], unique=False)

    # 4. Persistent RAG/FAQ citations on messages.
    with op.batch_alter_table("messages") as batch_op:
        batch_op.add_column(sa.Column("sources", sa.Text(), nullable=True))

    # 5. WhatsApp retry attempt counter.
    with op.batch_alter_table("whatsapp_webhook_events") as batch_op:
        batch_op.add_column(sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="1"))

    # 6. FAQ updated_at timestamp.
    with op.batch_alter_table("faqs") as batch_op:
        batch_op.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now()))


def downgrade() -> None:
    with op.batch_alter_table("faqs") as batch_op:
        batch_op.drop_column("updated_at")

    with op.batch_alter_table("whatsapp_webhook_events") as batch_op:
        batch_op.drop_column("attempt_count")

    with op.batch_alter_table("messages") as batch_op:
        batch_op.drop_column("sources")

    op.drop_index("ix_doctor_exceptions_exception_date", table_name="doctor_exceptions")
    op.drop_index("ix_doctor_exceptions_doctor_key", table_name="doctor_exceptions")
    op.drop_table("doctor_exceptions")

    with op.batch_alter_table("doctor_availability") as batch_op:
        batch_op.drop_index("ix_doctor_availability_doctor_key")
        batch_op.drop_constraint("uq_doctor_key_availability_window", type_="unique")
        batch_op.create_unique_constraint(
            "uq_doctor_availability_window",
            ["doctor", "day_of_week", "start_time", "end_time"],
        )
        batch_op.drop_column("doctor_key")

    with op.batch_alter_table("appointments") as batch_op:
        batch_op.drop_index("uq_active_doctor_key_slot")
        batch_op.drop_index("ix_appointments_doctor_key")
        batch_op.create_index(
            "uq_active_doctor_slot",
            ["doctor", "starts_at"],
            unique=True,
            sqlite_where=sa.text("status != 'cancelled'"),
            postgresql_where=sa.text("status != 'cancelled'"),
        )
        batch_op.drop_column("doctor_key")
