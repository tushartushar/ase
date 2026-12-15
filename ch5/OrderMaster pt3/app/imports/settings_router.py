from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict

import app.imports.store as store
import app.resolution.tenancy as tenancy
from app.imports.driver import settings_for
from app.imports.models import ImportSettings, Rung

router = APIRouter(prefix="/import-settings", tags=["import-settings"])


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rung: Rung


def _tenant(raw: str) -> str:
    try:
        return tenancy.extract_tenant_header(raw)
    except ValueError:
        raise HTTPException(status_code=422, detail="X-Tenant-Id header is required")


@router.get("")
def get_import_settings(x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    """Governed by api/import-settings.openapi.yaml. Unset means act_with_approval."""
    return {"rung": settings_for(_tenant(x_tenant_id)).rung.value}


@router.put("")
def put_import_settings(body: SettingsBody, x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    """Any rung, either direction: it is the merchant's own policy (FR-030).
    Runs already created keep the rung they started with."""
    tenant = _tenant(x_tenant_id)
    store.settings[tenant] = ImportSettings(tenant_id=tenant, rung=body.rung)
    return {"rung": body.rung.value}
