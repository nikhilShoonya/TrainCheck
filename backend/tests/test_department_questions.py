"""Department-wise questions: department imports, selection from the employee's own department pool, department
shortages, readiness and scheduling per department, and unchanged legacy behaviour.

All data is synthetic; the database is the disposable test PostgreSQL (tests/conftest.py)."""
import csv
import io
import random
import uuid
from datetime import timedelta

import pytest
from openpyxl import Workbook
from reportlab.pdfgen import canvas
from sqlalchemy import func, select

from app.core.enums import AssessmentType, ObligationStatus
from app.core.errors import ApiError
from app.models import (
    AssessmentAttempt,
    AssessmentConfig,
    AssessmentObligation,
    AttemptQuestion,
    Department,
    Employee,
    Enrolment,
    ImportJobRow,
    Question,
    QuestionTrainingTag,
)
from app.modules.assessment import service as assessment
from app.modules.assessment.gate import obligation_startable
from app.modules.imports import question_format as qf
from app.modules.training import service as training_service
from tests.conftest import NOW, authorise_reattempt, start, submit

FIELDS = [*qf.FIELDS, "department"]


# ---------- Synthetic organisation ----------

@pytest.fixture
def shoonya(world, db):
    """Departments HR, IT, Sales and CS, with one employee each and one without a department."""
    departments = {code: Department(code=code, name=name) for code, name in (("HR", "HR"), ("IT", "IT"), ("SALES", "Sales"), ("CS", "Customer Support"))}
    db.add_all(departments.values())
    db.flush()
    world.departments.update(departments)
    people = {code: world.person(f"D-{code}", f"dept-{code.lower()}@test.example", ["EMPLOYEE"], code) for code in departments}
    nobody = world.person("D-NONE", "nodept@test.example", ["EMPLOYEE"], "OPS")
    nobody.department_id = None
    db.commit()
    return {"departments": departments, "people": people, "nobody": nobody}


def department_training(world, db, code="SHOONYA", count=10, mix=None, department_wise=True, **config) -> object:
    training = world.training(code, questions=0, count=count, mix=mix, **config)
    training.department_wise_questions = department_wise
    db.commit()
    return training


def add_questions(world, db, training, department, n: int, prefix: str, difficulty: str = "EASY", test_type: str | None = None) -> list[Question]:
    made = []
    for i in range(n):
        question = world.question(training, f"{prefix}-{i + 1:02d}", difficulty=difficulty)
        question.department_id = department.id if department is not None else None
        made.append(question)
    db.flush()
    if test_type is not None:
        for question in made:
            db.get(QuestionTrainingTag, (question.id, training.id)).test_type = test_type
    db.commit()
    return made


def complete(world, db, employee, training) -> AssessmentObligation | None:
    enrolment = world.enrol(employee, training)
    training_service.record_completion(db, enrolment, NOW - timedelta(days=2), "MANUAL", None)
    db.commit()
    return db.scalar(select(AssessmentObligation).where(AssessmentObligation.enrolment_id == enrolment.id, AssessmentObligation.assessment_type == AssessmentType.POST_TEST))


def drawn(db, attempt_id) -> list[Question]:
    ids = db.scalars(select(AttemptQuestion.question_id).where(AttemptQuestion.attempt_id == uuid.UUID(str(attempt_id))).order_by(AttemptQuestion.display_order)).all()
    return [db.get(Question, i) for i in ids]


# ---------- Import helpers ----------

def row(question: str, department: str = "", /, **changes) -> dict[str, str]:
    values = {"question": question, "option_a": "Right", "option_b": "Wrong", "option_c": "Maybe", "option_d": "Never", "correct": "A", "topic": "Topic", "department": department}
    values.update(changes)
    return values


def csv_file(rows: list[dict[str, str]], header: list[str] | None = None) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    header = header or FIELDS
    writer.writerow(header)
    for values in rows:
        writer.writerow([values.get(h, "") for h in header])
    return buffer.getvalue().encode()


def validated(client, training, content: bytes, name="q.csv", test_type="POST_TEST") -> dict:
    response = client.post("/admin/imports", files={"file": (name, content)}, data={"import_type": "QUESTIONS", "training_id": str(training.id), "test_type": test_type})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def commit(client, job: dict) -> dict:
    response = client.post(f"/admin/imports/{job['id']}/commit")
    assert response.status_code == 200, response.text
    return response.json()["data"]


