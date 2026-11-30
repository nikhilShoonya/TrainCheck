"""Induction-specific assessment and feedback configuration (30 Nov 2026).

Each induction has its own rules, question paper and feedback questions; batches use their induction's. Employees get
only their assigned induction's content, frozen when their assessment starts. The Induction Feedback Form needs the
User Acknowledgement and a typed-name e-signature, stored with the record. All data is synthetic, in the disposable
test database.
"""
import importlib.util
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select

from app.models import (
    AuditLog,
    InductionAssessmentSettings,
    InductionAttempt,
    InductionAttemptQuestion,
    InductionFeedback,
    InductionFeedbackForm,
    InductionProgramme,
    InductionQuestion,
    InductionQuestionOption,
)
from tests.conftest import NOW

RULES = {"duration_minutes": 15, "violation_limit": 3, "require_fullscreen": True}
SIGNED = {"acknowledged": True, "signature_name": "Aarav Sharma"}


def create(admin, name: str, world, department: str = "OPS") -> tuple[dict, dict]:
    induction = admin.post("/admin/inductions", json={"name": name, "department_id": str(world.departments[department].id)}).json()["data"]
    batch = admin.post(f"/admin/inductions/{induction['id']}/batches", json={"year": 2026, "month": 11, "batch_number": 1}).json()["data"]
    return induction, batch


def configure(admin, induction: dict, *, pass_mark: int, questions: list[str], feedback: list[str]) -> None:
    base = f"/admin/inductions/{induction['id']}"
    assert admin.put(f"{base}/assessment/settings", json={**RULES, "pass_mark_percent": pass_mark}).status_code == 200
    for text in questions:
        r = admin.post(f"{base}/questions", json={"topic": "Policy", "question_type": "MCQ_SINGLE", "question_text": text, "options": ["Right", "Wrong", "Unsure"], "correct_option_indexes": [0], "marks": 1})
        assert r.status_code == 200, r.text
    r = admin.put(f"{base}/feedback-form", json={"questions": [{"section": "Induction Experience", "text": t, "control": "SCALE"} for t in feedback], "comment_enabled": True, "expected_version": 0})
    assert r.status_code == 200, r.text


def assign(admin, induction: dict, batch: dict, *employees) -> None:
    result = admin.post(f"/admin/inductions/{induction['id']}/assignments", json={"batch_id": batch["id"], "employee_ids": [str(e.id) for e in employees]}).json()["data"]
    assert len(result["assigned"]) == len(employees), result


def take(client) -> dict:
    """Starts the employee's attempt, answers every question correctly and submits it."""
    attempt = client.post("/me/induction/attempt", json={"instructions_acknowledged": True}).json()["data"]
    for q in attempt["questions"]:
        right = next(o for o in q["options"] if o["text"] == "Right")
        assert client.put(f"/me/induction/attempts/{attempt['attempt_id']}/questions/{q['attempt_question_id']}/answer", json={"selected_option_ids": [right["option_id"]]}).status_code == 200
    assert client.post(f"/me/induction/attempts/{attempt['attempt_id']}/submit").status_code == 200
    return attempt


def ratings(view: dict) -> dict:
    return {q["key"]: 4 for q in view["questions"]}


# ---------- Configuration isolation ----------

def test_two_inductions_of_one_department_have_independent_configuration(world, db, client_for):
    admin = client_for(world.admin)
    it, _ = create(admin, "IT Induction", world)
    hr, _ = create(admin, "HR Induction", world)
    configure(admin, it, pass_mark=60, questions=["What is the IT help desk number?"], feedback=["How clear was the IT setup?"])

    it_config = admin.get(f"/admin/inductions/{it['id']}/configuration").json()["data"]
    hr_config = admin.get(f"/admin/inductions/{hr['id']}/configuration").json()["data"]
    assert it_config["readiness"]["ready"] is True
    assert hr_config["readiness"]["ready"] is False  # Another induction's content never makes this one ready.
    assert hr_config["settings"] is None and hr_config["feedback_form"] is None
    assert admin.get(f"/admin/inductions/{hr['id']}/questions").json()["data"]["questions"] == []
    assert {c["id"]: c["configuration_ready"] for c in admin.get("/admin/inductions").json()["data"]} == {it["id"]: True, hr["id"]: False}

    # Same department, different content and versions numbered per induction.
    configure(admin, hr, pass_mark=80, questions=["Where is the leave policy?", "Who approves leave?"], feedback=["How useful was the leave guidance?"])
    hr_config = admin.get(f"/admin/inductions/{hr['id']}/configuration").json()["data"]
    assert (hr_config["settings"]["version"], hr_config["settings"]["pass_mark_percent"]) == (1, 80)
    assert hr_config["feedback_form"]["version"] == 1
    assert [q["text"] for q in hr_config["feedback_form"]["questions"]] == ["How useful was the leave guidance?"]

    # Editing one induction leaves the other unchanged.
    admin.put(f"/admin/inductions/{it['id']}/assessment/settings", json={**RULES, "pass_mark_percent": 50})
    admin.put(f"/admin/inductions/{it['id']}/feedback-form", json={"questions": [{"section": "IT", "text": "Rate the laptop handover", "control": "STARS"}], "expected_version": 1})
    after = admin.get(f"/admin/inductions/{hr['id']}/configuration").json()["data"]
    assert after["settings"] == hr_config["settings"] and after["feedback_form"] == hr_config["feedback_form"]
    assert admin.get(f"/admin/inductions/{it['id']}/configuration").json()["data"]["settings"]["version"] == 2


