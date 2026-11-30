"""Removing an employee from an induction batch (30 Nov 2026).

The batch place goes; the employee account and every induction record stay. A pending assignment whose assessment
has not started is cancelled with it; a running assessment refuses the removal. All data here is synthetic, in the
disposable test database.
"""
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from app.models import (
    AuditLog,
    Employee,
    InductionAssessmentSettings,
    InductionAssignment,
    InductionAttempt,
    InductionBatchMember,
    UserAccount,
)
from tests.conftest import NOW


def count(db, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where)) or 0


def setup(world, client_for, *assign: Employee):
    """An OPS induction with one batch; `assign` are assigned in it through the real endpoint."""
    admin = client_for(world.admin)
    induction = admin.post("/admin/inductions", json={"name": "Ops Induction", "department_id": str(world.departments["OPS"].id)}).json()["data"]
    batch = admin.post(f"/admin/inductions/{induction['id']}/batches", json={"year": 2026, "month": 11, "batch_number": 1}).json()["data"]
    if assign:
        result = admin.post(f"/admin/inductions/{induction['id']}/assignments", json={"batch_id": batch["id"], "employee_ids": [str(e.id) for e in assign]}).json()["data"]
        assert len(result["assigned"]) == len(assign), result
    return admin, induction, batch


def join(world, db, induction: dict, batch: dict, employee: Employee) -> None:
    db.add(InductionBatchMember(induction_id=induction["id"], batch_id=batch["id"], employee_id=employee.id))
    db.commit()


def attempt_for(db, employee: Employee, status: str) -> InductionAttempt:
    """An attempt in the given state, written directly: the paper itself is covered elsewhere."""
    settings = InductionAssessmentSettings(version=1, duration_seconds=900, pass_mark_percent=Decimal("60"), violation_limit=3, require_fullscreen=True, is_current=True)
    db.add(settings)
    db.flush()
    assignment = db.scalar(select(InductionAssignment).where(InductionAssignment.employee_id == employee.id))
    submitted = status != "IN_PROGRESS"
    attempt = InductionAttempt(
        assignment_id=assignment.id,
        employee_id=employee.id,
        induction_id=assignment.induction_id,
        batch_id=assignment.batch_id,
        settings_id=settings.id,
        status=status,
        started_at=NOW - timedelta(minutes=5),
        expires_at=NOW + timedelta(minutes=10),
        submitted_at=NOW - timedelta(minutes=1) if submitted else None,
        result_status="PASSED" if submitted else None,
        config_snapshot={},
    )
    db.add(attempt)
    assignment.status = "COMPLETED" if submitted else "IN_PROGRESS"
    if submitted:
        assignment.assessment_submitted_at = assignment.completed_at = NOW - timedelta(minutes=1)
    db.commit()
    return attempt


def remove(admin, induction: dict, batch: dict, employee: Employee):
    return admin.delete(f"/admin/inductions/{induction['id']}/batches/{batch['id']}/members/{employee.id}")


def members(admin, induction: dict) -> list[str]:
    return [m["employee_id"] for m in admin.get(f"/admin/inductions/{induction['id']}/members").json()["data"]]


def test_unassigned_member_is_removed_and_the_account_stays(world, db, client_for):
    admin, induction, batch = setup(world, client_for)
    join(world, db, induction, batch, world.employee)
    join(world, db, induction, batch, world.teammate)
    accounts = count(db, UserAccount)

    response = remove(admin, induction, batch, world.employee)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["outcome"] == "MEMBERSHIP_REMOVED" and data["employee"]["full_name"] == world.employee.full_name

    assert members(admin, induction) == [str(world.teammate.id)]
    assert db.get(Employee, world.employee.id) is not None and count(db, UserAccount) == accounts
    [row] = admin.get(f"/admin/inductions/{induction['id']}/batches").json()["data"]
    assert row["members"] == 1
    audit = db.scalar(select(AuditLog).where(AuditLog.action == "INDUCTION_MEMBER_REMOVED"))
    assert audit is not None and audit.before_summary["employee_code"] == world.employee.employee_code


def test_pending_assignment_is_cancelled_so_the_assessment_is_no_longer_required(world, db, client_for):
    admin, induction, batch = setup(world, client_for, world.employee)
    employee = client_for(world.employee)
    assert employee.get("/me/access-state").json()["data"]["induction"] is not None

    response = remove(admin, induction, batch, world.employee)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["outcome"] == "ASSIGNMENT_CANCELLED"
    assert count(db, InductionAssignment, InductionAssignment.employee_id == world.employee.id) == 0
    assert members(admin, induction) == []
    assert employee.get("/me/access-state").json()["data"]["induction"] is None
    # They can be assigned again later, in any batch.
    again = admin.post(f"/admin/inductions/{induction['id']}/assignments", json={"batch_id": batch["id"], "employee_ids": [str(world.employee.id)]}).json()["data"]
    assert len(again["assigned"]) == 1


def test_submitted_assessment_keeps_its_records(world, db, client_for):
    admin, induction, batch = setup(world, client_for, world.employee)
    attempt = attempt_for(db, world.employee, "SUBMITTED")

    response = remove(admin, induction, batch, world.employee)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["outcome"] == "RECORDS_KEPT"
    assert members(admin, induction) == []
    db.expire_all()
    assert db.get(InductionAttempt, attempt.id) is not None
    assert count(db, InductionAssignment, InductionAssignment.employee_id == world.employee.id) == 1
    records = admin.get(f"/admin/inductions/{induction['id']}/records/assessment").json()["data"]
    assert records["total"] == 1 and records["rows"][0]["employee"]["full_name"] == world.employee.full_name


def test_running_assessment_refuses_the_removal(world, db, client_for):
    admin, induction, batch = setup(world, client_for, world.employee)
    attempt_for(db, world.employee, "IN_PROGRESS")

    response = remove(admin, induction, batch, world.employee)
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "ATTEMPT_IN_PROGRESS"
    assert members(admin, induction) == [str(world.employee.id)]
    assert count(db, AuditLog, AuditLog.action == "INDUCTION_MEMBER_REMOVED") == 0


def test_only_admins_can_remove_and_only_from_the_batch_in_the_path(world, db, client_for):
    admin, induction, batch = setup(world, client_for)
    join(world, db, induction, batch, world.employee)
    other = admin.post(f"/admin/inductions/{induction['id']}/batches", json={"year": 2026, "month": 11, "batch_number": 2}).json()["data"]

    assert remove(client_for(world.teammate), induction, batch, world.employee).status_code == 403
    assert remove(admin, induction, other, world.employee).status_code == 404
    assert members(admin, induction) == [str(world.employee.id)]
    # A repeated request after success finds nothing to remove.
    assert remove(admin, induction, batch, world.employee).status_code == 200
    assert remove(admin, induction, batch, world.employee).status_code == 404


def test_archived_induction_refuses_the_removal(world, db, client_for):
    admin, induction, batch = setup(world, client_for)
    join(world, db, induction, batch, world.employee)
    admin.post(f"/admin/inductions/{induction['id']}/status", json={"status": "ARCHIVED"})

    response = remove(admin, induction, batch, world.employee)
    assert response.status_code == 409 and response.json()["error"]["code"] == "INDUCTION_ARCHIVED"
    assert members(admin, induction) == [str(world.employee.id)]