def statuses(job: dict) -> list[str]:
    return [r["status"] for r in job["rows"]]


def messages(job: dict, index: int) -> str:
    return " ".join(e["message"] for e in job["rows"][index]["errors"])


# ---------- Import: department resolution ----------

def test_departments_resolve_by_code_or_name_ignoring_case_and_spaces(world, db, client_for, shoonya):
    admin = client_for(world.admin)
    training = department_training(world, db)
    before = db.scalar(select(func.count()).select_from(Department))
    job = validated(admin, training, csv_file([row("Q one?", "  sales "), row("Q two?", "SALES"), row("Q three?", "hr"), row("Q four?", "customer   SUPPORT")]))
    assert statuses(job) == ["VALID"] * 4, job["rows"]
    assert [r["department"] for r in job["rows"]] == ["Sales", "Sales", "HR", "Customer Support"]
    assert not any(r["legacy"] for r in job["rows"])
    done = commit(admin, job)
    assert done["status"] == "COMPLETED"
    db.expire_all()
    stored = {q.question_text: q.department_id for q in db.scalars(select(Question))}
    assert stored == {"Q one?": shoonya["departments"]["SALES"].id, "Q two?": shoonya["departments"]["SALES"].id, "Q three?": shoonya["departments"]["HR"].id, "Q four?": shoonya["departments"]["CS"].id}
    # Still linked to the selected training, for the selected test only, and nobody was enrolled.
    links = db.scalars(select(QuestionTrainingTag)).all()
    assert {(link.training_id, link.test_type) for link in links} == {(training.id, "POST_TEST")}
    assert db.scalar(select(func.count()).select_from(Enrolment)) == 0
    assert db.scalar(select(func.count()).select_from(Department)) == before  # Never created.


def test_unknown_ambiguous_and_inactive_departments_are_row_errors(world, db, client_for, shoonya):
    admin = client_for(world.admin)
    db.add_all([Department(code="SUP1", name="Support"), Department(code="SUP2", name="Support"), Department(code="OLD", name="Old team", is_active=False)])
    db.commit()
    before = db.scalar(select(func.count()).select_from(Department))
    training = department_training(world, db)
    job = validated(admin, training, csv_file([row("Unknown?", "Marketing"), row("Ambiguous?", "support"), row("Inactive?", "OLD"), row("By code?", "sup2")]))
    assert statuses(job) == ["INVALID", "INVALID", "INVALID", "VALID"], job["rows"]
    assert "No department \"Marketing\" exists" in messages(job, 0) and "never creates" in messages(job, 0)
    assert "more than one department" in messages(job, 1) and "SUP1" in messages(job, 1) and "SUP2" in messages(job, 1)
    assert "inactive" in messages(job, 2)
    assert job["rows"][0]["errors"][0]["field"] == "department"
    assert db.scalar(select(func.count()).select_from(Department)) == before


def test_department_wise_training_rejects_blank_departments_and_legacy_training_keeps_them(world, db, client_for, shoonya):
    admin = client_for(world.admin)
    wise = department_training(world, db, "WISE")
    legacy = department_training(world, db, "LEGACY", department_wise=False)
    job = validated(admin, wise, csv_file([row("Blank?", ""), row("Named?", "IT")]))
    assert statuses(job) == ["INVALID", "VALID"]
    assert "department-wise" in messages(job, 0)
    # A file without the department column at all: every row needs one for a department-wise training.
    no_column = csv_file([row("Old file?")], header=qf.FIELDS)
    assert statuses(validated(admin, wise, no_column)) == ["INVALID"]
    # The legacy training accepts both old files and blank departments, as questions without a department.
    for content in (no_column, csv_file([row("Blank legacy?", "")])):
        legacy_job = validated(admin, legacy, content)
        assert statuses(legacy_job) == ["VALID"]
        assert legacy_job["rows"][0]["legacy"] is True and legacy_job["rows"][0]["department"] is None
        assert commit(admin, legacy_job)["status"] == "COMPLETED"
    db.expire_all()
    assert all(q.department_id is None for q in db.scalars(select(Question)))