def test_a_question_cannot_be_reached_through_another_induction(world, client_for):
    admin = client_for(world.admin)
    it, _ = create(admin, "IT Induction", world)
    hr, _ = create(admin, "HR Induction", world)
    configure(admin, it, pass_mark=60, questions=["What is the IT help desk number?"], feedback=["How clear was the IT setup?"])
    question = admin.get(f"/admin/inductions/{it['id']}/questions").json()["data"]["questions"][0]
    body = {"topic": "Policy", "question_type": "MCQ_SINGLE", "question_text": "Changed through HR", "options": ["Right", "Wrong"], "correct_option_indexes": [0], "marks": 1, "expected_version": 1}
    assert admin.patch(f"/admin/inductions/{hr['id']}/questions/{question['id']}", json=body).status_code == 404
    assert admin.post(f"/admin/inductions/{hr['id']}/questions/{question['id']}/move", json={"direction": "up"}).status_code == 404
    assert admin.get(f"/admin/inductions/{it['id']}/questions").json()["data"]["questions"][0]["question_text"] == "What is the IT help desk number?"


def test_configuration_is_for_ld_admins_only(world, client_for):
    admin = client_for(world.admin)
    it, _ = create(admin, "IT Induction", world)
    employee = client_for(world.employee)
    assert employee.get(f"/admin/inductions/{it['id']}/configuration").status_code == 403
    assert employee.put(f"/admin/inductions/{it['id']}/assessment/settings", json={**RULES, "pass_mark_percent": 1}).status_code == 403
    assert employee.put(f"/admin/inductions/{it['id']}/feedback-form", json={"questions": [{"section": "S", "text": "Question?"}]}).status_code == 403
    # The former common routes are gone.
    assert admin.get("/admin/induction/overview").status_code == 404
    assert admin.put("/admin/induction/assessment/settings", json={**RULES, "pass_mark_percent": 1}).status_code in (404, 405)


# ---------- Assignment routing ----------

def test_employees_receive_only_their_assigned_inductions_content(world, db, client_for):
    admin = client_for(world.admin)
    it, it_batch = create(admin, "IT Induction", world)
    hr, hr_batch = create(admin, "HR Induction", world)
    configure(admin, it, pass_mark=60, questions=["IT question one", "IT question two"], feedback=["How clear was the IT setup?"])
    configure(admin, hr, pass_mark=80, questions=["HR question one"], feedback=["How useful was the leave guidance?", "How helpful was HR?"])
    assign(admin, it, it_batch, world.employee)
    assign(admin, hr, hr_batch, world.teammate)

    e1, e2 = client_for(world.employee), client_for(world.teammate)
    assert e1.get("/me/induction").json()["data"]["facts"]["pass_mark_percent"] == 60
    assert e2.get("/me/induction").json()["data"]["facts"]["question_count"] == 1
    first = take(e1)
    second = take(e2)
    assert [q["question_text"] for q in first["questions"]] == ["IT question one", "IT question two"]
    assert [q["question_text"] for q in second["questions"]] == ["HR question one"]
    assert first["training_title"] == "IT Induction Assessment"
    attempts = {a.employee_id: a for a in db.scalars(select(InductionAttempt))}
    assert attempts[world.employee.id].config_snapshot["pass_mark_percent"] == "60.00"
    assert attempts[world.teammate.id].config_snapshot["pass_mark_percent"] == "80.00"
    assert [q["text"] for q in e1.get("/me/induction/feedback").json()["data"]["questions"]] == ["How clear was the IT setup?"]
    assert [q["text"] for q in e2.get("/me/induction/feedback").json()["data"]["questions"]] == ["How useful was the leave guidance?", "How helpful was HR?"]


