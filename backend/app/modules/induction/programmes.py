"""Induction cards, their monthly batches, batch members and assignments.

An induction's name says who provides its content (HR Induction: HR; IT Induction: IT policies), not who can take
part (1 Dec 2026). Active learner employees of every department can join its batches and be assigned, checked here on
the server for single, selected and whole-batch requests alike. An employee can take part in several inductions, each
once: at most one assignment per employee per induction (unique employee_id + induction_id), so another batch or
month of the same induction can never add a second one, while another induction is a separate assignment.
"""
import secrets
import uuid
from datetime import date

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.audit import record_audit
from app.core.clock import utcnow
from app.core.enums import AttemptStatus, EmploymentStatus, InductionAssignmentStatus, InductionStatus
from app.core.errors import ApiError, conflict, not_found, validation
from app.core.responses import iso
from app.models import (
    Employee,
    InductionAssignment,
    InductionAttempt,
    InductionBatch,
    InductionBatchMember,
    InductionProgramme,
    Trainer,
)
from app.modules.induction import configuration, engine
from app.modules.induction.common import STATUS_LABEL, batch_label, batch_view
from app.modules.organisation.people import is_learner

MAX_ASSIGN = 2000


# ---------- Induction cards ----------

class InductionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=2, max_length=200)
    category: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=4000)
    trainer_id: uuid.UUID | None = None


def _check_links(db: Session, body: InductionIn) -> None:
    if body.trainer_id is not None:
        trainer = db.get(Trainer, body.trainer_id)
        if trainer is None or not trainer.is_active:
            raise validation("Choose an active trainer, or leave Trainer empty.", [{"field": "trainer_id", "message": "This trainer is not available."}])


def create_induction(db: Session, body: InductionIn, actor_id: uuid.UUID) -> InductionProgramme:
    _check_links(db, body)
    for _ in range(5):
        code = f"IND-{secrets.token_hex(3).upper()}"
        if db.scalar(select(InductionProgramme.id).where(InductionProgramme.induction_code == code)) is None:
            break
    else:
        raise ApiError(500, "CODE_GENERATION_FAILED", "An induction code could not be generated. Try again.")
    induction = InductionProgramme(
        induction_code=code,
        name=body.name,
        category=body.category or None,
        description=body.description or None,
        trainer_id=body.trainer_id,
        status=InductionStatus.ACTIVE,
        created_by=actor_id,
    )
    db.add(induction)
    db.flush()
    record_audit(db, actor_id, "INDUCTION_CREATED", "induction_programme", induction.id, after={"code": code, "name": body.name})
    return induction


def update_induction(db: Session, induction: InductionProgramme, body: InductionIn, actor_id: uuid.UUID) -> InductionProgramme:
    """Details only. A department kept from before 1 Dec 2026 stays as history; it never limits who can take part."""
    _check_links(db, body)
    before = {"name": induction.name}
    induction.name = body.name
    induction.category = body.category or None
    induction.description = body.description or None
    induction.trainer_id = body.trainer_id
    db.flush()
    record_audit(db, actor_id, "INDUCTION_UPDATED", "induction_programme", induction.id, before=before, after={"name": induction.name})
    return induction


def set_status(db: Session, induction: InductionProgramme, status: InductionStatus, actor_id: uuid.UUID) -> None:
    before = induction.status
    induction.status = status
    db.flush()
    record_audit(db, actor_id, "INDUCTION_STATUS_CHANGED", "induction_programme", induction.id, before={"status": before}, after={"status": status.value})


def _counts(db: Session, induction_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict]:
    A = InductionAssignment
    rows = db.execute(
        select(
            A.induction_id,
            func.count(A.id),
            func.count(case((A.status == InductionAssignmentStatus.COMPLETED, 1))),
            func.count(A.assessment_submitted_at),
        )
        .where(A.induction_id.in_(induction_ids))
        .group_by(A.induction_id)
    ).all()
    out = {i: {"assigned": 0, "completed": 0, "assessment_submitted": 0} for i in induction_ids}
    for induction_id, assigned, completed, submitted in rows:
        out[induction_id] = {"assigned": assigned, "completed": completed, "assessment_submitted": submitted}
    batches = dict(db.execute(select(InductionBatch.induction_id, func.count(InductionBatch.id)).where(InductionBatch.induction_id.in_(induction_ids)).group_by(InductionBatch.induction_id)).all())
    members = dict(db.execute(select(InductionBatchMember.induction_id, func.count(InductionBatchMember.id)).where(InductionBatchMember.induction_id.in_(induction_ids)).group_by(InductionBatchMember.induction_id)).all())
    for induction_id, counts in out.items():
        counts["pending"] = counts["assigned"] - counts["completed"]
        counts["batches"] = batches.get(induction_id, 0)
        counts["members"] = members.get(induction_id, 0)
    return out