def test_xlsx_and_pdf_files_carry_the_department(world, db, client_for, shoonya):
    admin = client_for(world.admin)
    training = department_training(world, db)
    workbook = Workbook()
    workbook.active.append(FIELDS)
    workbook.active.append(list(row("From Excel?", "Sales").values()))
    buffer = io.BytesIO()
    workbook.save(buffer)
    assert statuses(validated(admin, training, buffer.getvalue(), name="q.xlsx")) == ["VALID"]

    pdf_buffer = io.BytesIO()
    pdf = canvas.Canvas(pdf_buffer)
    y = 800
    for line in [f"{f}: {v}" for f, v in row("From PDF?", "IT").items()] + ["---"]:
        pdf.drawString(40, y, line)
        y -= 15
    pdf.showPage()
    pdf.save()
    job = validated(admin, training, pdf_buffer.getvalue(), name="q.pdf")
    assert statuses(job) == ["VALID"] and job["rows"][0]["department"] == "IT"


def test_templates_include_the_department_column(world, client_for):
    admin = client_for(world.admin)
    text = admin.get("/admin/imports/templates/QUESTIONS?format=csv").content.decode("utf-8-sig")
    assert text.splitlines()[0].split(",") == FIELDS
    assert admin.get("/admin/imports/templates/QUESTIONS?format=pdf").status_code == 200
    assert admin.get("/admin/imports/templates/QUESTIONS?format=xlsx").status_code == 200


def test_same_text_for_different_departments_is_never_merged(world, db, client_for, shoonya):
    admin = client_for(world.admin)
    training = department_training(world, db)
    legacy_twin = add_questions(world, db, training, None, 1, "LEG")[0]
    text = legacy_twin.question_text  # The same text already exists without a department.
    rows = [row(text, "Sales"), row(text, "HR")]
    job = validated(admin, training, csv_file(rows))
    assert statuses(job) == ["VALID", "VALID"], job["rows"]
    commit(admin, job)
    db.expire_all()
    owners = sorted(str(q.department_id) for q in db.scalars(select(Question).where(Question.question_text == text)))
    assert owners == sorted([str(shoonya["departments"]["SALES"].id), str(shoonya["departments"]["HR"].id), "None"])
    # Importing the file again: each row is a duplicate within its own department pool only.
    again = validated(admin, training, csv_file(rows))
    assert statuses(again) == ["DUPLICATE", "DUPLICATE"]
    assert "Sales Post-test" in messages(again, 0) and "HR Post-test" in messages(again, 1)
    # The same text twice for one department with a different answer is a conflict for that department.
    clash = validated(admin, training, csv_file([row("Fresh text?", "IT"), row("Fresh text?", "IT", correct="B"), row("Fresh text?", "CS")]))
    assert statuses(clash) == ["CONFLICT", "CONFLICT", "VALID"]


def test_old_previews_are_revalidated_once_the_training_is_department_wise(world, db, client_for, shoonya):
    admin = client_for(world.admin)
    training = department_training(world, db, department_wise=False)
    job = validated(admin, training, csv_file([row("Validated before?", "")]))
    # A preview validated before departments were read (payload format 3).
    for stored_row in db.scalars(select(ImportJobRow).where(ImportJobRow.import_job_id == uuid.UUID(job["id"]))):
        payload = {k: v for k, v in stored_row.payload.items() if not k.startswith("department")}
        stored_row.payload = {**payload, "format": qf.LEGACY_PAYLOAD_FORMAT}
    db.commit()
    assert admin.get(f"/admin/imports/{job['id']}").json()["data"]["needs_revalidation"] is False
    training.department_wise_questions = True
    db.commit()
    assert admin.get(f"/admin/imports/{job['id']}").json()["data"]["needs_revalidation"] is True
    refused = admin.post(f"/admin/imports/{job['id']}/commit")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "IMPORT_NEEDS_REVALIDATION"
    assert "department" in refused.json()["error"]["message"]


def test_a_blank_department_preview_is_refused_if_the_training_turns_department_wise(world, db, client_for, shoonya):
    admin = client_for(world.admin)
    training = department_training(world, db, department_wise=False)
    job = validated(admin, training, csv_file([row("Blank now?", ""), row("Named now?", "Sales")]))
    training.department_wise_questions = True
    db.commit()
    done = commit(admin, job)
    assert statuses(done) == ["INVALID", "IMPORTED"]
    assert "department-wise" in messages(done, 0)


# ---------- Selection ----------