def test_an_unconfigured_induction_does_not_block_its_employees(world, client_for):
    admin = client_for(world.admin)
    it, it_batch = create(admin, "IT Induction", world)
    hr, hr_batch = create(admin, "HR Induction", world)
    configure(admin, it, pass_mark=60, questions=["IT question one"], feedback=["How clear was the IT setup?"])
    assign(admin, it, it_batch, world.employee)
    assign(admin, hr, hr_batch, world.teammate)  # HR is not configured: its employee is never asked yet.

    assert client_for(world.employee).get("/me/access-state").json()["data"]["access_status"] == "INDUCTION_REQUIRED"
    waiting = client_for(world.teammate)
    assert waiting.get("/me/access-state").json()["data"]["access_status"] != "INDUCTION_REQUIRED"
    mine = waiting.get("/me/induction").json()["data"]
    assert (mine["ready"], mine["requirement"], mine["facts"]) == (False, "UNAVAILABLE", None)
    refused = waiting.post("/me/induction/attempt", json={"instructions_acknowledged": True})
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "INDUCTION_NOT_READY"


# ---------- Version preservation ----------

def test_a_started_assessment_keeps_its_questions_rules_and_feedback_form(world, db, client_for):
    admin = client_for(world.admin)
    it, batch = create(admin, "IT Induction", world)
    configure(admin, it, pass_mark=60, questions=["Original wording"], feedback=["Original feedback question"])
    assign(admin, it, batch, world.employee, world.teammate)
    e1 = client_for(world.employee)
    started = e1.post("/me/induction/attempt", json={"instructions_acknowledged": True}).json()["data"]

    # L&D edits everything after the first employee started.
    question = admin.get(f"/admin/inductions/{it['id']}/questions").json()["data"]["questions"][0]
    edit = {"topic": "Policy", "question_type": "MCQ_SINGLE", "question_text": "New wording", "options": ["Right", "Wrong", "Unsure"], "correct_option_indexes": [0], "marks": 1, "expected_version": question["version"]}
    assert admin.patch(f"/admin/inductions/{it['id']}/questions/{question['id']}", json=edit).status_code == 200
    admin.put(f"/admin/inductions/{it['id']}/assessment/settings", json={**RULES, "pass_mark_percent": 90})
    admin.put(f"/admin/inductions/{it['id']}/feedback-form", json={"questions": [{"section": "S", "text": "New feedback question"}], "expected_version": 1})

    resumed = e1.get(f"/me/induction/attempts/{started['attempt_id']}").json()["data"]
    assert [q["question_text"] for q in resumed["questions"]] == ["Original wording"]
    take(e1)
    result = e1.get(f"/me/induction/attempts/{started['attempt_id']}/result").json()["data"]
    assert (result["pass_mark_percent"], result["settings_version"]) == (60.0, 1)
    view = e1.get("/me/induction/feedback").json()["data"]
    assert (view["form_version"], [q["text"] for q in view["questions"]]) == (1, ["Original feedback question"])

    # The next employee starts on the new versions.
    e2 = client_for(world.teammate)
    second = take(e2)
    assert [q["question_text"] for q in second["questions"]] == ["New wording"]
    assert e2.get("/me/induction/feedback").json()["data"]["form_version"] == 2
    stored = db.scalars(select(InductionAttemptQuestion.question_text_snapshot).join(InductionAttempt).where(InductionAttempt.employee_id == world.employee.id)).all()
    assert stored == ["Original wording"]


# ---------- Acknowledgement and e-signature ----------

