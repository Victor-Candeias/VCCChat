"""Add persistent incremental synchronization v0.0.5.

Revision ID: c62a4f901bde
Revises: a044cea9f68d
"""

from typing import Sequence, Union

from alembic import op

import sqlalchemy as sa


revision: str = "c62a4f901bde"

down_revision: Union[str, Sequence[str], None] = (
    "a044cea9f68d"
)

branch_labels: Union[str, Sequence[str], None] = None

depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:

    op.create_table(
        "sync_changes",

        sa.Column(
            "sequence_id",
            sa.Integer(),
            primary_key=True,
            autoincrement=True,
            nullable=False
        ),

        sa.Column(
            "event_type",
            sa.String(length=50),
            nullable=False
        ),

        sa.Column(
            "conversation_id",
            sa.String(length=36),
            nullable=False
        ),

        sa.Column(
            "message_id",
            sa.String(length=36),
            nullable=True
        ),

        sa.Column(
            "user_id",
            sa.String(length=36),
            nullable=False
        ),

        sa.Column(
            "subject_user_id",
            sa.String(length=36),
            nullable=True
        ),

        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False
        ),

        sqlite_autoincrement=True
    )

    op.create_index(
        "ix_sync_changes_user_sequence",
        "sync_changes",
        ["user_id", "sequence_id"],
        unique=False
    )

    op.create_index(
        "ix_sync_changes_created_at",
        "sync_changes",
        ["created_at"],
        unique=False
    )

    op.create_table(
        "sync_state",

        sa.Column(
            "id",
            sa.Integer(),
            primary_key=True,
            autoincrement=False,
            nullable=False
        ),

        sa.Column(
            "last_sequence_id",
            sa.Integer(),
            nullable=False
        ),

        sa.Column(
            "min_valid_sequence_id",
            sa.Integer(),
            nullable=False
        ),

        sa.CheckConstraint(
            "id = 1",
            name="ck_sync_state_singleton"
        ),

        sa.CheckConstraint(
            "last_sequence_id >= 0",
            name="ck_sync_state_last_sequence"
        ),

        sa.CheckConstraint(
            "min_valid_sequence_id >= 0 "
            "AND min_valid_sequence_id <= last_sequence_id",
            name="ck_sync_state_valid_sequence"
        )
    )

    sync_state = sa.table(
        "sync_state",
        sa.column("id", sa.Integer()),
        sa.column("last_sequence_id", sa.Integer()),
        sa.column("min_valid_sequence_id", sa.Integer())
    )

    op.bulk_insert(
        sync_state,
        [
            {
                "id": 1,
                "last_sequence_id": 0,
                "min_valid_sequence_id": 0
            }
        ]
    )


def downgrade() -> None:

    op.drop_table("sync_state")

    op.drop_index(
        "ix_sync_changes_created_at",
        table_name="sync_changes"
    )

    op.drop_index(
        "ix_sync_changes_user_sequence",
        table_name="sync_changes"
    )

    op.drop_table("sync_changes")