def test_sales_employee_receives_ten_distinct_sales_questions_only(world, db, client_for, shoonya):
    training = department_training(world, db)
    pools = {code: add_questions(world, db, training, shoonya["departments"][code], 20, code) for code in ("HR", "IT", "SALES", "CS")}
    add_questions(world, db, training, None, 20, "NODEPT")  # Questions without a department are never drawn.
    for code, employee in shoonya["people"].items():
        obligation = complete(world, db, employee, training)
        attempt = start(client_for(employee), obligation.id)
        questions = drawn(db, attempt["attempt_id"])
        assert len(questions) == 10 and len({q.id for q in questions}) == 10
        assert {q.id for q in questions} <= {q.id for q in pools[code]}, code
        db.refresh(db.get(AssessmentAttempt, uuid.UUID(attempt["attempt_id"])))
        snapshot = db.get(AssessmentAttempt, uuid.UUID(attempt["attempt_id"])).config_snapshot
        assert snapshot["department_id"] == str(shoonya["departments"][code].id)


def test_random_selection_takes_ten_distinct_questions_from_twenty(world, db, shoonya):
    training = department_training(world, db)
    sales = add_questions(world, db, training, shoonya["departments"]["SALES"], 20, "SALES")
    config = assessment.active_config(db, training.id, AssessmentType.POST_TEST)
    scope = assessment.DepartmentScope(shoonya["departments"]["SALES"].id, "Sales")
    keys = assessment.answer_keys(db, [q.id for q in sales])
    draws = [frozenset(q.id for q in assessment._select_questions(db, config, keys, random.Random(seed), scope)) for seed in range(8)]
    assert all(len(d) == 10 for d in draws)
    assert len(set(draws)) > 1  # Random, not a fixed ten.
    assert set().union(*draws) <= {q.id for q in sales}


def test_difficulty_mix_is_kept_within_the_department(world, db, client_for, shoonya):
    training = department_training(world, db, mix={"EASY": 4, "MEDIUM": 4, "HARD": 2})
    sales = shoonya["departments"]["SALES"]
    for level, n in (("EASY", 6), ("MEDIUM", 6), ("HARD", 3)):
        add_questions(world, db, training, sales, n, f"S{level}", difficulty=level)
    add_questions(world, db, training, shoonya["departments"]["HR"], 10, "HRH", difficulty="HARD")
    obligation = complete(world, db, shoonya["people"]["SALES"], training)
    questions = drawn(db, start(client_for(shoonya["people"]["SALES"]), obligation.id)["attempt_id"])
    assert sorted(q.difficulty for q in questions) == sorted(["EASY"] * 4 + ["MEDIUM"] * 4 + ["HARD"] * 2)
    assert all(q.department_id == sales.id for q in questions)


def test_pre_test_and_post_test_stay_separate_within_the_department(world, db, client_for, shoonya):
    training = department_training(world, db, count=5)
    training.pretest_enabled = True
    db.add(AssessmentConfig(training_id=training.id, assessment_type=AssessmentType.PRE_TEST, version=1, question_count=5, duration_seconds=600, max_attempts=1))
    sales = shoonya["departments"]["SALES"]
    pre = add_questions(world, db, training, sales, 6, "SPRE", test_type="PRE_TEST")
    post = add_questions(world, db, training, sales, 6, "SPOST", test_type="POST_TEST")
    add_questions(world, db, training, shoonya["departments"]["HR"], 6, "HRPRE", test_type="PRE_TEST")
    employee = shoonya["people"]["SALES"]
    client = client_for(employee)
    enrolment = world.enrol(employee, training)
    info = client.get(f"/me/pre-tests/{enrolment.id}").json()["data"]
    assert info["available"] is True and info["unavailable_message"] is None
    response = client.post(f"/me/pre-tests/{enrolment.id}/attempts", json={"instructions_acknowledged": True})
    assert response.status_code == 200, response.text
    assert {q.id for q in drawn(db, response.json()["data"]["attempt_id"])} <= {q.id for q in pre}
    submit(client, response.json()["data"]["attempt_id"])
    training_service.record_completion(db, db.get(Enrolment, enrolment.id), NOW - timedelta(days=1), "MANUAL", None)
    db.commit()
    obligation = db.scalar(select(AssessmentObligation).where(AssessmentObligation.enrolment_id == enrolment.id, AssessmentObligation.assessment_type == AssessmentType.POST_TEST))
    assert {q.id for q in drawn(db, start(client, obligation.id)["attempt_id"])} <= {q.id for q in post}


