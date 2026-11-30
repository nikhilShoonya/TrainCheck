"""induction-specific assessment and feedback configuration

Revision ID: b7e3d1a9c5f2
Revises: c4e8a2f6d1b9

Each induction now has its own assessment rules, question paper and feedback questions (30 Nov 2026). The former
common configuration is copied into every existing induction, so nothing changes for anyone on the day:

- The current common rules and feedback form become version 1 of each induction's own rules and form.
- Every common question (active and inactive, with its options, order, marks and version) is copied into each
  induction's paper with a new question ID, because question IDs are unique.
- The common rows themselves are kept unchanged (induction_id stays null) and are no longer current. Attempts that
  started on them keep their snapshot, and assignments that froze a common feedback form keep that form.

Inductions without any common configuration stay not ready until L&D configures them. New inductions start empty.

The induction feedback record also gains the User Acknowledgement time and the typed-name e-signature (name and
signing time). They are null on submissions made before this change.
"""
import secrets
import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "b7e3d1a9c5f2"
down_revision = "c4e8a2f6d1b9"
branch_labels = None
depends_on = None

CONFIG_TABLES = ("induction_assessment_settings", "induction_questions", "induction_feedback_forms")


def upgrade() -> None:
    for table in CONFIG_TABLES:
        op.add_column(table, sa.Column("induction_id", sa.Uuid(), nullable=True))
        op.create_foreign_key(f"{table}_induction_id_fkey", table, "induction_programmes", ["induction_id"], ["id"])
        op.create_index(op.f(f"ix_{table}_induction_id"), table, ["induction_id"], unique=False)

    # Versions and the current version are numbered per induction.
    op.drop_constraint("induction_assessment_settings_version_key", "induction_assessment_settings", type_="unique")
    op.create_unique_constraint("uq_induction_settings_version", "induction_assessment_settings", ["induction_id", "version"])
    op.drop_index("uq_induction_settings_current", table_name="induction_assessment_settings", postgresql_where=sa.text("is_current"))
    op.drop_constraint("induction_feedback_forms_version_key", "induction_feedback_forms", type_="unique")
    op.create_unique_constraint("uq_induction_feedback_form_version", "induction_feedback_forms", ["induction_id", "version"])
    op.drop_index("uq_induction_feedback_form_current", table_name="induction_feedback_forms", postgresql_where=sa.text("is_current"))

    op.add_column("induction_feedback", sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("induction_feedback", sa.Column("signature_name", sa.String(length=120), nullable=True))
    op.add_column("induction_feedback", sa.Column("signed_at", sa.DateTime(timezone=True), nullable=True))

    _copy_common_configuration(op.get_bind())

    op.create_index("uq_induction_settings_current", "induction_assessment_settings", ["induction_id"], unique=True, postgresql_where=sa.text("is_current"))
    op.create_index("uq_induction_feedback_form_current", "induction_feedback_forms", ["induction_id"], unique=True, postgresql_where=sa.text("is_current"))


def _copy_common_configuration(connection) -> None:
    now = datetime.now(UTC)
    inductions = [row[0] for row in connection.execute(sa.text("SELECT id FROM induction_programmes ORDER BY created_at, id"))]
    settings = connection.execute(
        sa.text("SELECT duration_seconds, pass_mark_percent, violation_limit, require_fullscreen, created_by FROM induction_assessment_settings WHERE is_current AND induction_id IS NULL")
    ).mappings().first()
    form = connection.execute(
        sa.text("SELECT questions, comment_enabled, comment_label, created_by FROM induction_feedback_forms WHERE is_current AND induction_id IS NULL")
    ).mappings().first()
    questions = connection.execute(
        sa.text(
            "SELECT id, topic, question_type, question_text, explanation, marks, status, display_order, version, created_by "
            "FROM induction_questions WHERE induction_id IS NULL ORDER BY display_order, id"
        )
    ).mappings().all()
    options: dict = {}
    for row in connection.execute(sa.text("SELECT question_id, option_text, display_order, is_correct FROM induction_question_options ORDER BY display_order")).mappings():
        options.setdefault(row["question_id"], []).append(dict(row))

    codes = {row[0] for row in connection.execute(sa.text("SELECT question_code FROM induction_questions"))}

    def new_code() -> str:
        while True:
            code = f"IQ-{secrets.token_hex(5).upper()}"
            if code not in codes:
                codes.add(code)
                return code

    for induction_id in inductions:
        if settings is not None:
            connection.execute(
                sa.text(
                    "INSERT INTO induction_assessment_settings (id, induction_id, version, duration_seconds, pass_mark_percent, violation_limit, require_fullscreen, is_current, created_by, created_at) "
                    "VALUES (:id, :induction_id, 1, :duration_seconds, :pass_mark_percent, :violation_limit, :require_fullscreen, true, :created_by, :now)"
                ),
                {**settings, "id": uuid.uuid4(), "induction_id": induction_id, "now": now},
            )
        if form is not None:
            connection.execute(
                sa.text(
                    "INSERT INTO induction_feedback_forms (id, induction_id, version, questions, comment_enabled, comment_label, is_current, created_by, created_at) "
                    "VALUES (:id, :induction_id, 1, CAST(:questions AS JSON), :comment_enabled, :comment_label, true, :created_by, :now)"
                ),
                {**form, "questions": _json(form["questions"]), "id": uuid.uuid4(), "induction_id": induction_id, "now": now},
            )
        for q in questions:
            question_id = uuid.uuid4()
            connection.execute(
                sa.text(
                    "INSERT INTO induction_questions (id, induction_id, question_code, topic, question_type, question_text, explanation, marks, status, display_order, version, created_by, created_at, updated_at) "
                    "VALUES (:id, :induction_id, :code, :topic, :question_type, :question_text, :explanation, :marks, :status, :display_order, :version, :created_by, :now, :now)"
                ),
                {**{k: v for k, v in q.items() if k != "id"}, "id": question_id, "induction_id": induction_id, "code": new_code(), "now": now},
            )
            for o in options.get(q["id"], []):
                connection.execute(
                    sa.text("INSERT INTO induction_question_options (id, question_id, option_text, display_order, is_correct) VALUES (:id, :question_id, :option_text, :display_order, :is_correct)"),
                    {**o, "id": uuid.uuid4(), "question_id": question_id},
                )

    # The common rows stay as history; none of them is current any more.
    connection.execute(sa.text("UPDATE induction_assessment_settings SET is_current = false WHERE induction_id IS NULL"))
    connection.execute(sa.text("UPDATE induction_feedback_forms SET is_current = false WHERE induction_id IS NULL"))


def _json(value) -> str:
    import json

    return value if isinstance(value, str) else json.dumps(value)


def downgrade() -> None:
    # Going back to one common configuration would lose each induction's own content. Refuse once any of it has been
    # used by an employee; otherwise remove the per-induction copies and make the latest common version current again.
    connection = op.get_bind()
    used = connection.execute(
        sa.text(
            "SELECT (SELECT count(*) FROM induction_attempts t JOIN induction_assessment_settings s ON s.id = t.settings_id WHERE s.induction_id IS NOT NULL)"
            " + (SELECT count(*) FROM induction_assignments a JOIN induction_feedback_forms f ON f.id = a.feedback_form_id WHERE f.induction_id IS NOT NULL)"
            " + (SELECT count(*) FROM induction_attempt_questions q JOIN induction_questions iq ON iq.id = q.question_id WHERE iq.induction_id IS NOT NULL)"
            " + (SELECT count(*) FROM induction_feedback WHERE signature_name IS NOT NULL)"
        )
    ).scalar()
    if used:
        raise RuntimeError("Induction-specific configuration or signed feedback is already in use; this migration cannot be reversed without losing records.")
    op.drop_index("uq_induction_settings_current", table_name="induction_assessment_settings", postgresql_where=sa.text("is_current"))
    op.drop_index("uq_induction_feedback_form_current", table_name="induction_feedback_forms", postgresql_where=sa.text("is_current"))
    connection.execute(sa.text("DELETE FROM induction_question_options WHERE question_id IN (SELECT id FROM induction_questions WHERE induction_id IS NOT NULL)"))
    for table in CONFIG_TABLES:
        connection.execute(sa.text(f"DELETE FROM {table} WHERE induction_id IS NOT NULL"))  # noqa: S608 (fixed table names)
    for table in ("induction_assessment_settings", "induction_feedback_forms"):
        connection.execute(sa.text(f"UPDATE {table} SET is_current = true WHERE version = (SELECT max(version) FROM {table})"))  # noqa: S608 (fixed table names)

    op.drop_column("induction_feedback", "signed_at")
    op.drop_column("induction_feedback", "signature_name")
    op.drop_column("induction_feedback", "acknowledged_at")

    op.create_index("uq_induction_feedback_form_current", "induction_feedback_forms", ["is_current"], unique=True, postgresql_where=sa.text("is_current"))
    op.drop_constraint("uq_induction_feedback_form_version", "induction_feedback_forms", type_="unique")
    op.create_unique_constraint("induction_feedback_forms_version_key", "induction_feedback_forms", ["version"])
    op.create_index("uq_induction_settings_current", "induction_assessment_settings", ["is_current"], unique=True, postgresql_where=sa.text("is_current"))
    op.drop_constraint("uq_induction_settings_version", "induction_assessment_settings", type_="unique")
    op.create_unique_constraint("induction_assessment_settings_version_key", "induction_assessment_settings", ["version"])
    for table in CONFIG_TABLES:
        op.drop_index(op.f(f"ix_{table}_induction_id"), table_name=table)
        op.drop_constraint(f"{table}_induction_id_fkey", table, type_="foreignkey")
        op.drop_column(table, "induction_id")