def induction_view(induction: InductionProgramme, counts: dict | None = None, ready: bool | None = None) -> dict:
    return {
        "id": str(induction.id),
        "induction_code": induction.induction_code,
        "name": induction.name,
        "category": induction.category,
        "description": induction.description,
        "trainer": {"id": str(induction.trainer.id), "name": induction.trainer.name} if induction.trainer else None,
        "status": induction.status,
        "counts": counts,
        # Whether this induction's own assessment and feedback form are configured (employees can start).
        "configuration_ready": ready,
        "created_at": iso(induction.created_at),
    }


def list_inductions(db: Session) -> list[dict]:
    inductions = db.scalars(select(InductionProgramme).options(joinedload(InductionProgramme.trainer)).order_by(InductionProgramme.status, InductionProgramme.name, InductionProgramme.id)).unique().all()
    counts = _counts(db, [i.id for i in inductions]) if inductions else {}
    return [induction_view(i, counts.get(i.id), configuration.readiness(db, i.id)["ready"]) for i in inductions]


def detail(db: Session, induction: InductionProgramme) -> dict:
    return induction_view(induction, _counts(db, [induction.id])[induction.id], configuration.readiness(db, induction.id)["ready"])


def require_active(induction: InductionProgramme) -> None:
    if induction.status != InductionStatus.ACTIVE:
        raise conflict("INDUCTION_ARCHIVED", "This induction is archived. Reactivate it before adding batches, employees or assignments.")


# ---------- Batches ----------

class BatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    batch_number: int = Field(ge=1, le=999)
    name: str | None = Field(default=None, max_length=120)
    start_date: date | None = None


