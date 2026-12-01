"""Induction eligibility (1 Dec 2026): inductions are open to every department, and an employee can take part in
several inductions, each once.

"HR Induction" means content provided by HR and "IT Induction" means IT policies; neither limits who can join. The
module-wide "one induction per employee" rule became "one assignment per employee per induction". All data here is
synthetic, in the disposable test database.
"""
import threading
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.core import clock
from app.models import Department, Employee, InductionAssignment, InductionAttempt, InductionBatchMember, InductionFeedback, InductionProgramme
from tests.conftest import NOW
from tests.test_induction_configuration import SIGNED, configure, ratings

ANSWER = "Right"


def count(db, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where)) or 0


@pytest.fixture
def finance(world, db) -> Employee:
    """An employee of a Finance department, which no induction mentions."""
    department = Department(code="FIN", name="Finance")
    db.add(department)
    db.flush()
    world.departments["FIN"] = department
    employee = world.person("F1", "finance@test.example", ["EMPLOYEE"], "FIN")
    db.commit()
    return employee


def create(admin, name: str, batch_number: int = 1) -> tuple[dict, dict]:
    response = admin.post("/admin/inductions", json={"name": name})
    assert response.status_code == 200, response.text
    induction = response.json()["data"]
    batch = admin.post(f"/admin/inductions/{induction['id']}/batches", json={"year": 2026, "month": 11, "batch_number": batch_number}).json()["data"]
    return induction, batch


def hr_and_it(admin) -> tuple[tuple[dict, dict], tuple[dict, dict]]:
    """HR and IT inductions, each with its own paper and feedback questions."""
    hr = create(admin, "HR Induction")
    it = create(admin, "IT Induction")
    configure(admin, hr[0], pass_mark=50, questions=["Where is the leave policy?"], feedback=["How useful was the HR session?"])
    configure(admin, it[0], pass_mark=80, questions=["Who resets passwords?", "How are laptops locked?"], feedback=["How clear were the IT policies?", "Rate the laptop handover"])
    return hr, it


def assign(admin, induction: dict, batch: dict, *employees) -> dict:
    response = admin.post(f"/admin/inductions/{induction['id']}/assignments", json={"batch_id": batch["id"], "employee_ids": [str(e.id) for e in employees]})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def take(client, assignment_id: str, correct: bool = True) -> dict:
    attempt = client.post("/me/induction/attempt", json={"instructions_acknowledged": True, "assignment_id": assignment_id})
    assert attempt.status_code == 200, attempt.text
    attempt = attempt.json()["data"]
    for q in attempt["questions"]:
        option = next(o for o in q["options"] if (o["text"] == ANSWER) == correct)
        assert client.put(f"/me/induction/attempts/{attempt['attempt_id']}/questions/{q['attempt_question_id']}/answer", json={"selected_option_ids": [option["option_id"]]}).status_code == 200
    submitted = client.post(f"/me/induction/attempts/{attempt['attempt_id']}/submit")
    assert submitted.status_code == 200, submitted.text
    return attempt


def give_feedback(client, assignment_id: str) -> dict:
    view = client.get(f"/me/induction/feedback?assignment_id={assignment_id}").json()["data"]
    response = client.post("/me/induction/feedback", json={"assignment_id": assignment_id, "ratings": ratings(view), **SIGNED})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def access(client) -> dict:
    return client.get("/me/access-state").json()["data"]


# ---------- No department on an induction ----------

def test_an_induction_is_created_and_edited_without_a_department(world, db, client_for, finance):
    admin = client_for(world.admin)
    induction, _ = create(admin, "HR Induction")
    assert "department" not in induction
    assert db.get(InductionProgramme, uuid.UUID(induction["id"])).department_id is None

    edited = admin.patch(f"/admin/inductions/{induction['id']}", json={"name": "HR Induction 2026", "description": "Content provided by HR."})
    assert edited.status_code == 200, edited.text
    assert edited.json()["data"]["name"] == "HR Induction 2026"
    # The field is gone from the form and the API: sending one is refused rather than silently used.
    refused = admin.post("/admin/inductions", json={"name": "IT Induction", "department_id": str(world.departments["OPS"].id)})
    assert refused.status_code == 400


