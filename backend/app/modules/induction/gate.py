"""The induction part of the sign-in gate (owner decision of 27 Nov 2026; several inductions per employee since
1 Dec 2026).

An employee with an assigned, unfinished induction is required to take that induction's assessment straight after
sign-in, then give its feedback; the workspace opens after all of them. Several inductions are taken one at a time, in
the order of engine.own_assignments (a running assessment, then owed feedback, then by assignment time), each
assessment followed by its own feedback. It is decided here, once, for both the access-state answer and the
server-side gate on every protected API.

For each unfinished assignment:
- An attempt running, or feedback pending: required (their content is frozen, so it can always continue).
- Assigned, not started: required only while it can actually start (the assigned induction's own configuration is
  ready and the card is not archived). Otherwise it does not lock anyone out; L&D is alerted once a day per induction.
The first required one is the requirement; when none is required, the first not-ready one is reported (never
blocking); completed assignments are never required again.
"""
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import AttemptStatus, InductionAssignmentStatus, InductionStatus
from app.core.responses import iso
from app.models import InductionAssignment, InductionAttempt
from app.modules.induction import configuration, engine
from app.modules.induction.common import batch_label

ASSESSMENT = "INDUCTION_REQUIRED"
FEEDBACK = "INDUCTION_FEEDBACK_REQUIRED"


def _assignment_requirement(db: Session, assignment: InductionAssignment, now: datetime, alert: bool) -> dict | None:
    """What this one assignment needs now, or None (completed, or archived before it started)."""
    status = assignment.status
    induction = assignment.induction
    if status == InductionAssignmentStatus.COMPLETED:
        return None
    base = {"assignment_id": str(assignment.id), "induction_id": str(induction.id), "induction_name": induction.name}
    if status == InductionAssignmentStatus.FEEDBACK_PENDING:
        attempt_id = db.scalar(select(InductionAttempt.id).where(InductionAttempt.assignment_id == assignment.id))
        return {**base, "kind": "FEEDBACK", "attempt_id": str(attempt_id) if attempt_id else None}
    if status == InductionAssignmentStatus.IN_PROGRESS:
        attempt_id = db.scalar(select(InductionAttempt.id).where(InductionAttempt.assignment_id == assignment.id, InductionAttempt.status == AttemptStatus.IN_PROGRESS))
        return {**base, "kind": "ASSESSMENT", "in_progress": True, "attempt_id": str(attempt_id) if attempt_id else None}
    if induction.status == InductionStatus.ARCHIVED:
        return None
    ready = configuration.readiness(db, induction.id)
    if not ready["ready"]:
        if alert:
            _alert_not_ready(db, induction.id, induction.name, ready, now)
        return {**base, "kind": "UNAVAILABLE", "reason": "INDUCTION_NOT_READY"}
    return {**base, "kind": "ASSESSMENT", "in_progress": False, "attempt_id": None}


def requirements(db: Session, employee_id: uuid.UUID, now: datetime, alert: bool = False) -> list[dict]:
    """Every unfinished induction's requirement, in queue order. Finalises attempts whose time ran out first, so an
    expired assessment counts as submitted (its feedback is then owed)."""
    if db.scalar(select(InductionAssignment.id).where(InductionAssignment.employee_id == employee_id, InductionAssignment.status != InductionAssignmentStatus.COMPLETED).limit(1)) is None:
        return []
    engine.finalise_expired(db, employee_id, now)
    found = (_assignment_requirement(db, a, now, alert) for a in engine.own_assignments(db, employee_id))
    return [r for r in found if r is not None]


def requirement(db: Session, employee_id: uuid.UUID, now: datetime, alert: bool = False) -> dict | None:
    """What the employee must do for their inductions now, or None. `kind` is ASSESSMENT, FEEDBACK or UNAVAILABLE
    (assigned but not startable: shown, never blocking). `pending` counts the inductions still required, this one
    included, and `queue` lists them in order, so the screens can say what comes next."""
    found = requirements(db, employee_id, now, alert)
    required = [r for r in found if r["kind"] != "UNAVAILABLE"]
    chosen = (required or found or [None])[0]
    if chosen is None:
        return None
    queue = [{"assignment_id": r["assignment_id"], "induction_name": r["induction_name"], "kind": r["kind"]} for r in required]
    return {**chosen, "pending": len(required), "queue": queue}


