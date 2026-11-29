"""Add deny-by-default external AI budgets and metadata-only usage.
Revision ID: 0038; Revises: 0037.
"""

from alembic import op
import sqlalchemy as sa

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade():
    existing = sa.inspect(op.get_bind()).get_table_names()
    if "research_ai_budgets" not in existing:
        op.create_table(
            "research_ai_budgets",
            sa.Column("key", sa.String(100), primary_key=True),
            sa.Column(
                "organisation_id",
                sa.Integer(),
                sa.ForeignKey("organisations.id"),
                nullable=False,
            ),
            sa.Column(
                "study_id", sa.Integer(), sa.ForeignKey("studies.id"), nullable=True
            ),
            sa.Column("month", sa.String(7), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("limit_microusd", sa.Integer(), nullable=False),
            sa.Column("spent_microusd", sa.Integer(), nullable=False),
            sa.Column("reserved_microusd", sa.Integer(), nullable=False),
            sa.Column("active_requests", sa.Integer(), nullable=False),
            sa.Column("max_concurrent", sa.Integer(), nullable=False),
            sa.CheckConstraint(
                "limit_microusd >= 0 AND spent_microusd >= 0 AND reserved_microusd >= 0",
                name="ck_ai_budget_nonnegative",
            ),
            sa.CheckConstraint(
                "active_requests >= 0 AND max_concurrent >= 1 AND max_concurrent <= 10",
                name="ck_ai_budget_concurrency",
            ),
        )
        op.create_index(
            "ix_research_ai_budgets_organisation_id",
            "research_ai_budgets",
            ["organisation_id"],
        )
    if "research_ai_usage" not in existing:
        op.create_table(
            "research_ai_usage",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "organisation_id",
                sa.Integer(),
                sa.ForeignKey("organisations.id"),
                nullable=False,
            ),
            sa.Column(
                "study_id", sa.Integer(), sa.ForeignKey("studies.id"), nullable=False
            ),
            sa.Column("month", sa.String(7), nullable=False),
            sa.Column("model_id", sa.String(256), nullable=False),
            sa.Column("region", sa.String(30), nullable=False),
            sa.Column("reserved_microusd", sa.Integer(), nullable=False),
            sa.Column("charged_microusd", sa.Integer(), nullable=False),
            sa.Column("input_tokens", sa.Integer(), nullable=False),
            sa.Column("output_tokens", sa.Integer(), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(30), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index(
            "ix_research_ai_usage_organisation_id",
            "research_ai_usage",
            ["organisation_id"],
        )
        op.create_index(
            "ix_research_ai_usage_study_id", "research_ai_usage", ["study_id"]
        )


def downgrade():
    op.drop_table("research_ai_usage")
    op.drop_table("research_ai_budgets")
