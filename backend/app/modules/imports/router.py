"""Import Centre APIs for L&D."""
import csv
import io
import uuid

from fastapi import APIRouter, Body, Depends, File, Form, UploadFile
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.styles import Font
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.audit import record_audit
from app.core.clock import utcnow
from app.core.config import get_settings
from app.core.db import get_db
from app.core.deps import CurrentUser, require_admin
from app.core.enums import ImportStatus, ImportType
from app.core.errors import conflict, not_found
from app.core.ratelimit import expensive
from app.core.responses import iso, ok
from app.core.routing import ReleasingRoute
from app.models import ImportJob, Training
from app.modules.imports import parsing, pdf_blocks, service
from app.modules.imports import question_format as qf
from app.modules.training.locks import hold_trainings

router = APIRouter(route_class=ReleasingRoute, prefix="/admin/imports", tags=["Import Centre"])

XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def training_ref(training: Training) -> dict:
    return {"id": str(training.id), "code": training.training_code, "title": training.title, "status": training.status}


def resolved_trainings(db: Session, job: ImportJob) -> list[dict]:
    """The trainings that accepted question rows link to, so every import shows where its questions go.
    Older imports named the training on each row; newer ones always have one selected training."""
    if job.training is not None:
        return [training_ref(job.training)]
    ids = {r.payload["training_id"] for r in job.rows if r.row_status in ("VALID", "IMPORTED") and r.payload and r.payload.get("training_id")}
    if job.import_type != ImportType.QUESTIONS or not ids:
        return []
    trainings = db.scalars(select(Training).where(Training.id.in_([uuid.UUID(i) for i in ids])).order_by(Training.title)).all()
    return [training_ref(t) for t in trainings]


def job_view(job: ImportJob, with_rows: bool = True, db: Session | None = None) -> dict:
    data = {
        "id": str(job.id),
        "import_type": job.import_type,
        "file_name": job.file_name,
        "status": job.status,
        "total_rows": job.total_rows,
        "accepted_rows": job.accepted_rows,
        "rejected_rows": job.rejected_rows,
        "created_at": iso(job.created_at),
        "completed_at": iso(job.completed_at),
        # The training and test type selected in the Import Centre. None for completion imports; question imports
        # made before test types existed have no test type (and older file-based ones no training either).
        "training": training_ref(job.training) if job.training else None,
        "test_type": job.test_type,
    }
    if with_rows:
        data["trainings"] = resolved_trainings(db, job) if db is not None else []
        data["rows"] = [{"row": r.row_number, "record": r.record_label, "status": r.row_status, "errors": r.errors, **row_department(job, r)} for r in job.rows]
        # Department-wise trainings need a department on every question; the page explains the rule.
        data["department_wise"] = bool(job.training is not None and job.training.department_wise_questions)
        # Notes on accepted rows. Before commit they say what will happen; after commit, what did.
        accepted = [r for r in job.rows if r.row_status in ("VALID", "IMPORTED")]
        data["assessments_not_scheduled"] = sum(1 for r in accepted if any(e["field"] == "assessment" for e in r.errors))
        data["assignments_created"] = sum(1 for r in accepted if any(e["field"] == "assignment" for e in r.errors))
        # Every row outcome, so the page can say exactly what will be (or was) imported and what was skipped.
        data["counts"] = {status: sum(1 for r in job.rows if r.row_status == status) for status in ROW_STATUSES}
        # A question preview validated with the old template cannot be imported; it must be validated again.
        data["needs_revalidation"] = job.status == ImportStatus.READY and service.outdated_question_preview(job)
        # Imported questions are Easy: when the selected test's difficulty mix needs Medium or Hard ones, say so.
        data["difficulty_notice"] = service.difficulty_notice(db, job) if db is not None else None
    return data


ROW_STATUSES = ("VALID", "IMPORTED", "DUPLICATE", "CONFLICT", "INVALID")


def row_department(job: ImportJob, row) -> dict:
    """The department a question row goes to: a named department, or None with legacy True for a question without
    one (used only while the training is not department-wise). Rows that will not be imported show nothing."""
    if job.import_type != ImportType.QUESTIONS or row.row_status not in ("VALID", "IMPORTED") or not row.payload:
        return {}
    name = row.payload.get("department_name")
    return {"department": name, "department_code": row.payload.get("department_code"), "legacy": not row.payload.get("department_id")}


