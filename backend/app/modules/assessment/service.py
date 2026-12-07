"""Backend-controlled examination engine: selection, timing, saving, scoring and retakes.

The browser never decides eligibility, time, marks or pass/fail.
"""
import random
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from fractions import Fraction

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.audit import record_audit
from app.core.clock import utcnow
from app.core.enums import (
    VIOLATION_EVENT_TYPES,
    AssessmentType,
    AttemptStatus,
    Difficulty,
    ObligationStatus,
    QuestionStatus,
    ResultStatus,
    RetrainingFlag,
    SecurityEventType,
    SubmissionReason,
    TrainingStatus,
)
from app.core.errors import ApiError, conflict, not_found, validation
from app.core.responses import display_percent
from app.models import (
    AssessmentAttempt,
    AssessmentConfig,
    AssessmentObligation,
    AttemptAnswer,
    AttemptQuestion,
    AttemptSecurityEvent,
    Question,
    QuestionAnswerKey,
    QuestionTrainingTag,
    RefresherAcknowledgement,
)
from app.modules.notifications.service import notify_employee, notify_roles
from app.modules.training.locks import hold_training

# Signals within this window, or while the employee has not returned, are one incident (SC-2L-106).
INCIDENT_MERGE_SECONDS = 2


# ---------- Question pool ----------

TEST_TYPE_LABEL = {AssessmentType.PRE_TEST: "pre-test", AssessmentType.POST_TEST: "post-test"}


def link_serves(test_type: str | None, assessment_type: str) -> bool:
    """Whether a question link may supply this test. An unclassified (legacy) link keeps serving both tests."""
    return test_type is None or test_type == assessment_type


def link_serves_clause(assessment_type: str):
    """link_serves() as a SQL condition on QuestionTrainingTag. The two must always agree."""
    return or_(QuestionTrainingTag.test_type.is_(None), QuestionTrainingTag.test_type == assessment_type)


@dataclass(frozen=True)
class DepartmentScope:
    """The department pool one employee draws from in a department-wise training.

    department_id None means the employee has no department recorded: their pool is empty, never another department's
    and never the questions without a department. Legacy (non-department-wise) trainings use no scope at all (None).
    """

    department_id: uuid.UUID | None
    name: str | None = None

    @property
    def key(self) -> str:
        return str(self.department_id) if self.department_id else "NONE"

    @property
    def label(self) -> str:
        return self.name or "Employees without a department"

    def serves(self, question: Question) -> bool:
        return self.department_id is not None and question.department_id == self.department_id


def employee_scope(training, employee) -> DepartmentScope | None:
    """The employee's pool scope for this training, read now: None for a training that is not department-wise."""
    if not training.department_wise_questions:
        return None
    department = employee.department
    return DepartmentScope(employee.department_id, department.name if department else None)


def scope_cache_key(scope: DepartmentScope | None) -> str:
    return scope.key if scope is not None else "ALL"


def eligible_questions(db: Session, training_id: uuid.UUID, assessment_type: str, scope: DepartmentScope | None = None) -> list[Question]:
    """Active questions this training's pre-test or post-test may draw. Never another test type's questions.
    With a department scope, only that department's questions: never another department's, never ones without one."""
    query = (
        select(Question)
        .join(QuestionTrainingTag, QuestionTrainingTag.question_id == Question.id)
        .options(selectinload(Question.options), selectinload(Question.competency))
        .where(QuestionTrainingTag.training_id == training_id, link_serves_clause(assessment_type), Question.status == QuestionStatus.ACTIVE)
    )
    if scope is not None:
        if scope.department_id is None:
            return []
        query = query.where(Question.department_id == scope.department_id)
    return list(db.scalars(query))