def test_feedback_needs_the_acknowledgement_and_a_typed_name_signature(world, db, client_for):
    admin = client_for(world.admin)
    it, batch = create(admin, "IT Induction", world)
    configure(admin, it, pass_mark=60, questions=["IT question one"], feedback=["How clear was the IT setup?", "How helpful was the team?"])
    assign(admin, it, batch, world.employee)
    e1 = client_for(world.employee)
    take(e1)
    view = e1.get("/me/induction/feedback").json()["data"]
    assert view["description"].startswith("When you submit this form, it will not automatically collect your details")
    assert view["acknowledgement"] == "I confirm that this feedback reflects my induction experience."
    answers = ratings(view)

    for body in (
        {"ratings": answers, "signature_name": "Aarav Sharma"},  # No acknowledgement.
        {"ratings": answers, "acknowledged": True},  # Not signed.
        {"ratings": answers, "acknowledged": True, "signature_name": "   "},
        {"ratings": answers, "acknowledged": True, "signature_name": "A1"},
        {"ratings": answers, "acknowledged": True, "signature_name": "=HYPERLINK()"},
        {"ratings": {k: 4 for k in list(answers)[:1]}, **SIGNED},  # A required rating is missing.
    ):
        refused = e1.post("/me/induction/feedback", json=body)
        assert refused.status_code == 400, (body, refused.text)
    assert db.scalar(select(func.count()).select_from(InductionFeedback)) == 0

    saved = e1.post("/me/induction/feedback", json={"ratings": answers, "comment": "Smooth first week.", "acknowledged": True, "signature_name": "  Aarav   Sharma "}).json()["data"]
    assert (saved["submitted"], saved["signature_name"]) == (True, "Aarav Sharma")
    record = db.scalar(select(InductionFeedback))
    assert (record.signature_name, record.signed_at, record.acknowledged_at, record.induction_id) == ("Aarav Sharma", NOW, NOW, __import__("uuid").UUID(it["id"]))
    assert client_for(world.employee).get("/me/induction").json()["data"]["status"] == "COMPLETED"

    # A retried request changes nothing, and L&D sees the signature in Records.
    again = e1.post("/me/induction/feedback", json={"ratings": answers, "acknowledged": True, "signature_name": "Someone Else"}).json()["data"]
    assert again["signature_name"] == "Aarav Sharma"
    assert db.scalar(select(func.count()).select_from(InductionFeedback)) == 1
    row = admin.get(f"/admin/inductions/{it['id']}/records/feedback").json()["data"]["rows"][0]
    assert (row["signature_name"], row["signed_at"] is not None, row["acknowledged_at"] is not None) == ("Aarav Sharma", True, True)
    assert db.scalar(select(AuditLog).where(AuditLog.action == "INDUCTION_FEEDBACK_SUBMITTED")) is not None


# ---------- Migration of the former common configuration ----------