def test_pre_test_with_a_short_department_pool_says_so_before_starting(world, db, client_for, shoonya):
    training = department_training(world, db, count=5)
    training.pretest_enabled = True
    db.add(AssessmentConfig(training_id=training.id, assessment_type=AssessmentType.PRE_TEST, version=1, question_count=5, duration_seconds=600, max_attempts=1))
    add_questions(world, db, training, shoonya["departments"]["SALES"], 3, "SPRE", test_type="PRE_TEST")
    add_questions(world, db, training, shoonya["departments"]["HR"], 9, "HPRE", test_type="PRE_TEST")
    employee = shoonya["people"]["SALES"]
    enrolment = world.enrol(employee, training)
    info = client_for(employee).get(f"/me/pre-tests/{enrolment.id}").json()["data"]
    assert info["available"] is False and "Sales question pool has 3 of the 5" in info["unavailable_message"]
    refused = client_for(employee).post(f"/me/pre-tests/{enrolment.id}/attempts", json={"instructions_acknowledged": True})
    assert refused.status_code == 422 and "Sales" in refused.json()["error"]["message"]


def test_retakes_draw_from_the_department_pool_again(world, db, client_for, shoonya):
    training = department_training(world, db, count=5, max_attempts=3)
    sales = add_questions(world, db, training, shoonya["departments"]["SALES"], 10, "SALES")
    add_questions(world, db, training, shoonya["departments"]["IT"], 10, "IT")
    employee = shoonya["people"]["SALES"]
    client, admin = client_for(employee), client_for(world.admin)
    obligation = complete(world, db, employee, training)
    first = start(client, obligation.id)
    result = submit(client, first["attempt_id"])  # Nothing answered: not passed.
    assert result["result_status"] == "NOT_PASSED"
    authorise_reattempt(client, admin, obligation.id)
    second = start(client, obligation.id)
    assert second["attempt_id"] != first["attempt_id"]
    assert {q.id for q in drawn(db, second["attempt_id"])} <= {q.id for q in sales}


def test_a_running_attempt_keeps_its_questions_after_the_department_changes(world, db, client_for, shoonya):
    training = department_training(world, db, count=5)
    add_questions(world, db, training, shoonya["departments"]["SALES"], 8, "SALES")
    add_questions(world, db, training, shoonya["departments"]["HR"], 8, "HR")
    employee = shoonya["people"]["SALES"]
    obligation = complete(world, db, employee, training)
    client = client_for(employee)
    attempt = start(client, obligation.id)
    before = [(q.id, q.department_id) for q in drawn(db, attempt["attempt_id"])]
    employee = db.get(Employee, employee.id)
    employee.department_id = shoonya["departments"]["HR"].id
    db.commit()
    resumed = start(client, obligation.id)
    assert resumed["attempt_id"] == attempt["attempt_id"]
    assert [(q.id, q.department_id) for q in drawn(db, attempt["attempt_id"])] == before
    assert all(dept == shoonya["departments"]["SALES"].id for _, dept in before)


# ---------- Shortages, readiness and scheduling ----------