def test_an_induction_from_before_keeps_its_department_as_history_but_it_no_longer_limits_anyone(world, db, client_for, finance):
    admin = client_for(world.admin)
    induction, batch = create(admin, "Ops Induction")
    legacy = db.get(InductionProgramme, uuid.UUID(induction["id"]))
    legacy.department_id = world.departments["OPS"].id  # As inductions created before 1 Dec 2026 were.
    db.commit()

    result = assign(admin, induction, batch, finance, world.outsider)
    assert len(result["assigned"]) == 2 and result["skipped"] == []
    db.expire_all()
    assert db.get(InductionProgramme, legacy.id).department_id == world.departments["OPS"].id  # Kept unchanged.
    admin.patch(f"/admin/inductions/{induction['id']}", json={"name": "Ops Induction"})
    db.expire_all()
    assert db.get(InductionProgramme, legacy.id).department_id == world.departments["OPS"].id


# ---------- Any department can join ----------

def test_employees_of_every_department_are_eligible_and_keep_their_own_department(world, db, client_for, finance):
    admin = client_for(world.admin)
    (hr, hr_batch), _ = hr_and_it(admin)
    people = admin.get(f"/admin/inductions/{hr['id']}/batches/{hr_batch['id']}/eligible").json()["data"]
    by_id = {p["employee_id"]: p for p in people}
    for employee, department in ((finance, "Finance"), (world.outsider, "Cx"), (world.employee, "Ops")):
        row = by_id[str(employee.id)]
        assert (row["eligible"], row["state"], row["department"]) == (True, "ELIGIBLE", department)

    result = assign(admin, hr, hr_batch, finance, world.outsider, world.employee)
    assert len(result["assigned"]) == 3 and result["skipped"] == []
    stored = {a.employee_id: a.department_id for a in db.scalars(select(InductionAssignment))}
    assert stored[finance.id] == world.departments["FIN"].id  # The employee's own department, at assignment time.
    db.expire_all()
    assert db.get(Employee, finance.id).department_id == world.departments["FIN"].id
    members = {m["employee_id"]: m for m in admin.get(f"/admin/inductions/{hr['id']}/members").json()["data"]}
    assert members[str(finance.id)]["department"] == "Finance" and members[str(finance.id)]["status"] == "ASSIGNED"


def test_new_and_imported_employees_of_any_department_join_the_batch(world, db, client_for, finance):
    admin = client_for(world.admin)
    hr, batch = create(admin, "HR Induction")
    single = admin.post(
        f"/admin/inductions/{hr['id']}/batches/{batch['id']}/employees",
        json={"full_name": "Nia Rao", "employee_code": "N100", "work_email": "nia.rao@test.example", "joining_date": "2026-11-02", "department_id": str(world.departments["FIN"].id)},
    )
    assert single.status_code == 200, single.text
    assert single.json()["data"]["employee"]["department"] == "Finance"

    content = b"Full Name,Employee Number,Email,Date of Joining,Department\nOmar Shah,N101,omar.shah@test.example,02/11/2026,CX\nPia Das,N102,pia.das@test.example,02/11/2026,FIN\n"
    base = f"/admin/inductions/{hr['id']}/batches/{batch['id']}/employees/import"
    preview = admin.post(f"{base}/preview", files={"file": ("joiners.csv", content, "text/csv")}).json()["data"]
    assert preview["ready"] is True, preview
    imported = admin.post(base, files={"file": ("joiners.csv", content, "text/csv")})
    assert imported.status_code == 200, imported.text
    assert imported.json()["data"]["created"] == 2

    departments = {e.employee_code: e.department.code for e in db.scalars(select(Employee).where(Employee.employee_code.in_(["N100", "N101", "N102"])))}
    assert departments == {"N100": "FIN", "N101": "CX", "N102": "FIN"}
    assert count(db, InductionBatchMember, InductionBatchMember.batch_id == uuid.UUID(batch["id"])) == 3
    # They can be assigned straight away, whatever their department.
    joined = [e for e in db.scalars(select(Employee).where(Employee.employee_code.in_(["N100", "N101", "N102"])))]
    assert len(assign(admin, hr, batch, *joined)["assigned"]) == 3