def _migration():
    path = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "b7e3d1a9c5f2_induction_specific_configuration.py"
    spec = importlib.util.spec_from_file_location("induction_specific_configuration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_common_configuration_is_copied_into_each_existing_induction(world, db, client_for):
    admin = client_for(world.admin)
    it, _ = create(admin, "IT Induction", world)
    hr, _ = create(admin, "HR Induction", world)
    # The former common configuration, as it was before the change (no induction).
    old_rules = InductionAssessmentSettings(version=1, duration_seconds=600, pass_mark_percent=Decimal("50"), violation_limit=2, require_fullscreen=True, is_current=False)
    rules = InductionAssessmentSettings(version=2, duration_seconds=900, pass_mark_percent=Decimal("70"), violation_limit=3, require_fullscreen=False, is_current=True)
    form = InductionFeedbackForm(version=3, questions=[{"key": "q1_x", "section": "Experience", "text": "How was it?", "control": "SCALE"}], comment_enabled=False, comment_label=None, is_current=True)
    question = InductionQuestion(question_code="IQ-COMMON1", topic="Policy", question_type="MCQ_SINGLE", question_text="Common question", marks=Decimal("2"), status="ACTIVE", display_order=1, version=4)
    retired = InductionQuestion(question_code="IQ-COMMON2", topic="Policy", question_type="MCQ_SINGLE", question_text="Retired question", marks=Decimal("1"), status="INACTIVE", display_order=2, version=1)
    db.add_all([old_rules, rules, form, question, retired])
    db.flush()
    db.add_all([InductionQuestionOption(question_id=question.id, option_text=t, display_order=i, is_correct=i == 0) for i, t in enumerate(["Yes", "No"])])
    db.add_all([InductionQuestionOption(question_id=retired.id, option_text=t, display_order=i, is_correct=i == 1) for i, t in enumerate(["Yes", "No"])])
    db.commit()

    _migration()._copy_common_configuration(db.connection())
    db.commit()

    for induction in (it, hr):
        config = admin.get(f"/admin/inductions/{induction['id']}/configuration").json()["data"]
        assert config["readiness"]["ready"] is True
        assert (config["settings"]["version"], config["settings"]["duration_seconds"], config["settings"]["pass_mark_percent"], config["settings"]["require_fullscreen"]) == (1, 900, 70, False)
        assert (config["feedback_form"]["version"], config["feedback_form"]["questions"], config["feedback_form"]["comment_enabled"]) == (1, form.questions, False)
        paper = admin.get(f"/admin/inductions/{induction['id']}/questions").json()["data"]["questions"]
        assert [(q["question_text"], q["status"], q["marks"], q["version"], [(o["text"], o["is_correct"]) for o in q["options"]]) for q in paper] == [
            ("Common question", "ACTIVE", 2, 4, [("Yes", True), ("No", False)]),
            ("Retired question", "INACTIVE", 1, 1, [("Yes", False), ("No", True)]),
        ]
        assert {q["question_code"] for q in paper}.isdisjoint({"IQ-COMMON1", "IQ-COMMON2"})

    # The copies are independent: each induction has its own rows.
    assert db.scalar(select(func.count()).select_from(InductionQuestion).where(InductionQuestion.induction_id.is_not(None))) == 4
    assert len(set(db.scalars(select(InductionQuestion.question_code)))) == 6
    # The common rows are kept as history, no longer current.
    for row in (old_rules, rules, form, question, retired):
        db.refresh(row)
        assert row.induction_id is None
    assert (rules.is_current, form.is_current) == (False, False)
    assert db.scalar(select(func.count()).select_from(InductionProgramme)) == 2


def test_a_new_induction_needs_its_own_configuration(world, client_for):
    admin = client_for(world.admin)
    it, _ = create(admin, "IT Induction", world)
    configure(admin, it, pass_mark=60, questions=["IT question one"], feedback=["How clear was the IT setup?"])
    new, _ = create(admin, "Finance Induction", world)
    readiness = admin.get(f"/admin/inductions/{new['id']}/configuration").json()["data"]["readiness"]
    assert readiness["ready"] is False
    assert readiness["assessment"]["problems"][0].startswith("Set the assessment rules")
    assert readiness["feedback"]["problems"] == ["Create this induction's feedback form (at least one question)."]


# ---------- Question import: the answer may be given by its text ----------

def test_an_induction_import_accepts_the_answer_text_of_one_option(world, db, client_for):
    from app.modules.induction import configuration

    admin = client_for(world.admin)
    it, _ = create(admin, "IT Induction", world)
    induction = db.get(InductionProgramme, __import__("uuid").UUID(it["id"]))
    header = ["question", "option_a", "option_b", "option_c", "option_d", "correct", "topic"]
    rows = [
        header,
        ["How often are appraisals held?", "Yearly", "Quarterly", "Monthly", "Weekly", "  yearly ", "Performance"],
        ["Which verticals does the firm serve?", "Finance", "Health", "Property", "All of the above", "All of the above", "Overview"],
        ["Which letter form still works?", "One", "Two", "Three", "Four", "c", "Overview"],
        ["What if the text matches nothing?", "One", "Two", "Three", "Four", "Five", "Overview"],
        ["What if the answer is missing?", "One", "Two", "Three", "Four", "", "Overview"],
    ]
    result = configuration.preview_question_rows(db, induction, rows)
    assert [r["status"] for r in result["rows"]] == ["VALID", "VALID", "VALID", "INVALID", "INVALID"]
    assert [r["payload"]["correct"] for r in result["rows"][:3]] == [[0], [3], [2]]
    assert result["rows"][3]["errors"][0]["message"] == "Use one letter: A, B, C or D."
    assert result["rows"][4]["errors"][0]["field"] == "correct"


def test_feedback_questions_need_no_section(world, client_for):
    admin = client_for(world.admin)
    it, _ = create(admin, "HR Induction", world)
    r = admin.put(f"/admin/inductions/{it['id']}/feedback-form", json={"questions": [{"text": "Was the information presented in an easy-to-understand format?"}, {"text": "Was there enough information given on employee benefits?", "control": "STARS"}], "expected_version": 0})
    assert r.status_code == 200, r.text
    form = r.json()["data"]["feedback_form"]
    assert [(q["section"], q["control"]) for q in form["questions"]] == [("Induction Experience", "SCALE"), ("Induction Experience", "STARS")]