def blocking_code(db: Session, employee_id: uuid.UUID, now: datetime) -> str | None:
    found = requirement(db, employee_id, now)
    if found is None or found["kind"] == "UNAVAILABLE":
        return None
    return ASSESSMENT if found["kind"] == "ASSESSMENT" else FEEDBACK


def _alert_not_ready(db: Session, induction_id: uuid.UUID, name: str, ready: dict, now: datetime) -> None:
    from app.modules.notifications.service import notify_roles

    problems = ready["assessment"]["problems"] + ready["feedback"]["problems"]
    tab = "assessment" if not ready["assessment"]["ready"] else "feedback"
    notify_roles(
        db,
        ("LD_ADMIN",),
        "INDUCTION_NOT_READY",
        f"{name[:150]}: induction assessment is not ready",
        f"An employee is waiting to take the {name} assessment, but its configuration is incomplete. " + " ".join(problems),
        f"/lnd/induction/{induction_id}?tab={tab}",
        f"induction-not-ready:{induction_id}:{now.date().isoformat()}",
        now,
    )


def _summary(db: Session, assignment: InductionAssignment) -> dict:
    attempt = engine.attempt_of(db, assignment.id)
    return {
        "assignment_id": str(assignment.id),
        "induction": {"id": str(assignment.induction.id), "name": assignment.induction.name, "description": assignment.induction.description},
        "batch_label": batch_label(assignment.batch),
        "status": assignment.status,
        "assigned_at": iso(assignment.assigned_at),
        "completed_at": iso(assignment.completed_at),
        "attempt": {"id": str(attempt.id), "status": attempt.status, "result_status": attempt.result_status, "submitted_at": iso(attempt.submitted_at)} if attempt else None,
    }


def employee_state(db: Session, employee_id: uuid.UUID, now: datetime, assignment_id: uuid.UUID | None = None) -> dict:
    """The employee's inductions, for their Induction page and the gate screens. The top-level fields describe one
    induction: the one asked for (assignment_id, the employee's own only), else the one the gate requires now, else
    the first unfinished or the most recently completed. `inductions` lists all of them in queue order."""
    found = requirement(db, employee_id, now, alert=True)
    if assignment_id is None and found is not None:
        assignment_id = uuid.UUID(found["assignment_id"])
    assignment = engine.own_assignment(db, employee_id, assignment_id)
    if assignment is None:
        return {"assigned": False, "inductions": [], "pending": 0}
    db.refresh(assignment)
    own = found if found is not None and found["assignment_id"] == str(assignment.id) else None
    if own is None and assignment.status != InductionAssignmentStatus.COMPLETED:
        own = _assignment_requirement(db, assignment, now, alert=False)
    attempt = engine.attempt_of(db, assignment.id)
    settings = configuration.current_settings(db, assignment.induction_id)
    facts = None
    if attempt is not None:
        snap = attempt.config_snapshot
        facts = {"question_count": snap["question_count"], "duration_seconds": snap["duration_seconds"], "pass_mark_percent": float(snap["pass_mark_percent"]), "violation_limit": snap["violation_limit"], "require_fullscreen": bool(snap["require_fullscreen"])}
    elif settings is not None:
        facts = {"question_count": len(configuration.active_questions(db, assignment.induction_id)), "duration_seconds": settings.duration_seconds, "pass_mark_percent": float(settings.pass_mark_percent), "violation_limit": settings.violation_limit, "require_fullscreen": settings.require_fullscreen}
    induction = assignment.induction
    return {
        "assigned": True,
        "assignment_id": str(assignment.id),
        "status": assignment.status,
        "induction": {"id": str(induction.id), "name": induction.name, "description": induction.description},
        "assessment_title": engine.assessment_title(induction),
        "batch_label": batch_label(assignment.batch),
        "assigned_at": iso(assignment.assigned_at),
        "completed_at": iso(assignment.completed_at),
        "ready": own is None or own["kind"] != "UNAVAILABLE",
        "requirement": own["kind"] if own else None,
        "facts": facts,
        "attempt": {"id": str(attempt.id), "status": attempt.status, "result_status": attempt.result_status, "submitted_at": iso(attempt.submitted_at), "expires_at": iso(attempt.expires_at)} if attempt else None,
        "active_attempt_id": str(attempt.id) if attempt and attempt.status == AttemptStatus.IN_PROGRESS else None,
        # Every induction of the employee, and how many are still required (this one included when it is).
        "pending": found["pending"] if found else 0,
        "inductions": [_summary(db, a) for a in engine.own_assignments(db, employee_id)],
    }
