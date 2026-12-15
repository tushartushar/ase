from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

import app.resolution.tenancy as tenancy
from app.imports import driver, summary
from app.imports.lifecycle import TransitionRefused
from app.imports.models import ImportRun
from app.imports.publisher import StaleBatch
from app.imports.sheet import MAX_BYTES, SheetRejected
from app.imports.template import TemplateMismatch

router = APIRouter(prefix="/import-runs", tags=["import-runs"])

NON_BLANK = r"\S"


class CreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supplier: str = Field(min_length=1, pattern=NON_BLANK)
    instruction: str = Field(min_length=1, pattern=NON_BLANK)
    sheet_csv: str = Field(min_length=1, max_length=MAX_BYTES)


class AnswerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1, pattern=NON_BLANK)


class SendBackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str = Field(min_length=1, pattern=NON_BLANK)


class PublishBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


def _tenant(raw: str) -> str:
    try:
        return tenancy.extract_tenant_header(raw)
    except ValueError:
        raise HTTPException(status_code=422, detail="X-Tenant-Id header is required")


def serialize_run(run: ImportRun) -> dict:
    """The contract's Run schema (api/import-runs.openapi.yaml)."""
    return {
        "id": run.id,
        "supplier": run.supplier,
        "rung": run.rung.value,
        "status": run.status.value,
        "failure_reason": run.failure_reason,
        "pending_question": run.pending_question,
        "last_exit_check": None if run.last_exit_check is None else run.last_exit_check.model_dump(mode="json"),
        "summary": summary.build(run),
        "publish_outcome": None if run.publish_outcome is None else run.publish_outcome.model_dump(mode="json"),
        "agent_release_id": None if run.agent_release is None else run.agent_release.release_id,
        "notification": None if run.notification is None else run.notification.model_dump(mode="json"),
        "reviewed_hash": run.reviewed_hash,
        "published_hash": run.published_hash,
        "turns_used": run.turns_used,
    }


def _call(fn, *args):
    try:
        return serialize_run(fn(*args))
    except driver.RunNotVisible:
        raise HTTPException(status_code=404, detail="Import run not found")
    except driver.RunBusy:
        raise HTTPException(status_code=409, detail="The run is busy with another request")
    except (TransitionRefused, StaleBatch) as refused:
        raise HTTPException(status_code=409, detail=str(refused))


@router.post("", status_code=201)
def create_import_run(body: CreateBody, request: Request, x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    """Governed by api/import-runs.openapi.yaml."""
    tenant = _tenant(x_tenant_id)
    try:
        run = driver.create_run(tenant, body.supplier, body.instruction, body.sheet_csv, request.app.state.import_agent)
    # A schema-valid sheet the host cannot use is refused with 409 and no run is
    # created; 422 stays for malformed requests (research R16, as 004 R12).
    except TemplateMismatch as mismatch:
        raise HTTPException(status_code=409, detail={"message": str(mismatch), "missing": mismatch.missing,
                                                     "unknown": mismatch.unknown})
    except SheetRejected as rejected:
        raise HTTPException(status_code=409, detail=str(rejected))
    return serialize_run(run)


@router.get("/{run_id}")
def get_import_run(run_id: str, x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    return _call(driver.get_run, _tenant(x_tenant_id), run_id)


@router.post("/{run_id}/answers")
def answer_import_run(run_id: str, body: AnswerBody, request: Request,
                      x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    return _call(driver.answer, _tenant(x_tenant_id), run_id, body.answer, request.app.state.import_agent)


@router.post("/{run_id}/send-back")
def send_back_import_run(run_id: str, body: SendBackBody, request: Request,
                         x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    return _call(driver.send_back, _tenant(x_tenant_id), run_id, body.comment, request.app.state.import_agent)


@router.post("/{run_id}/publish")
def publish_import_run(run_id: str, body: PublishBody, x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    return _call(driver.publish_run, _tenant(x_tenant_id), run_id, body.batch_hash)


@router.post("/{run_id}/discard")
def discard_import_run(run_id: str, x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    return _call(driver.discard, _tenant(x_tenant_id), run_id)


@router.get("/{run_id}/trajectory")
def get_import_run_trajectory(run_id: str, x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    tenant = _tenant(x_tenant_id)
    try:
        run = driver.get_run(tenant, run_id)
    except driver.RunNotVisible:
        raise HTTPException(status_code=404, detail="Import run not found")
    return {
        "run_id": run.id,
        "agent_release": None if run.agent_release is None else run.agent_release.model_dump(mode="json"),
        "entries": [e.model_dump(mode="json") for e in run.trajectory],
    }