def test_inactive_and_non_learner_checks_still_apply(world, db, client_for, finance):
    admin = client_for(world.admin)
    hr, batch = create(admin, "HR Induction")
    finance.employment_status = "INACTIVE"
    db.commit()
    result = assign(admin, hr, batch, finance)
    assert result["assigned"] == [] and result["skipped"][0]["reason"] == "Inactive employees cannot be assigned."
    eligible = {p["employee_id"] for p in admin.get(f"/admin/inductions/{hr['id']}/batches/{batch['id']}/eligible").json()["data"]}
    assert str(finance.id) not in eligible


# ---------- Several inductions per employee, each once ----------

def test_one_employee_joins_both_inductions_and_each_is_assigned_once(world, db, client_for, finance):
    admin = client_for(world.admin)
    (hr, hr_batch), (it, it_batch) = hr_and_it(admin)
    assert len(assign(admin, hr, hr_batch, finance)["assigned"]) == 1
    assert len(assign(admin, it, it_batch, finance)["assigned"]) == 1  # Another induction is a separate assignment.

    # The same request again, and the same induction in another batch, add nothing.
    again = assign(admin, hr, hr_batch, finance)
    assert again["assigned"] == [] and again["skipped"][0]["reason"].startswith("Already assigned in this batch")
    second_batch = admin.post(f"/admin/inductions/{hr['id']}/batches", json={"year": 2026, "month": 12, "batch_number": 1}).json()["data"]
    elsewhere = assign(admin, hr, second_batch, finance)
    assert elsewhere["assigned"] == [] and "Already assigned to HR Induction in November 2026 · Batch 1" in elsewhere["skipped"][0]["reason"]
    states = {p["employee_id"]: p["state"] for p in admin.get(f"/admin/inductions/{hr['id']}/batches/{second_batch['id']}/eligible").json()["data"]}
    assert states[str(finance.id)] == "ASSIGNED_OTHER_BATCH"
    # Assigned to IT never shows as a reason not to join HR, and the other way round.
    it_states = {p["employee_id"]: p for p in admin.get(f"/admin/inductions/{it['id']}/batches/{it_batch['id']}/eligible").json()["data"]}
    assert it_states[str(finance.id)]["state"] == "ASSIGNED_HERE"

    assert count(db, InductionAssignment, InductionAssignment.employee_id == finance.id) == 2
    for induction in (hr, it):
        members = admin.get(f"/admin/inductions/{induction['id']}/members").json()["data"]
        assert [(m["employee_id"], m["status"]) for m in members] == [(str(finance.id), "ASSIGNED")]
        records = admin.get(f"/admin/inductions/{induction['id']}/records/assessment").json()["data"]
        assert records["total"] == 1