class BatchUpdateIn(BaseModel):
    """The label only. Month, year and number are the batch's identity and stay as created."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str | None = Field(default=None, max_length=120)
    start_date: date | None = None


def create_batch(db: Session, induction: InductionProgramme, body: BatchIn, actor_id: uuid.UUID) -> InductionBatch:
    require_active(induction)
    batch = InductionBatch(induction_id=induction.id, batch_year=body.year, batch_month=body.month, batch_number=body.batch_number, name=body.name or None, start_date=body.start_date, created_by=actor_id)
    try:
        with db.begin_nested():  # Added inside the savepoint: begin_nested() flushes pending objects first.
            db.add(batch)
            db.flush()
    except IntegrityError as exc:
        raise conflict("BATCH_EXISTS", f"{batch_label(batch)} already exists in {induction.name}. Choose another batch number.") from exc
    record_audit(db, actor_id, "INDUCTION_BATCH_CREATED", "induction_batch", batch.id, after={"induction_id": str(induction.id), "label": batch_label(batch)})
    return batch


def update_batch(db: Session, batch: InductionBatch, body: BatchUpdateIn, actor_id: uuid.UUID) -> InductionBatch:
    before = batch_label(batch)
    batch.name = body.name or None
    batch.start_date = body.start_date
    db.flush()
    record_audit(db, actor_id, "INDUCTION_BATCH_UPDATED", "induction_batch", batch.id, before={"label": before}, after={"label": batch_label(batch)})
    return batch


def list_batches(db: Session, induction: InductionProgramme) -> list[dict]:
    batches = db.scalars(
        select(InductionBatch).where(InductionBatch.induction_id == induction.id).order_by(InductionBatch.batch_year.desc(), InductionBatch.batch_month.desc(), InductionBatch.batch_number, InductionBatch.id)
    ).all()
    A = InductionAssignment
    stats = {
        batch_id: (assigned, submitted, completed)
        for batch_id, assigned, submitted, completed in db.execute(
            select(A.batch_id, func.count(A.id), func.count(A.assessment_submitted_at), func.count(case((A.status == InductionAssignmentStatus.COMPLETED, 1))))
            .where(A.induction_id == induction.id)
            .group_by(A.batch_id)
        ).all()
    }
    members = dict(db.execute(select(InductionBatchMember.batch_id, func.count(InductionBatchMember.id)).where(InductionBatchMember.induction_id == induction.id).group_by(InductionBatchMember.batch_id)).all())
    out = []
    for b in batches:
        assigned, submitted, completed = stats.get(b.id, (0, 0, 0))
        out.append({**batch_view(b), "members": members.get(b.id, 0), "assigned": assigned, "assessment_submitted": submitted, "feedback_submitted": completed, "completed": completed, "created_at": iso(b.created_at)})
    return out


# ---------- Members (the Employees tab) ----------

def list_members(db: Session, induction: InductionProgramme) -> list[dict]:
    # Only this induction's assignment is joined: the employee's other inductions are separate and never shown here.
    rows = db.execute(
        select(InductionBatchMember, Employee, InductionBatch, InductionAssignment, InductionAttempt)
        .join(Employee, Employee.id == InductionBatchMember.employee_id)
        .join(InductionBatch, InductionBatch.id == InductionBatchMember.batch_id)
        .outerjoin(InductionAssignment, (InductionAssignment.employee_id == InductionBatchMember.employee_id) & (InductionAssignment.induction_id == induction.id))
        .outerjoin(InductionAttempt, InductionAttempt.assignment_id == InductionAssignment.id)
        .options(joinedload(Employee.department))
        .where(InductionBatchMember.induction_id == induction.id)
        .order_by(Employee.full_name, Employee.employee_code, Employee.id)
    ).all()
    out = []
    for member, employee, batch, own, attempt in rows:
        out.append(
            {
                "employee_id": str(employee.id),
                "employee_code": employee.employee_code,
                "full_name": employee.full_name,
                "department": employee.department.name if employee.department else None,
                "employment_status": employee.employment_status,
                "batch": batch_view(batch),
                "added_at": iso(member.added_at),
                "assignment_id": str(own.id) if own else None,
                "status": own.status if own else "NOT_ASSIGNED",
                "status_label": STATUS_LABEL.get(own.status, own.status) if own else "Not assigned",
                "assigned_at": iso(own.assigned_at) if own else None,
                # Assigned in another batch of this induction (their batch place was moved after assignment).
                "assigned_batch": batch_view(own.batch) if own and own.batch_id != batch.id else None,
                "result_status": attempt.result_status if own and attempt else None,
            }
        )
    return out


def _context(assignment: InductionAssignment) -> dict:
    return {
        "assignment_id": str(assignment.id),
        "induction_id": str(assignment.induction_id),
        "induction_name": assignment.induction.name,
        "batch_label": batch_label(assignment.batch),
        "status": assignment.status,
        "status_label": STATUS_LABEL.get(assignment.status, assignment.status),
    }


# ---------- Eligibility and assignment ----------

def _active_people():
    """Active learner employees of every department: the audience of every induction."""
    return select(Employee).options(joinedload(Employee.department)).where(Employee.employment_status != EmploymentStatus.INACTIVE, is_learner())


def _assigned_reason(assignment: InductionAssignment, induction: InductionProgramme, batch: InductionBatch) -> tuple[str, str]:
    status = STATUS_LABEL.get(assignment.status, assignment.status)
    if assignment.batch_id == batch.id:
        return "ASSIGNED_HERE", f"Already assigned in this batch ({status})."
    return "ASSIGNED_OTHER_BATCH", f"Already assigned to {induction.name} in {batch_label(assignment.batch)} ({status}). Each employee takes an induction once."


def eligible(db: Session, induction: InductionProgramme, batch: InductionBatch) -> list[dict]:
    """Active employees of every department with whether each can be assigned in this batch, and why not. Only this
    induction's assignments count: being assigned to another induction never prevents joining this one."""
    people = db.scalars(_active_people().order_by(Employee.full_name, Employee.employee_code, Employee.id)).unique().all()
    memberships = {m.employee_id: m for m in db.scalars(select(InductionBatchMember).options(joinedload(InductionBatchMember.batch)).where(InductionBatchMember.induction_id == induction.id))}
    assignments = {a.employee_id: a for a in db.scalars(select(InductionAssignment).options(joinedload(InductionAssignment.batch)).where(InductionAssignment.induction_id == induction.id))}
    out = []
    for p in people:
        member = memberships.get(p.id)
        assignment = assignments.get(p.id)
        if assignment is not None:
            state, reason = _assigned_reason(assignment, induction, batch)
        elif member is not None and member.batch_id != batch.id:
            state, reason = "OTHER_BATCH", f"Member of {batch_label(member.batch)}. Assign them from that batch."
        else:
            state, reason = ("IN_BATCH" if member is not None else "ELIGIBLE"), None
        out.append(
            {
                "employee_id": str(p.id),
                "employee_code": p.employee_code,
                "full_name": p.full_name,
                "department": p.department.name if p.department else None,
                "in_batch": member is not None and member.batch_id == batch.id,
                "eligible": state in ("ELIGIBLE", "IN_BATCH"),
                "state": state,
                "reason": reason,
                "existing": _context(assignment) if assignment is not None else None,
            }
        )
    return out


class AssignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: uuid.UUID
    employee_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_ASSIGN)
    whole_batch: bool = False  # The batch's current members only: later additions are never assigned by this.


def _skip(employee: Employee | None, employee_id: uuid.UUID, reason: str, existing: dict | None = None) -> dict:
    return {"employee_id": str(employee_id), "employee_code": employee.employee_code if employee else None, "full_name": employee.full_name if employee else None, "reason": reason, "existing": existing}


def assign(db: Session, induction: InductionProgramme, batch: InductionBatch, body: AssignIn, actor_id: uuid.UUID) -> dict:
    """Assigns the chosen employees in this batch, whatever their department. Each request is checked again here:
    inactive employees, employees already assigned to this induction (in any of its batches) and members of another
    batch of this induction are skipped with the reason. Assignments to other inductions do not matter. Repeating
    the request assigns no one twice; the caller holds the induction's row lock, and the unique (employee, induction)
    constraint keeps a concurrent request from adding a second row."""
    require_active(induction)
    if body.whole_batch:
        ids = list(db.scalars(select(InductionBatchMember.employee_id).where(InductionBatchMember.batch_id == batch.id)))
    else:
        ids = list(dict.fromkeys(body.employee_ids))
    if not ids:
        raise validation("This batch has no members to assign." if body.whole_batch else "Select at least one employee.")
    people = {e.id: e for e in db.scalars(select(Employee).options(joinedload(Employee.department)).where(Employee.id.in_(ids), is_learner())).unique()}
    memberships = {m.employee_id: m for m in db.scalars(select(InductionBatchMember).options(joinedload(InductionBatchMember.batch)).where(InductionBatchMember.induction_id == induction.id, InductionBatchMember.employee_id.in_(ids)))}
    existing_here = {a.employee_id: a for a in db.scalars(select(InductionAssignment).options(joinedload(InductionAssignment.batch)).where(InductionAssignment.induction_id == induction.id, InductionAssignment.employee_id.in_(ids)))}
    now = utcnow()
    assigned, skipped = [], []
    for employee_id in ids:
        employee = people.get(employee_id)
        if employee is None:
            skipped.append(_skip(None, employee_id, "This employee does not exist."))
            continue
        if employee.employment_status == EmploymentStatus.INACTIVE:
            skipped.append(_skip(employee, employee_id, "Inactive employees cannot be assigned."))
            continue
        existing = existing_here.get(employee_id)
        if existing is not None:
            skipped.append(_skip(employee, employee_id, _assigned_reason(existing, induction, batch)[1], _context(existing)))
            continue
        member = memberships.get(employee_id)
        if member is not None and member.batch_id != batch.id:
            skipped.append(_skip(employee, employee_id, f"Member of {batch_label(member.batch)}. Assign them from that batch."))
            continue
        try:
            with db.begin_nested():
                if member is None:
                    db.add(InductionBatchMember(induction_id=induction.id, batch_id=batch.id, employee_id=employee_id, added_by=actor_id))
                db.add(InductionAssignment(employee_id=employee_id, induction_id=induction.id, batch_id=batch.id, department_id=employee.department_id, status=InductionAssignmentStatus.ASSIGNED, assigned_at=now, assigned_by=actor_id))
                db.flush()
        except IntegrityError:
            # Another request assigned them to this induction (or put them in another of its batches) at the same
            # moment: one record is kept.
            existing = db.scalar(select(InductionAssignment).where(InductionAssignment.employee_id == employee_id, InductionAssignment.induction_id == induction.id))
            skipped.append(_skip(employee, employee_id, f"Assigned to {induction.name} by another request at the same moment. Each employee takes an induction once." if existing else "Joined another batch at the same moment.", _context(existing) if existing else None))
            continue
        assigned.append({"employee_id": str(employee_id), "employee_code": employee.employee_code, "full_name": employee.full_name})
    if assigned:
        record_audit(db, actor_id, "INDUCTION_ASSIGNED", "induction_batch", batch.id, after={"induction_id": str(induction.id), "assigned": len(assigned), "skipped": len(skipped), "whole_batch": body.whole_batch})
    return {"batch": batch_view(batch), "assigned": assigned, "skipped": skipped}


