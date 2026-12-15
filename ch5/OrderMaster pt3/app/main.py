import os

from fastapi import FastAPI

from app.order_router import router
from app.bulk_cancel import router as bulk_router
from app.refund_router import router as refund_router
from app.review_router import router as review_router
from app.ladder_router import router as ladder_router
from app.catalog.router import router as catalog_router
from app.imports.router import router as import_runs_router
from app.imports.settings_router import router as import_settings_router
from app.import_agent.gateway import AnthropicGateway, ScriptedGateway, ToolCall, turn
from app.import_agent.import_agent import ImportAgent
from app.imports import seed

app = FastAPI(title="OrderMaster", version="0.1.0")

app.include_router(router)
app.include_router(bulk_router)
app.include_router(refund_router)
app.include_router(review_router)
app.include_router(ladder_router)
app.include_router(catalog_router)
app.include_router(import_runs_router)
app.include_router(import_settings_router)


def build_import_agent(environ=os.environ) -> ImportAgent:
    """The composition root is the only place that knows both the host and the
    agent (spec 007 research R2). ORDERMASTER_IMPORT_AGENT=scripted-finish
    swaps in an agent that only calls finish, for live contract fuzzing (R14)."""
    if environ.get("ORDERMASTER_IMPORT_AGENT") == "scripted-finish":
        return ImportAgent(ScriptedGateway([turn(ToolCall("finish-1", "finish", {}))], repeat_last=True), turn_budget=2)
    return ImportAgent(AnthropicGateway())


def seed_if_asked(environ=os.environ) -> None:
    if environ.get("ORDERMASTER_SEED_DEMO") == "1":
        seed.seed_demo()
        seed.seed_fuzz_runs()


app.state.import_agent = build_import_agent()
seed_if_asked()


@app.get("/health", tags=["meta"])
def health() -> dict:
    """Liveness check — returns 200 {"status": "ok"} when the service is up."""
    return {"status": "ok"}