def test_the_database_allows_one_assignment_attempt_and_feedback_per_employee_per_induction(world, db, client_for, finance):
    admin = client_for(world.admin)
    (hr, hr_batch), (it, it_batch) = hr_and_it(admin)
    assign(admin, hr, hr_batch, finance)
    second_batch = admin.post(f"/admin/inductions/{hr['id']}/batches", json={"year": 2026, "month": 12, "batch_number": 1}).json()["data"]
    duplicate = InductionAssignment(employee_id=finance.id, induction_id=uuid.UUID(hr["id"]), batch_id=uuid.UUID(second_batch["id"]), status="ASSIGNED", assigned_at=NOW)
    db.add(duplicate)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()
    # Another induction is allowed for the same employee.
    db.add(InductionAssignment(employee_id=finance.id, induction_id=uuid.UUID(it["id"]), batch_id=uuid.UUID(it_batch["id"]), status="ASSIGNED", assigned_at=NOW))
    db.commit()
    rows = db.execute(
        text("SELECT conrelid::regclass::text, conname FROM pg_constraint WHERE contype = 'u' AND conrelid::regclass::text IN ('induction_assignments', 'induction_attempts', 'induction_feedback')")
    ).all()
    found = {(table, name) for table, name in rows}
    assert {("induction_assignments", "uq_induction_assignment_employee"), ("induction_attempts", "uq_induction_attempt_employee"), ("induction_feedback", "uq_induction_feedback_employee")} <= found
    assert not any(name.endswith("_employee_id_key") for _, name in found)  # The module-wide rule is gone.


def test_concurrent_assignment_requests_create_one_assignment(world, db, client_for, finance):
    admin = client_for(world.admin)
    hr, batch = create(admin, "HR Induction")
    clients = [client_for(world.admin) for _ in range(4)]
    barrier = threading.Barrier(len(clients))
    outcomes: list[dict] = []

    def send(client):
        barrier.wait()
        outcomes.append(client.post(f"/admin/inductions/{hr['id']}/assignments", json={"batch_id": batch["id"], "employee_ids": [str(finance.id)]}).json()["data"])

    threads = [threading.Thread(target=send, args=(c,)) for c in clients]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert sum(len(o["assigned"]) for o in outcomes) == 1
    assert sum(len(o["skipped"]) for o in outcomes) == len(clients) - 1
    assert count(db, InductionAssignment, InductionAssignment.employee_id == finance.id) == 1
    assert count(db, InductionBatchMember, InductionBatchMember.employee_id == finance.id) == 1


# ---------- Taking both: independent assessments, feedback and status ----------

