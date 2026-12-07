"""Migration d3f7a1c9e5b2 (inductions open to every department; one assignment per employee per induction).

Runs the real Alembic scripts on a separate, throwaway database created on the test run's own disposable PostgreSQL
server (never DATABASE_URL). Existing induction records written under the old rules must survive the upgrade
unchanged, and the downgrade must refuse rather than delete records once the new rules are in use.
"""
import os
import secrets
import subprocess
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import (
    Department,
    Employee,
    InductionAssessmentSettings,
    InductionAssignment,
    InductionAttempt,
    InductionBatch,
    InductionFeedback,
    InductionFeedbackForm,
    InductionProgramme,
)
from tests.conftest import NOW

BACKEND_DIR = Path(__file__).resolve().parents[1]
BEFORE = "b7e3d1a9c5f2"


def _head() -> str:
    """The newest migration. Later migrations follow d3f7a1c9e5b2, so the refused downgrade is compared with the head."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini"))).get_current_head()


def _alembic(url: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND_DIR, env={**os.environ, "DATABASE_URL": url}, capture_output=True, text=True)


@pytest.fixture
def scratch_url():
    """A new empty database on the disposable test server, dropped afterwards."""
    test_url = get_settings().database_url
    parts = urlsplit(test_url)
    assert parts.hostname == "127.0.0.1" and parts.path == "/traincheck_test"  # Only ever the harness's own server.
    name = f"traincheck_migration_{secrets.token_hex(4)}"
    admin = create_engine(urlunsplit(parts._replace(scheme="postgresql+psycopg", path="/postgres", query="")), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield urlunsplit(parts._replace(path=f"/{name}"))
    finally:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def _session(url: str) -> tuple:
    engine = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))
    return engine, Session(engine)


def _unique_constraints(db: Session) -> set[tuple[str, str]]:
    rows = db.execute(text("SELECT conrelid::regclass::text, conname FROM pg_constraint WHERE contype = 'u' AND conrelid::regclass::text IN ('induction_assignments', 'induction_attempts', 'induction_feedback')"))
    return {(t, n) for t, n in rows}


def test_upgrade_keeps_existing_records_and_downgrade_refuses_once_the_new_rules_are_used(scratch_url):
    done = _alembic(scratch_url, "upgrade", BEFORE)
    assert done.returncode == 0, done.stderr

    engine, db = _session(scratch_url)
    try:
        # Records written under the old rules: a department-bound induction with one complete employee record.
        ops, fin = Department(code="OPS", name="Ops"), Department(code="FIN", name="Finance")
        db.add_all([ops, fin])
        db.flush()
        alice = Employee(employee_code="L1", full_name="Legacy One", work_email="legacy1@test.example", department_id=ops.id)
        db.add(alice)
        db.flush()
        hr = InductionProgramme(induction_code="IND-OLD1", name="HR Induction", department_id=ops.id, status="ACTIVE")
        it = InductionProgramme(induction_code="IND-OLD2", name="IT Induction", department_id=ops.id, status="ACTIVE")
        db.add_all([hr, it])
        db.flush()
        hr_batch, it_batch = (InductionBatch(induction_id=i.id, batch_year=2026, batch_month=11, batch_number=1) for i in (hr, it))
        db.add_all([hr_batch, it_batch])
        settings = InductionAssessmentSettings(induction_id=hr.id, version=1, duration_seconds=900, pass_mark_percent=Decimal("70"), violation_limit=3, require_fullscreen=True, is_current=True)
        form = InductionFeedbackForm(induction_id=hr.id, version=1, questions=[{"key": "q1", "section": "S", "text": "How was it?", "control": "SCALE"}], comment_enabled=True, is_current=True)
        db.add_all([settings, form])
        db.flush()
        assignment = InductionAssignment(employee_id=alice.id, induction_id=hr.id, batch_id=hr_batch.id, department_id=ops.id, status="COMPLETED", assigned_at=NOW, feedback_form_id=form.id, assessment_submitted_at=NOW, completed_at=NOW)
        db.add(assignment)
        db.flush()
        attempt = InductionAttempt(assignment_id=assignment.id, employee_id=alice.id, induction_id=hr.id, batch_id=hr_batch.id, settings_id=settings.id, status="SUBMITTED", started_at=NOW - timedelta(minutes=5), expires_at=NOW + timedelta(minutes=10), submitted_at=NOW, result_status="PASSED", score_percent=Decimal("100"), config_snapshot={"version": 1})
        db.add(attempt)
        db.flush()
        db.add(InductionFeedback(employee_id=alice.id, assignment_id=assignment.id, attempt_id=attempt.id, induction_id=hr.id, batch_id=hr_batch.id, form_id=form.id, form_version=1, form_snapshot={"questions": form.questions}, ratings={"q1": 4}, submitted_at=NOW, signature_name="Legacy One"))
        db.commit()
        ids = {"assignment": assignment.id, "attempt": attempt.id, "hr": hr.id, "it": it.id, "it_batch": it_batch.id, "alice": alice.id, "fin": fin.id}

        # The old rule: a second induction for the same employee was refused.
        db.add(InductionAssignment(employee_id=alice.id, induction_id=it.id, batch_id=it_batch.id, status="ASSIGNED", assigned_at=NOW))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    finally:
        db.close()
        engine.dispose()

    done = _alembic(scratch_url, "upgrade", "head")
    assert done.returncode == 0, done.stderr
    engine, db = _session(scratch_url)
    try:
        # Every record is kept, with its department history.
        assert db.get(InductionAssignment, ids["assignment"]).status == "COMPLETED"
        assert db.get(InductionAttempt, ids["attempt"]).result_status == "PASSED"
        assert db.scalar(select(func.count()).select_from(InductionFeedback)) == 1
        assert db.get(InductionProgramme, ids["hr"]).department_id is not None
        constraints = _unique_constraints(db)
        assert {("induction_assignments", "uq_induction_assignment_employee"), ("induction_attempts", "uq_induction_attempt_employee"), ("induction_feedback", "uq_induction_feedback_employee")} <= constraints
        assert not any(name.endswith("_employee_id_key") for _, name in constraints)

        # The new rules: another induction is allowed, the same induction twice is not, and no department is needed.
        db.add(InductionAssignment(employee_id=ids["alice"], induction_id=ids["it"], batch_id=ids["it_batch"], status="ASSIGNED", assigned_at=NOW))
        db.commit()
        db.add(InductionAssignment(employee_id=ids["alice"], induction_id=ids["it"], batch_id=ids["it_batch"], status="ASSIGNED", assigned_at=NOW))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        db.add(InductionProgramme(induction_code="IND-NEW1", name="Finance Policies", status="ACTIVE"))
        db.commit()
    finally:
        db.close()
        engine.dispose()

    # Going back would break those rows: refused, nothing changes.
    refused = _alembic(scratch_url, "downgrade", BEFORE)
    assert refused.returncode != 0 and "cannot be reversed" in refused.stderr
    engine, db = _session(scratch_url)
    try:
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == _head()  # Unchanged: still the head.
        assert db.scalar(select(func.count()).select_from(InductionAssignment)) == 2
        # Once those rows are gone the downgrade works, and upgrading again restores the new rules.
        db.execute(text("DELETE FROM induction_assignments WHERE induction_id = :it"), {"it": ids["it"]})
        db.execute(text("DELETE FROM induction_programmes WHERE induction_code = 'IND-NEW1'"))
        db.commit()
    finally:
        db.close()
        engine.dispose()
    done = _alembic(scratch_url, "downgrade", BEFORE)
    assert done.returncode == 0, done.stderr
    engine, db = _session(scratch_url)
    try:
        assert ("induction_assignments", "induction_assignments_employee_id_key") in _unique_constraints(db)
        assert db.get(InductionAttempt, ids["attempt"]).result_status == "PASSED"
    finally:
        db.close()
        engine.dispose()
    done = _alembic(scratch_url, "upgrade", "head")
    assert done.returncode == 0, done.stderr
