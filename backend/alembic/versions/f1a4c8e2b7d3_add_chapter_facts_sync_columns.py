"""add chapter facts sync columns (facts_content_hash / facts_task_id)

Revision ID: f1a4c8e2b7d3
Revises: b3c7d9e1f2a4
Create Date: 2026-09-22

给 chapters 加一列「已抽过的正文指纹」+ 一列「覆盖本章的引擎任务 id」，
用来给单章事实抽取去重。

背景（实测书 118，9 章）：同一章被反复抽取 —— ch1×3、ch3×2、ch4×7，单次
12~51s、约 1.4 万 token，全部花在**同一章的重复抽取**上。根因是谁都不记得
「这一版正文已经抽过了」：保存正文的接口每次保存都无条件起抽取任务
（app/routers/chapters.py，紧接着的有效性判断证明它本可以判断），写完一章的
收尾同样无条件 force=True（重写要重抽，这条语义本身是对的，但它对内容没变的
重复提交也一样重抽）。引擎侧的「跳过已完成章节」在 force=True 时被绕过，所以
去重只能由应用侧记住。

- facts_content_hash：上一次抽取所依据正文的指纹（剥 HTML + 归一空白后的 sha1，
  与引擎实际喂给模型的文本同源）。
- facts_task_id：该次抽取的引擎任务 id。任务结局不在这里缓存，用时现查
  （analyzer_analysis_tasks.status）—— 任务失败/中断/被放弃时不认账，重新抽。

两列默认 NULL，语义是「没有已抽记录」，此时一律照旧抽取：宁可多花一次，也不
敢拿旧记录跳过、让图谱留下过期事实。因此本迁移不需要回填，代价上限是每章在
升级后首次保存时多抽一次。
"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "f1a4c8e2b7d3"
down_revision = "b3c7d9e1f2a4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chapters", sa.Column("facts_content_hash", sa.String(64), nullable=True))
    op.add_column("chapters", sa.Column("facts_task_id", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("chapters", "facts_task_id")
    op.drop_column("chapters", "facts_content_hash")