# ---------- New employees straight into a batch ----------

def add_members(db: Session, induction: InductionProgramme, batch: InductionBatch, employees: list[Employee], actor_id: uuid.UUID) -> None:
    """Called in the same transaction as the employees' creation: both are saved, or neither. Any department."""
    for employee in employees:
        db.add(InductionBatchMember(induction_id=induction.id, batch_id=batch.id, employee_id=employee.id, added_by=actor_id))
    db.flush()


# ---------- Removing an employee from a batch ----------

def remove_member(db: Session, induction: InductionProgramme, batch: InductionBatch, employee_id: uuid.UUID, actor_id: uuid.UUID, now=None) -> dict:
    """Takes the employee out of this batch. Their employee account and every induction record are kept:

    - Not assigned to this induction (only a batch place): the batch place is removed. Their other inductions are
      never touched.
    - Assigned here, assessment not started: the batch place and the pending assignment are removed, so they are no
      longer asked to take the assessment. Nothing had been recorded on it.
    - Assessment running: refused, nothing changes. Try again when it is finished.
    - Assessment submitted (feedback pending or completed): the batch place is removed; the assignment, attempt and
      feedback stay, so Records keep showing them.

    The caller holds the induction lock (as for assign()) and commits. The assignment row is locked too: starting an
    attempt locks it first, so a start and a removal never interleave."""
    require_active(induction)
    member = db.scalar(
        select(InductionBatchMember).where(InductionBatchMember.induction_id == induction.id, InductionBatchMember.batch_id == batch.id, InductionBatchMember.employee_id == employee_id).with_for_update()
    )
    if member is None:
        raise not_found("This employee is no longer in this batch. Reload the list; nothing was removed.")
    employee = db.get(Employee, employee_id)
    engine.finalise_expired(db, employee_id, now or utcnow())  # A deadline that already passed counts as submitted.
    own = db.scalar(select(InductionAssignment).where(InductionAssignment.employee_id == employee_id, InductionAssignment.induction_id == induction.id).with_for_update().execution_options(populate_existing=True))
    outcome = "MEMBERSHIP_REMOVED"
    attempt = db.scalar(select(InductionAttempt).where(InductionAttempt.assignment_id == own.id)) if own is not None else None
    if own is not None:
        if own.status == InductionAssignmentStatus.IN_PROGRESS or (attempt is not None and attempt.status == AttemptStatus.IN_PROGRESS):
            raise conflict("ATTEMPT_IN_PROGRESS", f"{employee.full_name} is taking the induction assessment right now. Nothing was removed. Try again when it is finished.")
        if attempt is None and own.status == InductionAssignmentStatus.ASSIGNED:
            db.delete(own)
            outcome = "ASSIGNMENT_CANCELLED"
        else:
            outcome = "RECORDS_KEPT"
    before = {
        "induction_id": str(induction.id),
        "batch_id": str(batch.id),
        "batch_label": batch_label(batch),
        "employee_id": str(employee_id),
        "employee_code": employee.employee_code,
        "employee_name": employee.full_name,
        "assignment_status": own.status if own is not None else None,
    }
    db.delete(member)
    db.flush()
    record_audit(db, actor_id, "INDUCTION_MEMBER_REMOVED", "induction_batch", batch.id, before=before, after={"outcome": outcome})
    return {"removed": True, "outcome": outcome, "batch": batch_view(batch), "employee": {"id": str(employee_id), "employee_code": employee.employee_code, "full_name": employee.full_name}}


def get_assignment(db: Session, induction: InductionProgramme, assignment_id: uuid.UUID) -> InductionAssignment:
    assignment = db.get(InductionAssignment, assignment_id)
    if assignment is None or assignment.induction_id != induction.id:
        raise not_found("This record does not exist in this induction.")
    return assignment
