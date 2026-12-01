"""inductions are open to every department; one assignment per employee per induction

Revision ID: d3f7a1c9e5b2
Revises: b7e3d1a9c5f2

1 Dec 2026. An induction's name says who provides the content (HR Induction: HR content; IT Induction: IT policies).
It does not limit who can take part:

- induction_programmes.department_id becomes optional. New inductions have no department. Existing values are kept
  unchanged as history; nothing reads them for eligibility any more. Employees keep their own department, and every
  assignment keeps the employee's department at assignment time (induction_assignments.department_id, unchanged).
- The module-wide "one induction per employee" rule becomes "one per employee per induction". The unique
  employee_id on induction_assignments, induction_attempts and induction_feedback is replaced by a unique
  (employee_id, induction_id). The existing per-assignment uniques (one attempt and one feedback per assignment) and
  the batch-membership unique (induction_id, employee_id) stay, so the one-attempt rule now holds per induction.

Every existing row already satisfies the new constraints (they are looser than the old ones), so no data changes.
"""
import sqlalchemy as sa
from alembic import op

revision = "d3f7a1c9e5b2"
down_revision = "b7e3d1a9c5f2"
branch_labels = None
depends_on = None

# table -> (former unique constraint on employee_id, new unique constraint on employee_id + induction_id)
PER_INDUCTION = {
    "induction_assignments": ("induction_assignments_employee_id_key", "uq_induction_assignment_employee"),
    "induction_attempts": ("induction_attempts_employee_id_key", "uq_induction_attempt_employee"),
    "induction_feedback": ("induction_feedback_employee_id_key", "uq_induction_feedback_employee"),
}


def upgrade() -> None:
    op.alter_column("induction_programmes", "department_id", existing_type=sa.Uuid(), nullable=True)
    for table, (old, new) in PER_INDUCTION.items():
        op.create_unique_constraint(new, table, ["employee_id", "induction_id"])  # Its first column also indexes employee_id.
        op.drop_constraint(old, table, type_="unique")


def downgrade() -> None:
    # The old rules cannot hold once anyone has more than one induction or an induction has no department; refuse
    # rather than delete records.
    connection = op.get_bind()
    for table in PER_INDUCTION:
        shared = connection.execute(sa.text(f"SELECT count(*) FROM (SELECT employee_id FROM {table} GROUP BY employee_id HAVING count(*) > 1) s")).scalar()  # noqa: S608 (fixed table names)
        if shared:
            raise RuntimeError(f"Employees already have more than one induction in {table}; this migration cannot be reversed without losing records.")
    if connection.execute(sa.text("SELECT count(*) FROM induction_programmes WHERE department_id IS NULL")).scalar():
        raise RuntimeError("Inductions without a department exist; this migration cannot be reversed until each has a department.")
    for table, (old, new) in PER_INDUCTION.items():
        op.create_unique_constraint(old, table, ["employee_id"])
        op.drop_constraint(new, table, type_="unique")
    op.alter_column("induction_programmes", "department_id", existing_type=sa.Uuid(), nullable=False)