@router.get("")
def list_jobs(_: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    jobs = db.scalars(select(ImportJob).where(ImportJob.deleted_at.is_(None)).options(selectinload(ImportJob.training)).order_by(ImportJob.created_at.desc()).limit(50)).all()
    return ok([job_view(j, with_rows=False) for j in jobs])


@router.get("/templates/{import_type}")
def template(import_type: ImportType, format: str = "csv", _: CurrentUser = Depends(require_admin)) -> Response:
    rows = service.template_rows(import_type)
    name = f"traincheck-{import_type.lower()}-template"
    if format == "pdf" and import_type == ImportType.QUESTIONS:
        return Response(pdf_blocks.template_pdf(service.question_samples()), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'})
    if format == "xlsx":
        workbook = Workbook()
        sheet = workbook.active
        for row in rows:
            sheet.append(row)
        if import_type == ImportType.QUESTIONS:
            # Only the first sheet is imported, so the instructions can sit on a second one.
            sheet.title = "Questions"
            for cell in sheet[1]:
                cell.font = Font(bold=True)
            notes = workbook.create_sheet("Instructions")
            for line in qf.SPREADSHEET_INSTRUCTIONS:
                notes.append([line])
            notes["A1"].font = Font(bold=True)
            notes.column_dimensions["A"].width = 120
        buffer = io.BytesIO()
        workbook.save(buffer)
        return Response(buffer.getvalue(), media_type=XLSX_TYPE, headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})
    buffer = io.StringIO()
    csv.writer(buffer).writerows(rows)
    return Response("﻿" + buffer.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


# Upload and replace are plain (synchronous) handlers on purpose: FastAPI runs them in its worker thread pool, with
# their own database session. Parsing and validating a file is slow synchronous work; inside an async handler it
# would run on the event loop and hold up every other request served by this worker, assessment saves included.
# The multipart body has already been received when the handler runs, so reading it here does not wait on the network.
@router.post("", dependencies=[expensive("import")])
def upload(
    import_type: ImportType = Form(...),
    file: UploadFile = File(...),
    training_id: str | None = Form(default=None),
    test_type: str | None = Form(default=None),
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Validates and previews. Nothing is applied until the commit call.

    Question imports must name one training (training_id) and one test type (test_type: PRE_TEST or POST_TEST).
    Every question is linked to that training for that test only. Both are saved with the preview.
    """
    training = service.selected_training(db, training_id)
    chosen_test = service.selected_test_type(test_type)
    service.check_selections(import_type, training, chosen_test)
    limit = get_settings().max_upload_bytes
    content = file.file.read(limit + 1)
    questions = import_type == ImportType.QUESTIONS
    rows = parsing.read_table(file.filename or "upload", content, limit, allow_pdf=questions, typed_cells=questions)
    job = service.create_job(db, import_type, file.filename or "upload", rows, user.id, training, chosen_test)
    record_audit(db, user.id, "IMPORT_VALIDATED", "import_job", job.id, after={"type": import_type, "valid": job.accepted_rows, "rejected": job.rejected_rows, "training": training.training_code if training else None, "test_type": chosen_test})
    db.commit()
    db.refresh(job)
    return ok(job_view(job, db=db))


def _job(db: Session, job_id: uuid.UUID, lock: bool = False) -> ImportJob:
    """`lock=True` holds the job row until the request commits, so two commits, edits or deletes of the same
    import run one after the other and the second sees the first one's result."""
    if lock and db.execute(select(ImportJob.id).where(ImportJob.id == job_id).with_for_update()).first() is None:
        raise not_found()
    job = db.scalar(select(ImportJob).options(selectinload(ImportJob.rows)).where(ImportJob.id == job_id).execution_options(populate_existing=True))
    if job is None or job.deleted_at is not None:
        raise not_found()
    return job


def _hold_job_trainings(db: Session, job_id: uuid.UUID, *extra: str | None) -> None:
    """Takes the locks of the trainings this request may write to (training.locks) before the job's row lock, the
    order a permanent training deletion relies on. Trainings already gone are skipped; the commit reports them."""
    job = db.scalar(select(ImportJob).options(selectinload(ImportJob.rows)).where(ImportJob.id == job_id))
    ids = service.job_training_ids(job) if job is not None else set()
    for raw in extra:
        if not raw or not raw.strip():
            continue
        try:
            ids.add(uuid.UUID(raw.strip()))
        except ValueError:
            continue
    hold_trainings(db, ids)


@router.get("/{job_id}")
def get_job(job_id: uuid.UUID, _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    return ok(job_view(_job(db, job_id), db=db))


class CommitIn(BaseModel):
    """Optional: the training and test type the page shows while confirming. They are compared, never applied."""

    model_config = ConfigDict(extra="forbid")
    training_id: str | None = Field(default=None, max_length=64)
    test_type: str | None = Field(default=None, max_length=20)


@router.post("/{job_id}/commit", dependencies=[expensive("import")])
def commit(job_id: uuid.UUID, body: CommitIn | None = Body(default=None), user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    _hold_job_trainings(db, job_id)
    job = _job(db, job_id, lock=True)
    if body is not None:
        service.check_commit_selection(job, body.training_id, body.test_type)
    service.commit_job(db, job, user.id)
    record_audit(db, user.id, "IMPORT_COMMITTED", "import_job", job.id, after={"imported": job.accepted_rows, "rejected": job.rejected_rows, "training": job.training.training_code if job.training else None, "test_type": job.test_type})
    recheck = service.recheck_scheduling(db, job, user.id)
    db.commit()
    db.refresh(job)
    return ok({**job_view(job, db=db), "scheduling_recheck": recheck})


@router.post("/{job_id}/cancel")
def cancel(job_id: uuid.UUID, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    job = _job(db, job_id, lock=True)
    if job.status != ImportStatus.READY:
        raise conflict("IMPORT_ALREADY_PROCESSED", "This import has already been processed.")
    job.status = ImportStatus.CANCELLED
    record_audit(db, user.id, "IMPORT_CANCELLED", "import_job", job.id)
    db.commit()
    return ok({"cancelled": True})


@router.post("/{job_id}/replace", dependencies=[expensive("import")])
def replace(
    job_id: uuid.UUID,
    file: UploadFile = File(...),
    training_id: str | None = Form(default=None),
    test_type: str | None = Form(default=None),
    user: CurrentUser = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    """Edits an import that was never applied: a corrected file, training and test type are validated into the same entry."""
    _hold_job_trainings(db, job_id, training_id)
    job = _job(db, job_id, lock=True)
    if job.status not in service.UNAPPLIED_STATUSES:
        raise conflict("IMPORT_ALREADY_PROCESSED", "This import has already been imported and can no longer be edited.")
    training = service.selected_training(db, training_id)
    chosen_test = service.selected_test_type(test_type)
    service.check_selections(ImportType(job.import_type), training, chosen_test)
    limit = get_settings().max_upload_bytes
    content = file.file.read(limit + 1)
    questions = job.import_type == ImportType.QUESTIONS
    rows = parsing.read_table(file.filename or "upload", content, limit, allow_pdf=questions, typed_cells=questions)
    before = {"file": job.file_name, "training": job.training.training_code if job.training else None, "test_type": job.test_type, "valid": job.accepted_rows, "rejected": job.rejected_rows}
    service.replace_job(db, job, file.filename or "upload", rows, user.id, training, chosen_test)
    record_audit(db, user.id, "IMPORT_EDITED", "import_job", job.id, before=before, after={"file": job.file_name, "training": training.training_code if training else None, "test_type": chosen_test, "valid": job.accepted_rows, "rejected": job.rejected_rows})
    db.commit()
    db.refresh(job)
    return ok(job_view(job, db=db))


@router.delete("/{job_id}")
def delete(job_id: uuid.UUID, user: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    job = _job(db, job_id, lock=True)
    history_only = job.status in (ImportStatus.COMPLETED, ImportStatus.COMPLETED_WITH_ERRORS)
    if not history_only and job.status not in service.UNAPPLIED_STATUSES:
        raise conflict("IMPORT_ALREADY_PROCESSED", "This import cannot be deleted while it is being processed.")
    record_audit(db, user.id, "IMPORT_DELETED", "import_job", job.id, before={"file": job.file_name, "type": job.import_type, "status": job.status, "rows": job.total_rows}, after={"history_only": history_only})
    if history_only:
        # Preserve completion foreign keys, imported records and the original row outcomes.
        job.deleted_at = utcnow()
    else:
        db.delete(job)
    db.commit()
    return ok({"deleted": True})


@router.get("/{job_id}/error-report")
def error_report(job_id: uuid.UUID, _: CurrentUser = Depends(require_admin), db: Session = Depends(get_db)) -> Response:
    job = _job(db, job_id)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Row", "Record", "Status", "Field", "Problem"])
    for row in job.rows:
        for error in row.errors:
            writer.writerow([row.row_number, _safe(row.record_label or ""), row.row_status, error["field"], _safe(error["message"])])
    return Response("﻿" + buffer.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="traincheck-import-errors.csv"'})


def _safe(value: str) -> str:
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value