def test_both_inductions_are_taken_in_order_and_stay_independent(world, db, client_for, finance):
    admin = client_for(world.admin)
    (hr, hr_batch), (it, it_batch) = hr_and_it(admin)
    clock.freeze(NOW)
    assign(admin, it, it_batch, finance)  # Assigned first, so it comes first.
    clock.freeze(NOW + timedelta(minutes=1))
    assign(admin, hr, hr_batch, finance)
    clock.freeze(NOW + timedelta(minutes=2))
    by_name = {a.induction.name: str(a.id) for a in db.scalars(select(InductionAssignment).where(InductionAssignment.employee_id == finance.id))}
    me = client_for(finance)

    state = access(me)
    assert state["access_status"] == "INDUCTION_REQUIRED"
    assert (state["induction"]["induction_name"], state["induction"]["pending"]) == ("IT Induction", 2)
    assert [q["induction_name"] for q in state["induction"]["queue"]] == ["IT Induction", "HR Induction"]
    mine = me.get("/me/induction").json()["data"]
    assert (mine["assignment_id"], mine["facts"]["question_count"], mine["pending"]) == (by_name["IT Induction"], 2, 2)
    assert [i["induction"]["name"] for i in mine["inductions"]] == ["IT Induction", "HR Induction"]
    blocked = me.get("/me/dashboard")  # The workspace stays closed, on the server.
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "INDUCTION_REQUIRED"

    # IT first: its own paper and pass mark.
    it_attempt = take(me, by_name["IT Induction"], correct=False)
    assert [q["question_text"] for q in it_attempt["questions"]] == ["Who resets passwords?", "How are laptops locked?"]
    assert it_attempt["training_title"] == "IT Induction Assessment"
    # Its feedback is owed before HR can start; HR's assessment cannot jump the queue.
    state = access(me)
    assert (state["access_status"], state["induction"]["induction_name"]) == ("INDUCTION_FEEDBACK_REQUIRED", "IT Induction")
    early = me.post("/me/induction/attempt", json={"instructions_acknowledged": True, "assignment_id": by_name["HR Induction"]})
    assert early.status_code == 409 and early.json()["error"]["code"] == "INDUCTION_FEEDBACK_PENDING"
    it_form = me.get(f"/me/induction/feedback?assignment_id={by_name['IT Induction']}").json()["data"]
    assert [q["text"] for q in it_form["questions"]] == ["How clear were the IT policies?", "Rate the laptop handover"]
    saved = give_feedback(me, by_name["IT Induction"])
    assert saved["submitted"] is True and saved["access_state"]["induction"]["induction_name"] == "HR Induction"

    # Completing IT did not complete or change HR.
    status = {a.induction.name: a.status for a in db.scalars(select(InductionAssignment).where(InductionAssignment.employee_id == finance.id))}
    assert status == {"IT Induction": "COMPLETED", "HR Induction": "ASSIGNED"}
    state = access(me)
    assert (state["access_status"], state["induction"]["induction_name"], state["induction"]["pending"]) == ("INDUCTION_REQUIRED", "HR Induction", 1)

    # HR next: its own paper and feedback questions.
    hr_attempt = take(me, by_name["HR Induction"])
    assert [q["question_text"] for q in hr_attempt["questions"]] == ["Where is the leave policy?"]
    hr_form = me.get("/me/induction/feedback").json()["data"]  # Without an ID: the one owed now.
    assert (hr_form["assignment_id"], [q["text"] for q in hr_form["questions"]]) == (by_name["HR Induction"], ["How useful was the HR session?"])
    give_feedback(me, by_name["HR Induction"])
    assert access(me)["access_status"] == "DASHBOARD_ALLOWED"

    # Results and records stay separate.
    attempts = {a.induction.name: a for a in db.scalars(select(InductionAttempt).where(InductionAttempt.employee_id == finance.id))}
    assert (attempts["IT Induction"].result_status, attempts["HR Induction"].result_status) == ("NOT_PASSED", "PASSED")
    assert count(db, InductionFeedback, InductionFeedback.employee_id == finance.id) == 2
    it_result = me.get(f"/me/induction/attempts/{it_attempt['attempt_id']}/result").json()["data"]
    assert (it_result["induction_name"], it_result["result_status"], it_result["assignment_id"]) == ("IT Induction", "NOT_PASSED", by_name["IT Induction"])
    for induction, result in ((it, "NOT_PASSED"), (hr, "PASSED")):
        rows = admin.get(f"/admin/inductions/{induction['id']}/records/assessment").json()["data"]["rows"]
        assert [(r["employee"]["id"], r["result_status"], r["status"]) for r in rows] == [(str(finance.id), result, "COMPLETED")]
        feedback = admin.get(f"/admin/inductions/{induction['id']}/records/feedback").json()["data"]["rows"]
        assert len(feedback) == 1
    mine = me.get(f"/me/induction?assignment_id={by_name['IT Induction']}").json()["data"]
    assert (mine["induction"]["name"], mine["status"], mine["attempt"]["result_status"]) == ("IT Induction", "COMPLETED", "NOT_PASSED")
    assert me.get("/auth/me").json()["data"]["user"]["features"]["induction"] is True


