"""Keep the site context on each enrichment run.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0001 builds tables from the current models, so a fresh database already has the column.
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("enrichment_runs")}
    if "context" in columns:
        return
    op.add_column(
        "enrichment_runs",
        sa.Column(
            "context",
            # the models' JsonType: JSONB on Postgres, plain JSON elsewhere
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=False,
            server_default="{}",
        ),
    )


def downgrade() -> None:
    op.drop_column("enrichment_runs", "context")
