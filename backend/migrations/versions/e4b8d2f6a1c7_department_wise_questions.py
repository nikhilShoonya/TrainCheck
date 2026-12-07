"""department-wise questions per training

Revision ID: e4b8d2f6a1c7
Revises: d3f7a1c9e5b2

4 Dec 2026. A training may draw each employee's assessment only from questions of the employee's own department
(trainings.department_wise_questions). It is off for every existing training, so their assessments keep drawing
from the whole pool exactly as before. Questions already carry an optional department (questions.department_id);
imports now fill it from the file's department column. No data changes.
"""
import sqlalchemy as sa
from alembic import op

revision = "e4b8d2f6a1c7"
down_revision = "d3f7a1c9e5b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("trainings", sa.Column("department_wise_questions", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("trainings", "department_wise_questions")
