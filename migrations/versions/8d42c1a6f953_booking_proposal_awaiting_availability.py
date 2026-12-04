"""Represent booking requests that have no matching configured slot yet.

Revision ID: 8d42c1a6f953
Revises: ed9367bbdeff
"""
from alembic import op
import sqlalchemy as sa

revision = "8d42c1a6f953"
down_revision = "ed9367bbdeff"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        op.f("ck_booking_proposals_valid_status"),
        "booking_proposals",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_booking_proposals_valid_status"),
        "booking_proposals",
        "status IN ('AWAITING_AVAILABILITY', 'PENDING_OWNER_APPROVAL', 'APPROVED', "
        "'REJECTED', 'ALTERNATIVE_PROPOSED', 'EXPIRED')",
    )


def downgrade() -> None:
    bind = op.get_bind()
    waiting_count = bind.execute(
        sa.text(
            "SELECT count(*) FROM booking_proposals "
            "WHERE status = 'AWAITING_AVAILABILITY'"
        )
    ).scalar_one()
    if waiting_count:
        raise RuntimeError(
            "Cannot downgrade while booking proposals await slot availability."
        )
    op.drop_constraint(
        op.f("ck_booking_proposals_valid_status"),
        "booking_proposals",
        type_="check",
    )
    op.create_check_constraint(
        op.f("ck_booking_proposals_valid_status"),
        "booking_proposals",
        "status IN ('PENDING_OWNER_APPROVAL', 'APPROVED', 'REJECTED', "
        "'ALTERNATIVE_PROPOSED', 'EXPIRED')",
    )
