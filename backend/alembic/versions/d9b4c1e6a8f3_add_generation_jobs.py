"""add generation_jobs

Revision ID: d9b4c1e6a8f3
Revises: c5a8e2d7f4b9
Create Date: 2026-09-13

生成任务账本：长耗时 LLM 生成（全书规划等）在 SSE 开始/推进/结束时写入，
Feed 轮询渲染——解决「关掉弹窗后花钱的任务失联」问题。
"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "d9b4c1e6a8f3"
down_revision = "c5a8e2d7f4b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "generation_jobs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "kind",
            sa.Enum("plan_novel", "plan_script", "materials", name="generation_job_kind"),
            nullable=False,
        ),
        sa.Column("title", sa.String(120), nullable=False, server_default=""),
        sa.Column(
            "status",
            sa.Enum("running", "succeeded", "failed", "cancelled", name="generation_job_status"),
            nullable=False,
        ),
        sa.Column("chars", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "ix_generation_jobs_user_created", "generation_jobs", ["user_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_generation_jobs_user_created", table_name="generation_jobs")
    op.drop_table("generation_jobs")
    op.execute("DROP TYPE IF EXISTS generation_job_kind")
    op.execute("DROP TYPE IF EXISTS generation_job_status")