def test_a_short_department_is_refused_with_its_reason_and_others_still_start(world, db, client_for, shoonya):
    training = department_training(world, db)
    add_questions(world, db, training, shoonya["departments"]["SALES"], 7, "SALES")
    add_questions(world, db, training, shoonya["departments"]["HR"], 20, "HR")
    add_questions(world, db, training, None, 20, "NODEPT")  # Never used to fill the gap.
    # Sales: completion is recorded but nothing is scheduled; L&D is told which department is short.
    assert complete(world, db, shoonya["people"]["SALES"], training) is None
    hr_obligation = complete(world, db, shoonya["people"]["HR"], training)
    assert hr_obligation is not None and hr_obligation.status == ObligationStatus.SCHEDULED

    readiness = training_service.assessment_readiness(db, training)
    assert readiness.ready is False and readiness.reason == "DEPARTMENT_POOL_INSUFFICIENT"
    assert "Sales has 7 eligible active post-test questions" in readiness.message
    by_department = {d["department_name"]: d["ready"] for d in readiness.view()["departments"]}
    assert by_department == {"HR": True, "Sales": False}

    # A Sales obligation that exists (scheduled while the pool was larger) cannot start, with a Sales reason.
    sales_enrolment = db.scalar(select(Enrolment).where(Enrolment.employee_id == shoonya["people"]["SALES"].id))
    add_questions(world, db, training, shoonya["departments"]["SALES"], 3, "SALES-EXTRA")
    outcome = training_service.schedule_pending_assessments(db, training, None, NOW)
    db.commit()
    assert [s["employee_code"] for s in outcome["scheduled"]] == ["D-SALES"]
    extra = db.scalars(select(Question).where(Question.question_code.like("SALES-EXTRA-%"))).all()
    for question in extra:
        question.status = "INACTIVE"
    db.commit()
    sales_obligation = db.scalar(select(AssessmentObligation).where(AssessmentObligation.enrolment_id == sales_enrolment.id))
    refused = client_for(shoonya["people"]["SALES"]).post(f"/assessment-obligations/{sales_obligation.id}/attempts", json={"instructions_acknowledged": True})
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "QUESTION_POOL_INSUFFICIENT"
    assert "Sales question pool has 7 of the 10" in refused.json()["error"]["message"]
    assert db.scalar(select(func.count()).select_from(AssessmentAttempt).where(AssessmentAttempt.obligation_id == sales_obligation.id)) == 0
    # HR is not held up by the Sales shortage.
    assert len(drawn(db, start(client_for(shoonya["people"]["HR"]), hr_obligation.id)["attempt_id"])) == 10


def test_difficulty_shortage_is_reported_for_the_department(world, db, client_for, shoonya):
    training = department_training(world, db, mix={"EASY": 4, "MEDIUM": 4, "HARD": 2})
    add_questions(world, db, training, shoonya["departments"]["SALES"], 12, "SALES", difficulty="EASY")
    add_questions(world, db, training, shoonya["departments"]["HR"], 4, "HRE", difficulty="EASY")
    add_questions(world, db, training, shoonya["departments"]["HR"], 4, "HRM", difficulty="MEDIUM")
    add_questions(world, db, training, shoonya["departments"]["HR"], 2, "HRH", difficulty="HARD")
    scope = assessment.DepartmentScope(shoonya["departments"]["SALES"].id, "Sales")
    config = assessment.active_config(db, training.id, AssessmentType.POST_TEST)
    problem = assessment.pool_problem(db, config, scope=scope)
    assert problem["reasons"] == ["INSUFFICIENT_DIFFICULTY"]
    assert "Sales Medium: 0 available, 4 required" in assessment.pool_message(problem, training.title)
    assert "difficulty" in assessment.unavailable_message(problem)
    assert complete(world, db, shoonya["people"]["SALES"], training) is None
    assert complete(world, db, shoonya["people"]["HR"], training) is not None


def test_employee_without_a_department_is_explicitly_unavailable(world, db, client_for, shoonya):
    training = department_training(world, db)
    for code in ("HR", "SALES"):
        add_questions(world, db, training, shoonya["departments"][code], 20, code)
    add_questions(world, db, training, None, 20, "NODEPT")
    readiness = training_service.employee_readiness(db, training, shoonya["nobody"])
    assert readiness.ready is False and readiness.reason == "NO_DEPARTMENT"
    assert "no department is recorded" in readiness.message
    assert complete(world, db, shoonya["nobody"], training) is None


def test_gate_cache_keeps_department_pools_apart(world, db, shoonya):
    training = department_training(world, db)
    add_questions(world, db, training, shoonya["departments"]["HR"], 20, "HR")
    add_questions(world, db, training, shoonya["departments"]["SALES"], 20, "SALES")
    hr = complete(world, db, shoonya["people"]["HR"], training)
    sales = complete(world, db, shoonya["people"]["SALES"], training)
    for question in db.scalars(select(Question).where(Question.department_id == shoonya["departments"]["SALES"].id)).all()[:15]:
        question.status = "INACTIVE"
    db.commit()
    cache: dict = {}
    assert obligation_startable(db, hr, cache) is True
    assert obligation_startable(db, sales, cache) is False  # Not the HR answer from the shared cache.
    assert len(cache) == 2


