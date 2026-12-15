"""Import-run entities (spec 007 data-model.md, Import runs).

Models the agent fills in through tools (MappingIn, PricingIn, the tool
arguments) forbid unknown fields, so a call naming a tenant fails validation
(FR-011, research R4).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Annotated, Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, model_validator

Number = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunStatus(str, Enum):
    WORKING = "WORKING"
    AWAITING_ANSWER = "AWAITING_ANSWER"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"
    PUBLISHING = "PUBLISHING"
    PUBLISHED = "PUBLISHED"
    PARTIALLY_PUBLISHED = "PARTIALLY_PUBLISHED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    DISCARDED = "DISCARDED"


TERMINAL = {RunStatus.PUBLISHED, RunStatus.PARTIALLY_PUBLISHED, RunStatus.FAILED,
            RunStatus.CANCELLED, RunStatus.DISCARDED}


class Rung(str, Enum):
    OFF = "off"
    SAVED_MAPPING = "saved_mapping"
    RECOMMEND = "recommend"
    ACT_WITH_APPROVAL = "act_with_approval"
    ACT_AND_NOTIFY = "act_and_notify"


class SheetRow(BaseModel):
    row_id: str
    cells: dict[str, str]


class Sheet(BaseModel):
    headers: list[str]
    rows: list[SheetRow]
    byte_size: int


# --- The agent's two decisions -------------------------------------------

class TitlePattern(Strict):
    pattern: str = Field(min_length=1)
    type: str = Field(pattern=r"^[a-z0-9_]+$")


class ProductTypeSource(Strict):
    """Tried in this order: column, title patterns, default (FR-013a)."""

    column: Optional[str] = None
    title_patterns: list[TitlePattern] = Field(default_factory=list)
    default: Optional[str] = Field(default=None, pattern=r"^[a-z0-9_]+$")

    @model_validator(mode="after")
    def _at_least_one_source(self):
        if self.column is None and not self.title_patterns and self.default is None:
            raise ValueError("give a column, title patterns or a default")
        return self


class Discontinued(Strict):
    column: str
    markers: list[str] = Field(min_length=1)  # "*" matches any non-empty cell


class MappingIn(Strict):
    sku_column: Optional[str] = None
    sku_template: Optional[str] = None   # e.g. "{Style}-{colour}-{size}": headers and option names
    title_column: str
    variant_column: Optional[str] = None
    variant_pattern: Optional[str] = None
    option_columns: list[str] = Field(default_factory=list)  # cells written "name=value"
    cost_column: str
    cost_per: Literal["unit", "pack"] = "unit"
    pack_size_column: Optional[str] = None
    map_column: Optional[str] = None
    compare_at_column: Optional[str] = None
    supplier_sku_column: Optional[str] = None
    product_type: ProductTypeSource
    group_by: Optional[str] = None
    discontinued: Optional[Discontinued] = None
    assumptions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _one_sku_source(self):
        if (self.sku_column is None) == (self.sku_template is None):
            raise ValueError("give exactly one of sku_column and sku_template")
        return self


class ColumnMapping(MappingIn):
    version: int


Rounding = Literal["cents", "end_99", "end_95", "whole"]


class PriceEntry(Strict):
    markup: Annotated[Number, Field(gt=1, le=100)]
    rounding: Rounding


class PricingIn(Strict):
    by_type: dict[str, PriceEntry] = Field(default_factory=dict)
    fallback: Optional[PriceEntry] = None
    respect_map: bool = False
    assumptions: list[str] = Field(default_factory=list)


class PricingRule(PricingIn):
    version: int


# --- Per-row corrections ---------------------------------------------------

OverrideField = Literal["title", "sku", "supplier_sku", "cost", "pack_size", "options", "product_type", "compare_at"]
ReasonCode = Literal["discontinued", "unreadable", "duplicate_in_sheet", "out_of_scope", "merchant_excluded"]


class Override(Strict):
    row_id: str
    field: OverrideField  # never "price": prices come only from the rule (FR-013)
    value: Union[str, dict[str, str]]
    reason: str = Field(min_length=1)


class Merge(Strict):
    row_ids: list[str] = Field(min_length=1)
    product_id: str
    kind: Literal["new_variants", "cost_refresh"]


class RowException(Strict):
    row_id: str
    reason_code: ReasonCode
    note: Optional[str] = None


# --- Results ----------------------------------------------------------------

class Problem(BaseModel):
    code: str
    row_ids: list[str] = Field(default_factory=list)
    detail: str = ""


class ExitCheckResult(BaseModel):
    passed: bool
    problems: list[Problem] = Field(default_factory=list)


class Notification(BaseModel):
    at: datetime
    published_count: int


class PublishOutcome(BaseModel):
    went_live: list[dict] = Field(default_factory=list)       # {row_ids, product_id}
    not_published: list[dict] = Field(default_factory=list)   # {row_ids, reason}
    merges_applied: int = 0


class TranscriptEntry(BaseModel):
    role: Literal["user", "assistant", "tool_results"]
    content: Any
    provider_content: Any = None


class TrajectoryEntry(BaseModel):
    seq: int
    at: datetime
    kind: Literal["model_turn", "tool_call", "tool_result", "mapping_version", "rule_version",
                  "exit_check", "transition", "merchant_input"]
    data: dict


class AgentRelease(BaseModel):
    release_id: str
    model: str
    prompt_version: str
    tool_schema_sha256: str


# --- Tenant records -----------------------------------------------------------

class ImportSettings(BaseModel):
    tenant_id: str
    rung: Rung = Rung.ACT_WITH_APPROVAL


class MerchantPreferences(BaseModel):
    tenant_id: str
    markup_by_type: dict[str, Number]
    rounding_by_type: dict[str, Rounding]
    default_rule: PricingIn


class ApprovedMapping(BaseModel):
    tenant_id: str
    supplier_key: str
    mapping: ColumnMapping
    from_run_id: str
    approved_at: datetime


# --- The run ----------------------------------------------------------------

class ImportRun(BaseModel):
    id: str
    tenant_id: str
    supplier: str
    instruction: str
    sheet: Sheet
    rung: Rung
    status: RunStatus = RunStatus.WORKING
    failure_reason: Optional[str] = None
    mapping_versions: list[ColumnMapping] = Field(default_factory=list)
    rule_versions: list[PricingRule] = Field(default_factory=list)
    overrides: list[Override] = Field(default_factory=list)
    merges: list[Merge] = Field(default_factory=list)
    exceptions: list[RowException] = Field(default_factory=list)
    pending_question: Optional[str] = None
    comments: list[dict] = Field(default_factory=list)
    turns_used: int = 0
    transcript: list[TranscriptEntry] = Field(default_factory=list)
    trajectory: list[TrajectoryEntry] = Field(default_factory=list)
    agent_release: Optional[AgentRelease] = None
    last_exit_check: Optional[ExitCheckResult] = None
    approved_mapping_used: bool = False  # the run's mapping is the supplier's approved one, unchanged
    reviewed_hash: Optional[str] = None
    published_hash: Optional[str] = None
    publish_outcome: Optional[PublishOutcome] = None
    notification: Optional[Notification] = None
    created_at: datetime
    updated_at: datetime

    @property
    def mapping(self) -> Optional[ColumnMapping]:
        return self.mapping_versions[-1] if self.mapping_versions else None

    @property
    def rule(self) -> Optional[PricingRule]:
        return self.rule_versions[-1] if self.rule_versions else None
