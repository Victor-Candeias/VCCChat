"""Add synchronization history generation.

Revision ID: d71b9e204acf
Revises: c62a4f901bde
"""

from uuid import uuid4

from alembic import op
import sqlalchemy as sa


revision = "d71b9e204acf"
down_revision = "c62a4f901bde"
branch_labels = None
depends_on = None


def upgrade() -> None:

    connection = op.get_bind()

    rows = connection.execute(
        sa.text("SELECT id FROM sync_state")
    ).fetchall()

    if rows != [(1,)]:
        raise RuntimeError(
            "Persistent synchronization state not initialized"
        )

    op.add_column(
        "sync_state",
        sa.Column(
            "generation_id",
            sa.String(length=36),
            nullable=True
        )
    )

    connection.execute(
        sa.text(
            "UPDATE sync_state "
            "SET generation_id = :generation "
            "WHERE id = 1"
        ),
        {"generation": str(uuid4())}
    )

    with op.batch_alter_table(
        "sync_state"
    ) as batch_op:

        batch_op.alter_column(
            "generation_id",
            existing_type=sa.String(length=36),
            existing_nullable=True,
            nullable=False
        )


def downgrade() -> None:

    with op.batch_alter_table(
        "sync_state"
    ) as batch_op:

        batch_op.drop_column("generation_id")