def test_configuration_saves_with_department_shortages_only_when_department_wise(world, db, client_for, shoonya):
    admin = client_for(world.admin)
    body = {"assessment_type": "POST_TEST", "question_count": 10, "duration_minutes": 15, "pass_mark_percent": 70, "max_attempts": 3, "schedule_mode": "SAME_DAY"}
    wise = department_training(world, db, "WISE")
    add_questions(world, db, wise, shoonya["departments"]["SALES"], 7, "WS")
    add_questions(world, db, wise, shoonya["departments"]["HR"], 12, "WH")
    world.enrol(shoonya["people"]["SALES"], wise)
    world.enrol(shoonya["people"]["HR"], wise)
    saved = admin.post(f"/admin/trainings/{wise.id}/assessment-configs", json=body)
    assert saved.status_code == 200, saved.text
    pool = saved.json()["data"]["question_pool"]
    assert pool["short_departments"] == ["Sales"] and pool["ready_departments"] == ["HR"]
    view = admin.get(f"/admin/trainings/{wise.id}").json()["data"]
    assert view["department_wise_questions"] is True
    assert {d["department_name"]: d["eligible"] for d in view["question_pool"]["departments"]} == {"HR": 12, "Sales": 7}
    report = admin.get(f"/admin/trainings/{wise.id}/question-pool", params={"assessment_type": "POST_TEST", "question_count": 10}).json()["data"]
    assert report["department_wise"] is True and report["short_departments"] == ["Sales"]

    legacy = department_training(world, db, "LEGACY", department_wise=False)
    add_questions(world, db, legacy, None, 7, "LQ")
    refused = admin.post(f"/admin/trainings/{legacy.id}/assessment-configs", json=body)
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "QUESTION_POOL_INSUFFICIENT"


def test_existing_training_setting_is_off_and_saved_from_the_form(world, db, client_for, shoonya):
    admin = client_for(world.admin)
    training = world.training("FORM", questions=0, count=1)
    db.refresh(training)
    assert training.department_wise_questions is False
    current = admin.get(f"/admin/trainings/{training.id}").json()["data"]
    body = {"title": current["title"], "training_code": current["training_code"], "target_scope": "COMMON", "trainer_id": current["trainer_id"]}
    response = admin.patch(f"/admin/trainings/{training.id}", json={**body, "department_wise_questions": True})
    assert response.status_code == 200, response.text
    assert response.json()["data"]["department_wise_questions"] is True
    # A save that does not mention it keeps it.
    assert admin.patch(f"/admin/trainings/{training.id}", json=body).json()["data"]["department_wise_questions"] is True


def test_new_trainings_start_department_wise_and_can_be_switched_off(world, db, client_for):
    admin = client_for(world.admin)
    body = {"title": "Shoonya onboarding", "target_scope": "COMMON", "trainer_id": str(world.trainer.id)}
    created = admin.post("/admin/trainings", json=body)
    assert created.status_code == 200, created.text
    assert created.json()["data"]["department_wise_questions"] is True
    unticked = admin.post("/admin/trainings", json={**body, "title": "Plain training", "department_wise_questions": False})
    assert unticked.json()["data"]["department_wise_questions"] is False
    # A training created before keeps its own setting.
    older = world.training("OLDER", questions=0, count=1)
    db.refresh(older)
    assert older.department_wise_questions is False


def test_importing_missing_questions_schedules_the_waiting_department(world, db, client_for, shoonya):
    admin = client_for(world.admin)
    training = department_training(world, db)
    add_questions(world, db, training, shoonya["departments"]["SALES"], 7, "SALES")
    add_questions(world, db, training, shoonya["departments"]["HR"], 10, "HR")
    assert complete(world, db, shoonya["people"]["SALES"], training) is None
    assert complete(world, db, shoonya["people"]["IT"], training) is None  # IT has no questions at all.
    job = validated(admin, training, csv_file([row(f"New sales question {i}?", "Sales") for i in range(3)]))
    done = commit(admin, job)
    recheck = done["scheduling_recheck"]
    assert [s["employee_code"] for s in recheck["scheduled"]] == ["D-SALES"]
    assert [w["employee_code"] for w in recheck["still_waiting"]] == ["D-IT"]
    assert "IT has no eligible active post-test questions" in recheck["still_waiting"][0]["reason"]
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(AssessmentObligation).where(AssessmentObligation.employee_id == shoonya["people"]["SALES"].id)) == 1
    # Importing never enrolled anyone new.
    assert db.scalar(select(func.count()).select_from(Enrolment)) == 2


# ---------- Legacy behaviour ----------

