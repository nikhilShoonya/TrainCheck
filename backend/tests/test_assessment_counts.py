"""Assessment submitted / failed counts for Training Completion (30 Nov 2026).

Counted per assigned employee, never per attempt. Submitted: at least one graded post-test (passed or failed).
Failed: the latest graded result is a fail, so a fail followed by a pass is not counted. Pending, running and
waived-only assessments count as neither. The cards (/admin/trainings) and the employee rows (/admin/enrolments)
use the same rule. All data here is synthetic, in the disposable test database.
"""
from datetime import timedelta
from types import SimpleNamespace

from app.modules.training.service import assessment_counts, latest_post_result
from tests.conftest import NOW, authorise_reattempt, start, take


def card(admin, training) -> dict:
    return next(t for t in admin.get("/admin/trainings").json()["data"] if t["id"] == str(training.id))


def results(admin, training) -> dict[str, str | None]:
    rows = admin.get("/admin/enrolments", params={"training_id": str(training.id)}).json()["data"]
    return {r["employee_code"]: r["latest_result"] for r in rows}


def test_counts_unique_employees_by_their_latest_graded_result(world, db, client_for):
    t1, empty = world.training("T1"), world.training("T2")
    admin = client_for(world.admin)

    # E1: failed, then passed on the authorised re-attempt. Two attempts, one employee, not failed.
    o1 = world.complete(world.employee, t1)
    e1 = client_for(world.employee)
    assert take(db, e1, o1.id, 5)["result_status"] == "NOT_PASSED"
    authorise_reattempt(e1, admin, o1.id)
    assert take(db, e1, o1.id, 7)["result_status"] == "PASSED"
    # E2: failed once, re-attempt not yet authorised. Submitted and failed.
    o2 = world.complete(world.teammate, t1)
    take(db, client_for(world.teammate), o2.id, 5)
    # E3: assessment due, not taken. M2: attempt running, not submitted.
    world.complete(world.outsider, t1)
    o4 = world.complete(world.other_manager, t1)
    start(client_for(world.other_manager), o4.id)
    # H1: completion recorded, assessment waived without an attempt. M1: assigned, completion awaiting.
    o5 = world.complete(world.hr, t1)
    assert admin.post(f"/admin/obligations/{o5.id}/waive", json={"reason": "Approved exemption"}).status_code == 200
    world.enrol(world.manager, t1)

    shown = card(admin, t1)
    assert (shown["assigned_count"], shown["completed_count"]) == (6, 5)
    assert (shown["assessment_submitted_count"], shown["assessment_failed_count"]) == (2, 1)
    assert results(admin, t1) == {"E1": "PASSED", "E2": "NOT_PASSED", "E3": None, "M2": None, "H1": None, "M1": None}

    # No assigned employees: zero, not an error.
    none = card(admin, empty)
    assert (none["assigned_count"], none["assessment_submitted_count"], none["assessment_failed_count"]) == (0, 0, 0)


def test_the_list_search_does_not_change_the_card_counts(world, db, client_for):
    t1 = world.training("T1")
    admin = client_for(world.admin)
    take(db, client_for(world.employee), world.complete(world.employee, t1).id, 5)
    world.complete(world.teammate, t1)
    searched = admin.get("/admin/enrolments", params={"training_id": str(t1.id), "search": "E2"}).json()["data"]
    assert [r["employee_code"] for r in searched] == ["E2"]
    assert (card(admin, t1)["assessment_submitted_count"], card(admin, t1)["assessment_failed_count"]) == (1, 1)


# ---------- The rule itself, on synthetic records ----------

def attempt(minutes: int, result: str | None, number: int = 1, status: str = "SUBMITTED"):
    return SimpleNamespace(submitted_at=NOW + timedelta(minutes=minutes) if result else None, result_status=result, attempt_number=number, status=status)


def obligation(*attempts, kind: str = "POST_TEST", cycle: int = 1, number: int = 1):
    return SimpleNamespace(assessment_type=kind, training_cycle=cycle, cycle_number=number, attempts=list(attempts))


def enrolment(*obligations):
    return SimpleNamespace(obligations=list(obligations))


def test_latest_result_rules():
    # Failed, then passed: passed.
    assert latest_post_result(enrolment(obligation(attempt(0, "NOT_PASSED"), attempt(10, "PASSED", 2)))) == "PASSED"
    # Timed out counts as graded.
    assert latest_post_result(enrolment(obligation(attempt(0, "NOT_PASSED", status="TIMED_OUT")))) == "NOT_PASSED"
    # Pre-tests are never the assessment result.
    assert latest_post_result(enrolment(obligation(attempt(50, "NOT_PASSED"), kind="PRE_TEST"), obligation(attempt(0, "PASSED")))) == "PASSED"
    assert latest_post_result(enrolment(obligation(attempt(0, "PASSED"), kind="PRE_TEST"))) is None
    # Running, cancelled or never-attempted (pending or waived) assessments are not results.
    assert latest_post_result(enrolment(obligation(attempt(0, None, status="IN_PROGRESS"), attempt(0, None, status="CANCELLED")))) is None
    assert latest_post_result(enrolment(obligation())) is None
    # Equal submission times follow the cycle order: re-training cycle 2's pass beats cycle 1's third fail.
    old = obligation(attempt(0, "NOT_PASSED", 1), attempt(0, "NOT_PASSED", 2), attempt(0, "NOT_PASSED", 3), cycle=1, number=1)
    new = obligation(attempt(0, "PASSED", 1), cycle=2, number=2)
    assert latest_post_result(enrolment(old, new)) == "PASSED"


def test_counts_per_employee():
    passed_late = enrolment(obligation(attempt(0, "NOT_PASSED"), attempt(5, "PASSED", 2)))
    failed = enrolment(obligation(attempt(0, "NOT_PASSED"), attempt(5, "NOT_PASSED", 2)))
    pending = enrolment(obligation())
    assert assessment_counts([passed_late, failed, pending]) == {"submitted": 2, "failed": 1}
    assert assessment_counts([]) == {"submitted": 0, "failed": 0}