def test_the_one_attempt_rule_holds_separately_for_each_induction(world, db, client_for, finance):
    admin = client_for(world.admin)
    (hr, hr_batch), (it, it_batch) = hr_and_it(admin)
    assign(admin, hr, hr_batch, finance)
    assign(admin, it, it_batch, finance)
    ids = {a.induction.name: str(a.id) for a in db.scalars(select(InductionAssignment).where(InductionAssignment.employee_id == finance.id))}
    me = client_for(finance)

    first = me.post("/me/induction/attempt", json={"instructions_acknowledged": True, "assignment_id": ids["HR Induction"]}).json()["data"]
    # A repeated start resumes the same attempt; another induction cannot start while it runs.
    assert me.post("/me/induction/attempt", json={"instructions_acknowledged": True, "assignment_id": ids["HR Induction"]}).json()["data"]["attempt_id"] == first["attempt_id"]
    busy = me.post("/me/induction/attempt", json={"instructions_acknowledged": True, "assignment_id": ids["IT Induction"]})
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "ANOTHER_INDUCTION_IN_PROGRESS"
    me.post(f"/me/induction/attempts/{first['attempt_id']}/submit")
    give_feedback(me, ids["HR Induction"])

    retake = me.post("/me/induction/attempt", json={"instructions_acknowledged": True, "assignment_id": ids["HR Induction"]})
    assert retake.status_code == 409 and retake.json()["error"]["code"] == "INDUCTION_ALREADY_TAKEN"
    take(me, ids["IT Induction"])  # IT still has its own one attempt.
    again = me.post("/me/induction/attempt", json={"instructions_acknowledged": True, "assignment_id": ids["IT Induction"]})
    assert again.status_code == 409 and again.json()["error"]["code"] == "INDUCTION_ALREADY_TAKEN"
    assert count(db, InductionAttempt, InductionAttempt.employee_id == finance.id) == 2
    # Feedback is saved once per induction: a repeat returns the saved record.
    give_feedback(me, ids["IT Induction"])
    give_feedback(me, ids["IT Induction"])
    assert count(db, InductionFeedback, InductionFeedback.employee_id == finance.id) == 2


def test_concurrent_starts_of_two_inductions_open_one_attempt(world, db, client_for, finance):
    admin = client_for(world.admin)
    (hr, hr_batch), (it, it_batch) = hr_and_it(admin)
    assign(admin, hr, hr_batch, finance)
    assign(admin, it, it_batch, finance)
    ids = [str(a.id) for a in db.scalars(select(InductionAssignment).where(InductionAssignment.employee_id == finance.id))]
    clients = [client_for(finance), client_for(finance)]
    barrier = threading.Barrier(2)
    codes: list[int] = []

    def start(client, assignment_id):
        barrier.wait()
        codes.append(client.post("/me/induction/attempt", json={"instructions_acknowledged": True, "assignment_id": assignment_id}).status_code)

    threads = [threading.Thread(target=start, args=(c, i)) for c, i in zip(clients, ids, strict=True)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert sorted(codes) == [200, 409]
    assert count(db, InductionAttempt, InductionAttempt.employee_id == finance.id) == 1


def test_an_assignment_id_of_someone_else_is_never_resolved(world, db, client_for, finance):
    admin = client_for(world.admin)
    (hr, hr_batch), _ = hr_and_it(admin)
    assign(admin, hr, hr_batch, finance)
    theirs = str(db.scalar(select(InductionAssignment.id).where(InductionAssignment.employee_id == finance.id)))
    other = client_for(world.outsider)
    assert other.get(f"/me/induction?assignment_id={theirs}").status_code == 404
    assert other.get(f"/me/induction/feedback?assignment_id={theirs}").status_code == 404
    assert other.post("/me/induction/attempt", json={"instructions_acknowledged": True, "assignment_id": theirs}).status_code == 404
    assert other.post("/me/induction/feedback", json={"assignment_id": theirs, "ratings": {}, **SIGNED}).status_code == 404
    assert count(db, InductionAttempt) == 0


def test_removing_a_member_from_one_induction_leaves_their_other_induction(world, db, client_for, finance):
    admin = client_for(world.admin)
    (hr, hr_batch), (it, it_batch) = hr_and_it(admin)
    assign(admin, hr, hr_batch, finance)
    assign(admin, it, it_batch, finance)
    removed = admin.delete(f"/admin/inductions/{hr['id']}/batches/{hr_batch['id']}/members/{finance.id}")
    assert removed.status_code == 200 and removed.json()["data"]["outcome"] == "ASSIGNMENT_CANCELLED"
    remaining = list(db.scalars(select(InductionAssignment).where(InductionAssignment.employee_id == finance.id)))
    assert [a.induction.name for a in remaining] == ["IT Induction"]
    assert access(client_for(finance))["induction"]["induction_name"] == "IT Induction"