def test_legacy_training_draws_from_the_whole_pool_as_before(world, db, client_for, shoonya):
    training = department_training(world, db, count=10, department_wise=False)
    every = add_questions(world, db, training, None, 4, "NODEPT") + add_questions(world, db, training, shoonya["departments"]["HR"], 4, "HR") + add_questions(world, db, training, shoonya["departments"]["IT"], 4, "IT")
    obligation = complete(world, db, shoonya["people"]["SALES"], training)  # Sales has no questions of its own.
    assert obligation is not None
    attempt = start(client_for(shoonya["people"]["SALES"]), obligation.id)
    assert {q.id for q in drawn(db, attempt["attempt_id"])} <= {q.id for q in every}
    snapshot = db.get(AssessmentAttempt, uuid.UUID(attempt["attempt_id"])).config_snapshot
    assert "department_id" not in snapshot
    report = assessment.training_pool_report(db, training, 10, None, assessment_type=AssessmentType.POST_TEST)
    assert report["department_wise"] is False and "departments" not in report and report["eligible"] == 12


def test_legacy_import_without_department_column_is_unchanged(world, db, client_for):
    admin = client_for(world.admin)
    training = department_training(world, db, department_wise=False)
    job = validated(admin, training, csv_file([row("Plain one?"), row("Plain two?")], header=qf.FIELDS))
    assert statuses(job) == ["VALID", "VALID"]
    commit(admin, job)
    db.expire_all()
    assert [q.department_id for q in db.scalars(select(Question))] == [None, None]


def test_start_attempt_refuses_without_filling_from_other_departments(world, db, shoonya):
    training = department_training(world, db)
    add_questions(world, db, training, shoonya["departments"]["SALES"], 9, "SALES")
    add_questions(world, db, training, shoonya["departments"]["HR"], 30, "HR")
    add_questions(world, db, training, None, 30, "NODEPT")
    enrolment = world.enrol(shoonya["people"]["SALES"], training)
    config = assessment.active_config(db, training.id, AssessmentType.POST_TEST)
    obligation = AssessmentObligation(enrolment_id=enrolment.id, employee_id=enrolment.employee_id, training_id=training.id, config_id=config.id, assessment_type=AssessmentType.POST_TEST, status=ObligationStatus.DUE, due_at=NOW - timedelta(hours=1), completed_training_at=NOW - timedelta(days=1))
    db.add(obligation)
    db.commit()
    with pytest.raises(ApiError) as refused:
        assessment.start_attempt(db, obligation, True, now=NOW)
    assert refused.value.code == "QUESTION_POOL_INSUFFICIENT" and "9 of the 10" in refused.value.message
    db.rollback()
    assert db.scalar(select(func.count()).select_from(AssessmentAttempt)) == 0


def test_gate_and_reminders_hold_only_the_short_department(world, db, shoonya):
    from app.models import Notification
    from app.modules.assessment.gate import access_state
    from app.modules.scheduler.jobs import pending_assessment_reminders

    training = department_training(world, db)
    add_questions(world, db, training, shoonya["departments"]["HR"], 12, "HR")
    sales_questions = add_questions(world, db, training, shoonya["departments"]["SALES"], 12, "SALES")
    hr = complete(world, db, shoonya["people"]["HR"], training)
    sales = complete(world, db, shoonya["people"]["SALES"], training)
    for question in sales_questions[:5]:  # Sales drops to 7 after both were scheduled.
        question.status = "INACTIVE"
    for obligation in (hr, sales):
        obligation.due_at = NOW - timedelta(hours=1)
    db.commit()

    hr_state = access_state(db, shoonya["people"]["HR"].id)
    assert hr_state["access_status"] == "ASSESSMENT_REQUIRED" and hr_state["unavailable"] == []
    sales_state = access_state(db, shoonya["people"]["SALES"].id)
    assert sales_state["access_status"] != "ASSESSMENT_REQUIRED"
    assert "Sales question pool has 7 of the 10" in sales_state["unavailable"][0]["message"]

    db.query(Notification).delete()
    db.commit()
    assert pending_assessment_reminders(db, NOW) == 1  # HR is reminded; Sales is not asked to sign in.
    texts = [n.message for n in db.scalars(select(Notification).where(Notification.type == "ASSESSMENT_UNAVAILABLE"))]
    assert any("Sales has 7 eligible active post-test questions" in t for t in texts)
