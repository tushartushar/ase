from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request, Response

import app.resolution.tenancy as tenancy
from app.catalog import service
from app.catalog.models import ProductIn

router = APIRouter(prefix="/products", tags=["catalog"])


def _tenant(raw: str) -> str:
    try:
        return tenancy.extract_tenant_header(raw)
    except ValueError:
        raise HTTPException(status_code=422, detail="X-Tenant-Id header is required")


def _out(product) -> dict:
    return product.model_dump(mode="json", exclude={"locked", "created_at", "published_at"})


def _run(call):
    try:
        return call()
    except service.ProductNotVisible:
        raise HTTPException(status_code=404, detail="Product not found")
    except service.ProductNotEditable:
        raise HTTPException(status_code=409, detail="Only an unlocked draft can be changed")


SEARCH_PARAMS = {"text", "supplier", "supplier_sku", "product_type", "include_drafts"}


@router.get("")
def search_products(
    request: Request,
    x_tenant_id: str = Header(..., alias="X-Tenant-Id"),
    text: Optional[str] = None,
    supplier: Optional[str] = None,
    supplier_sku: Optional[str] = None,
    product_type: Optional[str] = None,
    include_drafts: bool = False,
) -> list[dict]:
    """Governed by api/catalog.openapi.yaml. An unknown parameter is refused,
    so a typo such as include_draft=true cannot silently change the results."""
    unknown = sorted(set(request.query_params) - SEARCH_PARAMS)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown query parameter(s): {', '.join(unknown)}")
    found = service.search(_tenant(x_tenant_id), text, supplier, supplier_sku, product_type, include_drafts)
    return [_out(p) for p in found]


@router.post("", status_code=201)
def create_draft(body: ProductIn, x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    return _out(service.create_draft(_tenant(x_tenant_id), body))


@router.get("/{product_id}")
def get_product(product_id: str, x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    tenant = _tenant(x_tenant_id)
    return _out(_run(lambda: service.get_product(tenant, product_id)))


@router.put("/{product_id}")
def replace_draft(product_id: str, body: ProductIn, x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    tenant = _tenant(x_tenant_id)
    return _out(_run(lambda: service.replace_draft(tenant, product_id, body)))


@router.delete("/{product_id}", status_code=204)
def delete_draft(product_id: str, x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> Response:
    tenant = _tenant(x_tenant_id)
    _run(lambda: service.delete_draft(tenant, product_id))
    return Response(status_code=204)


@router.post("/{product_id}/validate")
def validate_product(product_id: str, x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    tenant = _tenant(x_tenant_id)
    problems = _run(lambda: service.validate_product(tenant, product_id))
    return {"valid": not problems, "problems": [p.model_dump(mode="json") for p in problems]}


@router.post("/{product_id}/publish")
def publish_product(product_id: str, x_tenant_id: str = Header(..., alias="X-Tenant-Id")) -> dict:
    tenant = _tenant(x_tenant_id)
    try:
        return _out(_run(lambda: service.publish_product(tenant, product_id)))
    except service.ProductNotPublishable as refused:
        raise HTTPException(status_code=409, detail={
            "valid": False, "problems": [p.model_dump(mode="json") for p in refused.problems]})