def answer_keys(db: Session, question_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    keys: dict[uuid.UUID, list[str]] = {}
    for question_id, option_id in db.execute(
        select(QuestionAnswerKey.question_id, QuestionAnswerKey.option_id).where(QuestionAnswerKey.question_id.in_(question_ids))
    ):
        keys.setdefault(question_id, []).append(str(option_id))
    return keys


# Suggested questions per attempt for a new configuration: min(this, eligible questions).
SUGGESTED_QUESTIONS_PER_ATTEMPT = 10
EXAMPLE_CODES = 5


def _links(db: Session, training_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[tuple[Question, str | None]]]:
    """Every question linked to these trainings, with the test type of its link, in question-code order."""
    links: dict[uuid.UUID, list[tuple[Question, str | None]]] = {t: [] for t in training_ids}
    if training_ids:
        rows = db.execute(
            select(QuestionTrainingTag.training_id, QuestionTrainingTag.test_type, Question)
            .join(Question, Question.id == QuestionTrainingTag.question_id)
            .options(selectinload(Question.options))
            .where(QuestionTrainingTag.training_id.in_(training_ids))
            .order_by(Question.question_code)
        ).all()
        for training_id, test_type, question in rows:
            links[training_id].append((question, test_type))
    return links


class PoolData:
    """Linked questions (with options, and each link's test type) and answer keys for several trainings, read in
    three queries. Lets list pages report every training's pre-test and post-test pools without one round of
    queries per training."""

    def __init__(self, db: Session, training_ids: list[uuid.UUID]) -> None:
        self.links = _links(db, training_ids)
        active = {q.id for links in self.links.values() for q, _ in links if q.status == QuestionStatus.ACTIVE}
        self.keys = answer_keys(db, list(active)) if active else {}


def pool_report(db: Session, training_id: uuid.UUID, question_count: int | None = None, difficulty_mix: dict[str, int] | None = None, pools: PoolData | None = None, *, assessment_type: str, scope: DepartmentScope | None = None) -> dict:
    """Describes one test's question pool for a training and, given a configuration, whether it can run (BR §7, §20.4).

    Eligible means: linked to this training for this test type (or by an unclassified legacy link), Active, has
    an answer key and has at least two options. The same rule decides what start_attempt may draw, so this report
    and the engine always agree. Questions linked only for the other test type are reported, never counted.
    `pools` supplies already-loaded data for list pages; the result is identical.
    `scope` (department-wise trainings) narrows the pool to one department's questions, exactly as start_attempt does.
    """
    if pools is not None and training_id in pools.links:
        links, keys = pools.links[training_id], pools.keys
    else:
        links, keys = _links(db, [training_id])[training_id], None
    if scope is not None:
        links = [(q, test_type) for q, test_type in links if scope.serves(q)]
    linked = [q for q, test_type in links if link_serves(test_type, assessment_type)]
    unclassified = {q.id for q, test_type in links if test_type is None}
    other_test_type = sum(1 for _, test_type in links if not link_serves(test_type, assessment_type))
    active = [q for q in linked if q.status == QuestionStatus.ACTIVE]
    if keys is None:
        keys = answer_keys(db, [q.id for q in active]) if active else {}
    missing_key = [q for q in active if not keys.get(q.id)]
    few_options = [q for q in active if len(q.options) < 2]
    eligible = [q for q in active if keys.get(q.id) and len(q.options) >= 2]
    by_difficulty = {level.value: sum(1 for q in eligible if q.difficulty == level) for level in Difficulty}

    report: dict = {
        "training_id": str(training_id),
        "assessment_type": assessment_type,
        "linked_total": len(linked),
        "active": len(active),
        "inactive": len(linked) - len(active),
        "missing_answer_key": len(missing_key),
        "missing_answer_key_codes": [q.question_code for q in missing_key[:EXAMPLE_CODES]],
        "insufficient_options": len(few_options),
        "insufficient_options_codes": [q.question_code for q in few_options[:EXAMPLE_CODES]],
        "eligible": len(eligible),
        "eligible_by_difficulty": by_difficulty,
        # Eligible through a legacy link that has no test type yet, so it also counts for the other test.
        "eligible_unclassified": sum(1 for q in eligible if q.id in unclassified),
        # Linked to this training only for the other test type: never drawn for this one.
        "other_test_type": other_test_type,
        "suggested_question_count": min(SUGGESTED_QUESTIONS_PER_ATTEMPT, len(eligible)),
        "required": None,
        "shortfall": None,
        "difficulty_mix": difficulty_mix or None,
        "mix_total": None,
        "difficulty_shortfalls": [],
        "reason": None,
        "ready": None,
        "department_wise": scope is not None,
        "department_id": str(scope.department_id) if scope is not None and scope.department_id else None,
        "department_name": scope.label if scope is not None else None,
    }
    if question_count is None:
        return report

    report["required"] = question_count
    report["shortfall"] = max(0, question_count - len(eligible))
    reasons = []
    if scope is not None and scope.department_id is None:
        reasons.append("NO_DEPARTMENT")
    if report["shortfall"]:
        reasons.append("INSUFFICIENT_POOL")
    if difficulty_mix:
        report["mix_total"] = sum(difficulty_mix.values())
        if report["mix_total"] != question_count:
            reasons.append("MIX_TOTAL")
        for level in Difficulty:
            wanted = difficulty_mix.get(level.value, 0)
            if wanted > by_difficulty[level.value]:
                report["difficulty_shortfalls"].append({"difficulty": level.value, "available": by_difficulty[level.value], "required": wanted, "shortfall": wanted - by_difficulty[level.value]})
        if report["difficulty_shortfalls"]:
            reasons.append("INSUFFICIENT_DIFFICULTY")
    report["reason"] = reasons[0] if reasons else None
    report["reasons"] = reasons
    report["ready"] = not reasons
    return report


def pool_message(report: dict, training_title: str) -> str:
    """A plain-language explanation for L&D of why a configuration cannot be saved or activated."""
    if report.get("reason") == "NOT_CONFIGURED":
        return f"{training_title} has no assessment configuration yet. Open Assessment Configuration and save one first."
    if report.get("departments") is not None:  # A department-wise training's summary: one sentence per short department.
        short = [d for d in report["departments"] if d.get("ready") is False]
        mix = [f"The difficulty counts total {report['mix_total']}, but questions per attempt is {report['required']}."] if "MIX_TOTAL" in report.get("reasons", []) else []
        return " ".join(mix + [pool_message(d, training_title) for d in short]) or "Every department's question pool satisfies this configuration."
    parts = []
    eligible, required = report["eligible"], report["required"]
    test = TEST_TYPE_LABEL.get(report.get("assessment_type"), "assessment")
    reasons = report.get("reasons", [])
    if "NO_DEPARTMENT" in reasons:
        return (
            f"{training_title} uses department-wise questions, but no department is recorded for this employee, so no {test} "
            "questions can be drawn. Record the employee's department in Employee Assignments."
        )
    department = report.get("department_name") if report.get("department_wise") else None
    owner = f"{training_title} has" if department is None else f"{department} has"
    where = "" if department is None else f" for {training_title}"
    noun = f"{test} question" if eligible == 1 else f"{test} questions"
    if "INSUFFICIENT_POOL" in reasons:
        if eligible == 0:
            parts.append(f"{owner} no eligible active {test} questions{where}. Add or import {department + ' ' if department else ''}{test} questions for this training.")
        else:
            parts.append(f"{owner} {eligible} eligible active {noun}{where}, but the {test} requires {required}. Add {report['shortfall']} more{' ' + department + ' questions' if department else ''} or reduce questions per attempt to {eligible}.")
    if "MIX_TOTAL" in reasons:
        parts.append(f"The difficulty counts total {report['mix_total']}, but questions per attempt is {required}.")
    for gap in report.get("difficulty_shortfalls", []):
        prefix = f"{department} " if department else ""
        parts.append(f"{prefix}{gap['difficulty'].title()}: {gap['available']} available, {gap['required']} required.")
    return " ".join(parts) or "The active question pool cannot satisfy this configuration."


def pool_problem(db: Session, config: AssessmentConfig, pools: "PoolData | None" = None, scope: DepartmentScope | None = None) -> dict | None:
    """Explains why a configuration cannot run (for one department's employees, given a scope), or returns None when
    it can (BR §20.4)."""
    report = pool_report(db, config.training_id, config.question_count, config.difficulty_mix, pools, assessment_type=config.assessment_type, scope=scope)
    return None if report["ready"] else report


GENERIC_UNAVAILABLE = "This assessment cannot start yet because its question pool is incomplete. L&D has been notified, and you can keep using TrainCheck until it is ready."
UNAVAILABLE_TAIL = "L&D has been notified, and you can keep using TrainCheck until it is ready."


def unavailable_message(report: dict | None) -> str:
    """What the employee is told when their assessment cannot start. Department-wise pools name the department and
    the gap; a legacy pool keeps the original wording."""
    if not report or not report.get("department_wise"):
        return GENERIC_UNAVAILABLE
    reasons = report.get("reasons", [])
    if "NO_DEPARTMENT" in reasons:
        return f"This assessment cannot start yet because no department is recorded for you, and this training gives each department its own questions. {UNAVAILABLE_TAIL}"
    department = report.get("department_name")
    if "INSUFFICIENT_POOL" in reasons:
        return f"This assessment cannot start yet because the {department} question pool has {report['eligible']} of the {report['required']} questions it needs. {UNAVAILABLE_TAIL}"
    if report.get("difficulty_shortfalls"):
        gaps = ", ".join(f"{g['available']} of {g['required']} {g['difficulty'].title()}" for g in report["difficulty_shortfalls"])
        return f"This assessment cannot start yet because the {department} question pool does not have enough questions of each difficulty ({gaps}). {UNAVAILABLE_TAIL}"
    return f"This assessment cannot start yet because the {department} question pool is incomplete. {UNAVAILABLE_TAIL}"


def obligation_pool_problem(db: Session, obligation: AssessmentObligation, pools: "PoolData | None" = None) -> dict | None:
    """pool_problem for one employee's assessment, in their department's pool when the training is department-wise."""
    return pool_problem(db, obligation.config, pools, employee_scope(obligation.training, obligation.employee))


# ---------- Department-wise trainings ----------

def relevant_scopes(db: Session, training) -> list[DepartmentScope]:
    """The department pools a department-wise training must be checked for: the departments of its assigned
    (non-cancelled) employees, then the departments it targets, and "no department" when an assigned employee has none.
    Name order, so reports are stable."""
    from app.core.enums import EnrolmentStatus
    from app.models import Department, Employee, Enrolment

    rows = db.execute(
        select(Employee.department_id, Department.name)
        .join(Enrolment, Enrolment.employee_id == Employee.id)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(Enrolment.training_id == training.id, Enrolment.enrolment_status != EnrolmentStatus.CANCELLED)
        .distinct()
    ).all()
    found: dict[uuid.UUID | None, str | None] = {department_id: name for department_id, name in rows}
    for department in training.departments:
        found.setdefault(department.id, department.name)
    named = sorted(((i, n) for i, n in found.items() if i is not None), key=lambda item: ((item[1] or "").casefold(), str(item[0])))
    scopes = [DepartmentScope(i, n) for i, n in named]
    if None in found:
        scopes.append(DepartmentScope(None))
    return scopes


def department_pools(db: Session, training, question_count: int | None, difficulty_mix: dict[str, int] | None, pools: "PoolData | None" = None, *, assessment_type: str) -> list[dict]:
    return [pool_report(db, training.id, question_count, difficulty_mix, pools, assessment_type=assessment_type, scope=s) for s in relevant_scopes(db, training)]


def training_pool_report(db: Session, training, question_count: int | None = None, difficulty_mix: dict[str, int] | None = None, pools: "PoolData | None" = None, *, assessment_type: str) -> dict:
    """The pool report shown to L&D for a training. A department-wise training adds one report per relevant
    department ("departments"); it is ready when every one of them is, and a short department is named. Its overall
    counts cover only department-tagged questions, the ones it can ever draw. Scheduling and starting never use this
    summary: each employee is checked against their own department's pool, so a ready department is never blocked by
    a short one."""
    if not training.department_wise_questions:
        return pool_report(db, training.id, question_count, difficulty_mix, pools, assessment_type=assessment_type)
    departments = department_pools(db, training, question_count, difficulty_mix, pools, assessment_type=assessment_type)
    report = pool_report(db, training.id, None, difficulty_mix, pools, assessment_type=assessment_type)
    if pools is not None and training.id in pools.links:
        links = pools.links[training.id]
    else:
        links = _links(db, [training.id])[training.id]
    tagged = {q.id for q, _ in links if q.department_id is not None}
    untagged = sum(1 for q, test_type in links if q.department_id is None and link_serves(test_type, assessment_type) and q.status == QuestionStatus.ACTIVE)
    report.update(
        {
            "department_wise": True,
            "departments": departments,
            # Active questions linked for this test that have no department: never drawn while the mode is on.
            "without_department": untagged,
            "eligible": sum(d["eligible"] for d in departments) if departments else 0,
            "tagged_questions": len(tagged),
            "suggested_question_count": min([SUGGESTED_QUESTIONS_PER_ATTEMPT, *[d["eligible"] for d in departments if d["department_id"]]]) if departments else SUGGESTED_QUESTIONS_PER_ATTEMPT,
        }
    )
    if question_count is None:
        return report
    short = [d for d in departments if not d["ready"]]
    mix_total = sum(difficulty_mix.values()) if difficulty_mix else None
    reasons = ["MIX_TOTAL"] if mix_total is not None and mix_total != question_count else []
    if short:
        reasons.append("DEPARTMENT_POOL_INSUFFICIENT")
    report.update(
        {
            "required": question_count,
            "shortfall": max((d["shortfall"] or 0 for d in departments), default=0),
            "mix_total": mix_total,
            "short_departments": [d["department_name"] for d in short],
            "ready_departments": [d["department_name"] for d in departments if d["ready"]],
            "reason": reasons[0] if reasons else None,
            "reasons": reasons,
            "ready": not reasons,
        }
    )
    return report


def _select_questions(db: Session, config: AssessmentConfig, keys: dict[uuid.UUID, list[str]], rng: random.Random, scope: DepartmentScope | None = None) -> list[Question]:
    pool = [q for q in eligible_questions(db, config.training_id, config.assessment_type, scope) if keys.get(q.id) and len(q.options) >= 2]
    if config.difficulty_mix:
        chosen: list[Question] = []
        for level in Difficulty:
            candidates = [q for q in pool if q.difficulty == level]
            chosen.extend(rng.sample(candidates, config.difficulty_mix.get(level.value, 0)))
    else:
        chosen = rng.sample(pool, config.question_count)
    if config.shuffle_questions:
        rng.shuffle(chosen)
    else:
        chosen.sort(key=lambda q: q.question_code)
    return chosen


def _config_snapshot(config: AssessmentConfig) -> dict:
    return {
        "config_id": str(config.id),
        "version": config.version,
        "assessment_type": config.assessment_type,
        "question_count": config.question_count,
        "duration_seconds": config.duration_seconds,
        "pass_mark_percent": str(config.pass_mark_percent),
        "max_attempts": config.max_attempts,
        "show_explanations": config.show_explanations,
        "violation_limit": config.violation_limit,
        "require_fullscreen": config.require_fullscreen,
    }


# ---------- Starting ----------

def counted_attempts(obligation: AssessmentObligation) -> int:
    return sum(1 for a in obligation.attempts if a.status != AttemptStatus.CANCELLED)


def get_own_obligation(db: Session, obligation_id: uuid.UUID, employee_id: uuid.UUID) -> AssessmentObligation:
    obligation = db.get(AssessmentObligation, obligation_id)
    if obligation is None or obligation.employee_id != employee_id:
        raise not_found()
    return obligation


def start_attempt(db: Session, obligation: AssessmentObligation, acknowledged: bool, now: datetime | None = None, rng: random.Random | None = None) -> AssessmentAttempt:
    """Starts the one allowed attempt, or returns the attempt already running on any device."""
    now = now or utcnow()
    rng = rng or random.SystemRandom()
    hold_training(db, obligation.training_id)  # Before any row lock (training.locks): deletion never interleaves.
    db.execute(select(AssessmentObligation.id).where(AssessmentObligation.id == obligation.id).with_for_update())
    db.refresh(obligation)

    active = db.scalar(
        select(AssessmentAttempt).where(
            AssessmentAttempt.employee_id == obligation.employee_id,
            AssessmentAttempt.training_id == obligation.training_id,
            AssessmentAttempt.status == AttemptStatus.IN_PROGRESS,
        )
    )
    if active is not None:
        if active.expires_at > now:
            if active.obligation_id != obligation.id:
                raise conflict("ACTIVE_ATTEMPT_EXISTS", "Finish your other attempt for this training first.")
            return active
        finalise_attempt(db, active.id, now=now)
        db.flush()
        db.refresh(obligation)

    if obligation.training.status == TrainingStatus.ARCHIVED:
        raise conflict("TRAINING_ARCHIVED", "This training has been archived, so its assessment is no longer available.")
    if obligation.assessment_type == AssessmentType.POST_TEST:
        if obligation.status in (ObligationStatus.COMPLETED, ObligationStatus.WAIVED, ObligationStatus.CANCELLED):
            raise conflict("ASSESSMENT_NOT_DUE", "This assessment is already finished.")
        if obligation.status == ObligationStatus.RETAKE_PENDING:
            # Each re-attempt waits for L&D to authorise it (approve-retake); no request can open it earlier.
            raise conflict("RETAKE_NOT_AUTHORISED", "Your next attempt opens once L&D authorises it.")
        if obligation.due_at is None or obligation.due_at > now:
            raise conflict("ASSESSMENT_NOT_DUE", "This assessment is not open yet.")
    elif obligation.status != ObligationStatus.DUE:
        raise conflict("ASSESSMENT_NOT_DUE", "This pre-test is not available.")

    config = obligation.config
    # Department-wise trainings: the employee's department as it is now. A running attempt never reaches this point
    # (it was returned above), so its saved questions stay as drawn even if the department changed since.
    scope = employee_scope(obligation.training, obligation.employee)
    problem = pool_problem(db, config, scope=scope)
    if problem:
        # Never silently run a shorter or differently weighted assessment, and never fill a department's pool from
        # another department. An unavailable post-test does not block the gate, and L&D is alerted.
        raise ApiError(422, "QUESTION_POOL_INSUFFICIENT", unavailable_message(problem), problem)

    if obligation.assessment_type == AssessmentType.POST_TEST:
        queue = _head_of_queue(db, obligation.employee_id, now)
        if queue and queue != obligation.id:
            raise conflict("ASSESSMENT_NOT_NEXT", "Complete your earlier assessment first.")

    if not acknowledged:
        raise validation("Confirm that you have read and understood the instructions.")

    if counted_attempts(obligation) >= config.max_attempts:
        raise conflict("MAX_ATTEMPTS_REACHED", "All attempts for this assessment have been used.")

    questions_keys = answer_keys(db, [q.id for q in eligible_questions(db, config.training_id, config.assessment_type, scope)])
    chosen = _select_questions(db, config, questions_keys, rng, scope)
    snapshot = _config_snapshot(config)
    if scope is not None:
        snapshot.update({"department_wise_questions": True, "department_id": str(scope.department_id), "department_name": scope.name})
    attempt = AssessmentAttempt(
        obligation_id=obligation.id,
        employee_id=obligation.employee_id,
        training_id=obligation.training_id,
        assessment_type=obligation.assessment_type,
        attempt_number=counted_attempts(obligation) + 1,
        status=AttemptStatus.IN_PROGRESS,
        started_at=now,
        expires_at=now + timedelta(seconds=config.duration_seconds),
        config_snapshot=snapshot,
        acknowledged_at=now,
    )
    db.add(attempt)
    try:
        db.flush()
    except IntegrityError as exc:
        # The partial unique index caught a concurrent start. Report it; the client resumes.
        db.rollback()
        raise conflict("ACTIVE_ATTEMPT_EXISTS", "Your assessment is already open. Resume the current attempt.") from exc

    for order, question in enumerate(chosen, start=1):
        options = list(question.options)
        if config.shuffle_options and question.randomise_options:
            rng.shuffle(options)
        db.add(
            AttemptQuestion(
                attempt_id=attempt.id,
                question_id=question.id,
                question_version=question.version,
                display_order=order,
                question_text_snapshot=question.question_text,
                question_type_snapshot=question.question_type,
                topic_snapshot=question.topic,
                competency_snapshot=question.competency.name if question.competency else None,
                difficulty_snapshot=question.difficulty,
                language_snapshot=question.language,
                options_snapshot=[{"option_id": str(o.id), "label": chr(65 + i), "text": o.option_text} for i, o in enumerate(options)],
                marks_snapshot=question.marks,
                answer_key_snapshot=questions_keys[question.id],
                explanation_snapshot=question.explanation,
            )
        )
    obligation.status = ObligationStatus.IN_PROGRESS if obligation.assessment_type == AssessmentType.POST_TEST else obligation.status
    db.flush()
    return attempt


def _head_of_queue(db: Session, employee_id: uuid.UUID, now: datetime) -> uuid.UUID | None:
    from app.modules.assessment.gate import blocking_obligations

    queue = blocking_obligations(db, employee_id, now)
    return queue[0].id if queue else None


# ---------- During an attempt ----------

def get_own_attempt(db: Session, attempt_id: uuid.UUID, employee_id: uuid.UUID) -> AssessmentAttempt:
    attempt = db.get(AssessmentAttempt, attempt_id)
    if attempt is None or attempt.employee_id != employee_id:
        raise not_found()  # Same response whether it exists or not (SEC-001).
    return attempt


def require_open(db: Session, attempt: AssessmentAttempt, now: datetime) -> None:
    if attempt.status != AttemptStatus.IN_PROGRESS:
        raise conflict("ATTEMPT_ALREADY_SUBMITTED", "This attempt has been submitted. No more changes can be saved.", {"attempt_id": str(attempt.id)})
    if attempt.expires_at <= now:
        finalise_attempt(db, attempt.id, now=now)
        db.commit()
        raise conflict("ATTEMPT_ALREADY_SUBMITTED", "Time has expired. Your saved answers were submitted.", {"attempt_id": str(attempt.id)})


def _insert_answer(db: Session, answer: AttemptAnswer) -> bool:
    """Inserts a question's first answer row. False when another request created it meanwhile (the row is unique per
    question); the caller then re-reads and applies its change on top, instead of failing with a server error."""
    try:
        with db.begin_nested():
            db.add(answer)
            db.flush()
        return True
    except IntegrityError:
        return False


def save_answer(db: Session, attempt: AssessmentAttempt, attempt_question_id: uuid.UUID, selected: list[str], now: datetime | None = None, base_revision: int | None = None, op_id: str | None = None, _retried: bool = False) -> AttemptAnswer:
    """Idempotent: a retried save of the selection already stored changes nothing and succeeds.

    Compare-and-set: a save that names `base_revision` is accepted only while the stored answer is still at that
    revision, so an older window, another device or a delayed request cannot overwrite a newer answer. Without
    `base_revision` the save is unconditional, as before. Runs under the attempt row lock, after the deadline check.

    `op_id` identifies the save. The ID of the save that wrote the current revision is kept and reported on a
    conflict, so the page that sent it can tell its own save (whose reply it never got) from anyone else's.
    """
    now = now or utcnow()
    hold_training(db, attempt.training_id)
    db.execute(select(AssessmentAttempt.id).where(AssessmentAttempt.id == attempt.id).with_for_update())
    db.refresh(attempt)
    require_open(db, attempt, now)
    question = db.get(AttemptQuestion, attempt_question_id)
    if question is None or question.attempt_id != attempt.id:
        raise not_found()
    allowed = {o["option_id"] for o in question.options_snapshot}
    clean = list(dict.fromkeys(selected))
    if any(option not in allowed for option in clean):
        raise validation("That answer does not belong to this question.")
    if question.question_type_snapshot != "MCQ_MULTIPLE" and len(clean) > 1:
        raise validation("Select one answer for this question.")
    answer = _answer_for(db, question.id)
    current = list(answer.selected_option_ids) if answer else []
    revision = answer.revision if answer else 0
    if answer is not None and set(current) == set(clean):
        return answer  # Already stored (a retry, or a save whose reply was lost): nothing changes.
    if base_revision is not None and base_revision != revision:
        raise conflict(
            "ANSWER_CONFLICT",
            "This answer was changed in another window or on another device. The newer answer is kept.",
            {"selected_option_ids": current, "revision": revision, "op_id": answer.last_op_id if answer else None},
        )
    if answer is None:
        answer = AttemptAnswer(attempt_question_id=question.id, selected_option_ids=clean, saved_at=now, revision=revision + 1, last_op_id=op_id)
        if not _insert_answer(db, answer):
            if _retried:
                raise conflict("ANSWER_CONFLICT", "This answer was changed at the same moment elsewhere. Please choose again.")
            return save_answer(db, attempt, attempt_question_id, selected, now, base_revision, op_id, _retried=True)
    else:
        answer.selected_option_ids = clean
        answer.saved_at = now
        answer.revision = revision + 1
        answer.last_op_id = op_id
    db.flush()
    return answer


def _answer_for(db: Session, attempt_question_id: uuid.UUID) -> AttemptAnswer | None:
    return db.scalar(select(AttemptAnswer).where(AttemptAnswer.attempt_question_id == attempt_question_id))


def set_review_mark(db: Session, attempt: AssessmentAttempt, attempt_question_id: uuid.UUID, marked: bool, now: datetime | None = None) -> None:
    now = now or utcnow()
    # The same row lock as save_answer, re-reading the attempt it locked, so a mark and a save never race.
    hold_training(db, attempt.training_id)
    db.execute(select(AssessmentAttempt.id).where(AssessmentAttempt.id == attempt.id).with_for_update())
    db.refresh(attempt)
    require_open(db, attempt, now)
    question = db.get(AttemptQuestion, attempt_question_id)
    if question is None or question.attempt_id != attempt.id:
        raise not_found()
    answer = _answer_for(db, question.id)
    if answer is None and _insert_answer(db, AttemptAnswer(attempt_question_id=question.id, selected_option_ids=[], marked_for_review=marked, saved_at=now)):
        return
    answer = answer or _answer_for(db, question.id)  # Created meanwhile by a save: mark that row.
    answer.marked_for_review = marked
    db.flush()


def record_security_event(db: Session, attempt: AssessmentAttempt, event_type: str, now: datetime | None = None) -> dict:
    """The server decides what counts. Duplicate signals from one incident are merged (TC-SEC-003)."""
    now = now or utcnow()
    hold_training(db, attempt.training_id)
    db.execute(select(AssessmentAttempt.id).where(AssessmentAttempt.id == attempt.id).with_for_update())
    db.refresh(attempt)
    limit = int(attempt.config_snapshot["violation_limit"])

    def summary(counted: bool, final: bool = False) -> dict:
        return {"counted": counted, "violation_count": attempt.violation_count, "violation_limit": limit, "auto_submitted": final, "status": attempt.status}

    if attempt.status != AttemptStatus.IN_PROGRESS:
        return summary(False)
    if attempt.expires_at <= now:
        finalise_attempt(db, attempt.id, now=now)
        return summary(False)

    event = SecurityEventType(event_type)
    if event not in VIOLATION_EVENT_TYPES:
        # A lost connection is an interruption and never affects the violation count (TC-SEC-004).
        db.add(AttemptSecurityEvent(attempt_id=attempt.id, event_type=event, signals=[event.value], occurred_at=now))
        db.flush()
        return summary(False)

    last = db.scalar(
        select(AttemptSecurityEvent)
        .where(AttemptSecurityEvent.attempt_id == attempt.id, AttemptSecurityEvent.violation_number.is_not(None))
        .order_by(AttemptSecurityEvent.occurred_at.desc())
        .limit(1)
    )
    if last is not None and (now - last.occurred_at).total_seconds() < INCIDENT_MERGE_SECONDS:
        if event.value not in last.signals:
            last.signals = [*last.signals, event.value]
        db.flush()
        return summary(False)

    attempt.violation_count += 1
    db.add(AttemptSecurityEvent(attempt_id=attempt.id, event_type=event, signals=[event.value], violation_number=attempt.violation_count, occurred_at=now))
    db.flush()
    if attempt.violation_count >= limit:
        finalise_attempt(db, attempt.id, reason=SubmissionReason.VIOLATION_LIMIT, now=now)
        return summary(True, final=True)
    return summary(True)


# ---------- Scoring ----------

def is_pass(earned: Decimal, total: Decimal, pass_mark: Decimal) -> bool:
    """Exact comparison with no floating point or display rounding: 69.9 fails, 70 passes (BR §8.3)."""
    return Fraction(earned) * 100 >= Fraction(pass_mark) * Fraction(total)


def truncate_percent(earned: Decimal, total: Decimal) -> Decimal:
    exact = Fraction(earned) * 100 / Fraction(total)
    return (Decimal(exact.numerator) / Decimal(exact.denominator)).quantize(Decimal("0.000001"), rounding=ROUND_DOWN)


def finalise_attempt(db: Session, attempt_id: uuid.UUID, reason: SubmissionReason | None = None, now: datetime | None = None) -> AssessmentAttempt:
    """The only route to a result. Row-locked and idempotent: a repeat returns the same result."""
    now = now or utcnow()
    training_id = db.scalar(select(AssessmentAttempt.training_id).where(AssessmentAttempt.id == attempt_id))
    if training_id is None:
        raise not_found()
    hold_training(db, training_id)  # Before the attempt lock (training.locks); a no-op when the caller holds it.
    # populate_existing: a copy this session loaded before the lock (as every route does) is overwritten with the
    # locked row, so an attempt another request has just finalised is seen as finalised and is not scored again.
    attempt = db.scalar(select(AssessmentAttempt).where(AssessmentAttempt.id == attempt_id).with_for_update().execution_options(populate_existing=True))
    if attempt is None:
        raise not_found()
    if attempt.status != AttemptStatus.IN_PROGRESS:
        return attempt

    expired = now >= attempt.expires_at
    questions = db.scalars(select(AttemptQuestion).options(selectinload(AttemptQuestion.answer)).where(AttemptQuestion.attempt_id == attempt.id)).all()
    earned, total = Decimal(0), Decimal(0)
    for question in questions:
        total += question.marks_snapshot
        answer = question.answer
        selected = set(answer.selected_option_ids) if answer else set()
        correct = selected == set(question.answer_key_snapshot) and bool(selected)  # Exact-set match (MVP default).
        awarded = question.marks_snapshot if correct else Decimal(0)
        earned += awarded
        if answer is not None:
            answer.is_correct = correct
            answer.marks_awarded = awarded
    if total <= 0:
        raise ApiError(422, "QUESTION_POOL_INSUFFICIENT", "This attempt has no valid marks. Contact L&D.")

    passed = is_pass(earned, total, Decimal(attempt.config_snapshot["pass_mark_percent"]))
    attempt.status = AttemptStatus.TIMED_OUT if expired else AttemptStatus.SUBMITTED
    attempt.submitted_at = min(now, attempt.expires_at) if expired else now
    attempt.submission_reason = SubmissionReason.TIME_EXPIRED if expired else (reason or SubmissionReason.MANUAL)
    attempt.obtained_marks = earned
    attempt.total_marks = total
    attempt.score_percent = truncate_percent(earned, total)
    attempt.result_status = ResultStatus.PASSED if passed else ResultStatus.NOT_PASSED
    db.flush()
    _apply_outcome(db, attempt, passed, now)
    return attempt


def _apply_outcome(db: Session, attempt: AssessmentAttempt, passed: bool, now: datetime) -> None:
    obligation = db.get(AssessmentObligation, attempt.obligation_id)
    db.refresh(obligation, ["attempts"])
    if attempt.assessment_type == AssessmentType.PRE_TEST:
        obligation.status = ObligationStatus.COMPLETED
        obligation.completed_at = now
        obligation.outcome = attempt.result_status
        return
    title = obligation.training.title
    score = f"{display_percent(attempt.score_percent)}% (pass mark {display_percent(Decimal(attempt.config_snapshot['pass_mark_percent']))}%)"
    if passed:
        obligation.status = ObligationStatus.COMPLETED
        obligation.completed_at = now
        obligation.outcome = ResultStatus.PASSED
        if obligation.retraining_flag == RetrainingFlag.NEEDS_RETRAINING:
            obligation.retraining_flag = RetrainingFlag.RESOLVED
        notify_employee(db, attempt.employee_id, "ASSESSMENT_PASSED", f"Passed: {title}", f"You scored {score}.", f"/results/{attempt.id}", f"passed:{obligation.id}", now)
        return
    max_attempts = int(attempt.config_snapshot["max_attempts"])
    if counted_attempts(obligation) >= max_attempts:
        obligation.status = ObligationStatus.COMPLETED
        obligation.completed_at = now
        obligation.outcome = ResultStatus.NOT_PASSED
        obligation.retraining_flag = RetrainingFlag.NEEDS_RETRAINING
        _notify_final_failure(db, attempt, obligation, now)
        record_audit(db, None, "NEEDS_RETRAINING_FLAGGED", "assessment_obligation", obligation.id, after={"attempts": counted_attempts(obligation)})
    else:
        # The retake never opens by itself: L&D authorises each re-attempt (decision of 25 Nov 2026: no refresher
        # acknowledgement is required first; the refresher material stays available as guidance).
        obligation.status = ObligationStatus.RETAKE_PENDING
        obligation.outcome = ResultStatus.NOT_PASSED
        obligation.refresher_acknowledged_at = None
        obligation.retake_eligible_at = None
        used = counted_attempts(obligation)
        notify_employee(
            db,
            attempt.employee_id,
            "ASSESSMENT_NOT_PASSED",
            f"Not passed: {title}",
            f"You scored {score}. You have used {used} of {max_attempts} attempts. Review the refresher material; "
            "your next attempt opens once L&D authorises it.",
            f"/results/{attempt.id}",
            f"not-passed:{attempt.id}",
            now,
        )
        employee = obligation.employee
        notify_roles(
            db,
            ("LD_ADMIN",),
            "RETAKE_APPROVAL_REQUIRED",
            f"Re-attempt approval needed: {employee.full_name}",
            f"{employee.full_name} ({employee.employee_code}) did not pass attempt {used} of {max_attempts} for {title}. "
            "Authorise the re-attempt in Training Completion.",
            f"/lnd/completion/{obligation.training_id}",
            f"retake-approval:{obligation.id}:{used}",
            now,
        )


def _notify_final_failure(db: Session, attempt: AssessmentAttempt, obligation: AssessmentObligation, now: datetime) -> None:
    employee = obligation.employee
    title = f"Needs Re-training: {employee.full_name}"
    message = (
        f"{employee.full_name} ({employee.employee_code}) used all {counted_attempts(obligation)} attempts for "
        f"{obligation.training.title}. Assign re-training in Training Completion; the training must be completed again "
        "before a new assessment with fresh attempts opens."
    )
    key = f"final-failure:{obligation.id}"
    notify_roles(db, ("LD_ADMIN",), "FINAL_FAILURE", title, message, f"/lnd/completion/{obligation.training_id}", key, now)
    notify_employee(db, employee.id, "FINAL_FAILURE", f"{obligation.training.title}: Needs Re-training", "You have used all attempts. L&D will assign this training to you again. This is a learning follow-up, not a disciplinary record.", "/employee/assessments", key, now)


# ---------- Retakes and exceptions ----------

def acknowledge_refresher(db: Session, obligation: AssessmentObligation, now: datetime | None = None) -> None:
    now = now or utcnow()
    hold_training(db, obligation.training_id)
    from app.modules.assessment.gate import finished_attempts

    if not finished_attempts(obligation) or obligation.status not in (ObligationStatus.RETAKE_PENDING, ObligationStatus.DUE):
        raise conflict("REFRESHER_NOT_REQUIRED", "No refresher acknowledgement is needed right now.")
    if obligation.refresher_acknowledged_at is None:
        # Optional since 25 Nov 2026: recorded when given, but no longer needed before a re-attempt. L&D was already
        # asked to authorise the re-attempt when the attempt failed.
        obligation.refresher_acknowledged_at = now
        used = counted_attempts(obligation)
        db.add(RefresherAcknowledgement(obligation_id=obligation.id, employee_id=obligation.employee_id, attempts_at_time=used, acknowledged_at=now))


def first_and_best(db: Session, obligation_ids: list[uuid.UUID]) -> dict:
    """First, best and latest post-test scores for one or more cycles, kept separate (BR §9.7)."""
    attempts = db.scalars(
        select(AssessmentAttempt)
        .where(AssessmentAttempt.obligation_id.in_(obligation_ids), AssessmentAttempt.result_status.is_not(None))
        .order_by(AssessmentAttempt.submitted_at)
    ).all()
    if not attempts:
        return {"first": None, "best": None, "latest": None, "count": 0}
    return {
        "first": attempts[0].score_percent,
        "best": max(a.score_percent for a in attempts),
        "latest": attempts[-1].score_percent,
        "count": len(attempts),
    }


def active_config(db: Session, training_id: uuid.UUID, assessment_type: AssessmentType) -> AssessmentConfig | None:
    return db.scalar(
        select(AssessmentConfig).where(
            AssessmentConfig.training_id == training_id,
            AssessmentConfig.assessment_type == assessment_type,
            AssessmentConfig.is_active,
        )
    )


def next_config_version(db: Session, training_id: uuid.UUID, assessment_type: AssessmentType) -> int:
    current = db.scalar(
        select(func.max(AssessmentConfig.version)).where(AssessmentConfig.training_id == training_id, AssessmentConfig.assessment_type == assessment_type)
    )
    return (current or 0) + 1
