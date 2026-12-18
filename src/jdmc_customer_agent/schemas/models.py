from __future__ import annotations

import re
import unicodedata
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ToolName = Literal[
    "search_tenants",
    "get_tenant_contact",
    "search_events",
    "search_nearby_facilities",
    "get_store_info",
]
RouteCategory = Literal[
    "tenant_location",
    "tenant_contact",
    "event_info",
    "nearby_facility",
    "compound",
    "clarification",
    "unknown_or_unsupported",
    "small_talk",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Tenant(StrictModel):
    tenant_id: str
    name: str
    floor: str | None
    category: str
    description: str
    representative_phone: str | None
    inquiry_extension: str | None
    keywords: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)


class Event(StrictModel):
    event_id: str
    title: str
    start_date: date
    end_date: date | None
    venue: str
    description: str
    keywords: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    snapshot_date: date


class NearbyFacility(StrictModel):
    facility_id: str
    name: str
    category: Literal["station", "public_facility", "parking"]
    address: str | None
    phone: str | None
    access: str
    keywords: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)


class StoreInfo(StrictModel):
    store_id: str
    name: str
    address: str
    source_ids: list[str] = Field(default_factory=list)


DATA_ROUTES: tuple[RouteCategory, ...] = (
    "tenant_location",
    "tenant_contact",
    "event_info",
    "nearby_facility",
    "compound",
)
# OllamaのJSON schema→grammar変換は \d を解釈できないため [0-9] を使う
ISO_DATE = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"


class _SearchArguments(StrictModel):
    @model_validator(mode="after")
    def has_search_condition(self) -> _SearchArguments:
        if not any(value is not None for value in self.model_dump().values()):
            raise ValueError("検索条件を1つ以上指定してください")
        return self


class SearchTenantsArguments(_SearchArguments):
    query: str | None = Field(default=None, min_length=1)
    floor: str | None = Field(default=None, min_length=1)
    category: str | None = Field(default=None, min_length=1)


class GetTenantContactArguments(_SearchArguments):
    query: str | None = Field(default=None, min_length=1)
    tenant_id: str | None = Field(default=None, min_length=1)


class SearchEventsArguments(_SearchArguments):
    query: str | None = Field(default=None, min_length=1)
    start_date: str | None = Field(default=None, pattern=ISO_DATE)
    end_date: str | None = Field(default=None, pattern=ISO_DATE)
    month: int | None = Field(default=None, ge=1, le=12)
    year: int | None = Field(default=None, ge=2000, le=2100)
    venue: str | None = Field(default=None, min_length=1)


class SearchNearbyFacilitiesArguments(StrictModel):
    query: str = Field(min_length=1)
    category: Literal["station", "public_facility", "parking"] | None = None


class GetStoreInfoArguments(StrictModel):
    pass


TOOL_ARGUMENTS: dict[str, type[StrictModel]] = {
    "search_tenants": SearchTenantsArguments,
    "get_tenant_contact": GetTenantContactArguments,
    "search_events": SearchEventsArguments,
    "search_nearby_facilities": SearchNearbyFacilitiesArguments,
    "get_store_info": GetStoreInfoArguments,
}


class ToolCall(StrictModel):
    tool: ToolName
    arguments: dict[str, Any] = Field(default_factory=dict)


# 指示語や一般名詞だけでは検索対象を特定できない（「あのお店」「電話番号」など）
_VAGUE_QUERY = re.compile(
    r"(あの|その|この|例の|さっきの)?"
    r"(お店|店|売場|場所|ところ|イベント|催事|問い合わせ先|電話番号|内線|内線番号|連絡先|"
    r"そこ|ここ|あそこ)?(へ|に|の|まで)?"
)
# これらがあれば、検索語が一般名詞でも対象を絞り込める
_SPECIFIC_ARGUMENTS = ("floor", "start_date", "end_date", "month", "year", "venue", "tenant_id")


VAGUE_QUERY_ERROR = "対象を特定できません"


def _is_vague(query: str) -> bool:
    text = re.sub(r"[\s、。？?！!]", "", unicodedata.normalize("NFKC", query))
    return bool(text) and _VAGUE_QUERY.fullmatch(text) is not None


class PlannedToolCall(ToolCall):
    """Planner出力用。Toolごとの引数を検証し、未指定(null)の引数を除いて正規化する。"""

    @model_validator(mode="after")
    def arguments_match_tool(self) -> PlannedToolCall:
        model = TOOL_ARGUMENTS[self.tool]
        self.arguments = model.model_validate(self.arguments).model_dump(exclude_none=True)
        query = self.arguments.get("query")
        if (
            isinstance(query, str)
            and _is_vague(query)
            and not any(name in self.arguments for name in _SPECIFIC_ARGUMENTS)
        ):
            raise ValueError(
                f"検索語「{query}」では{VAGUE_QUERY_ERROR}。"
                "対象が分からない場合は route_category=clarification、tool_calls=[] にしてください"
            )
        return self


class AgentPlan(StrictModel):
    route_category: RouteCategory
    tool_calls: list[PlannedToolCall] = Field(default_factory=list)
    clarification_required: bool

    @model_validator(mode="after")
    def route_matches_tool_calls(self) -> AgentPlan:
        if self.clarification_required and self.tool_calls:
            raise ValueError("clarification plan must not call tools")
        if self.route_category == "clarification" and not self.clarification_required:
            raise ValueError("clarification route must set clarification_required")
        if self.route_category in DATA_ROUTES and not self.tool_calls:
            raise ValueError(f"{self.route_category} plan must call at least one tool")
        if self.route_category == "small_talk" and (self.tool_calls or self.clarification_required):
            raise ValueError("small_talk plan must not call tools or ask for clarification")
        return self


def planner_json_schema() -> dict[str, Any]:
    """Ollamaの構造化出力用schema。Routeごとの条件をanyOfで表す。"""
    call_variants = [
        {
            "type": "object",
            "properties": {
                "tool": {"enum": [tool]},
                "arguments": model.model_json_schema(),
            },
            "required": ["tool", "arguments"],
            "additionalProperties": False,
        }
        for tool, model in TOOL_ARGUMENTS.items()
    ]

    def plan(
        routes: list[str], clarification: bool | None, tool_calls: dict[str, Any]
    ) -> dict[str, Any]:
        flag = {"type": "boolean"} if clarification is None else {"enum": [clarification]}
        return {
            "type": "object",
            "properties": {
                "route_category": {"enum": routes},
                "clarification_required": flag,
                "tool_calls": {"type": "array", "items": {"anyOf": call_variants}, **tool_calls},
            },
            "required": ["route_category", "clarification_required", "tool_calls"],
            "additionalProperties": False,
        }

    return {
        "anyOf": [
            plan(list(DATA_ROUTES), False, {"minItems": 1}),
            plan(["clarification"], True, {"maxItems": 0}),
            plan(["unknown_or_unsupported"], False, {}),
            plan(["small_talk"], False, {"maxItems": 0}),
        ]
    }


class AgentTrace(StrictModel):
    run_id: str
    user_query: str
    route_category: RouteCategory
    planner_plan: AgentPlan | None = None
    tool_calls: list[ToolCall]
    tool_results: list[dict[str, Any]]
    final_answer: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0
    invalid_tool_call_count: int = 0
    # 曖昧な検索語で差し戻され、Plannerが直したPlanの数（無効なTool呼び出しには数えない）
    vague_query_repair_count: int = 0
    # 検索せずに断るPlanを、Plannerに1回見直させた回数（0か1）
    refusal_review_count: int = 0
    duplicate_tool_call_count: int = 0
    retrieval_fallback_used: bool = False


class ProcessExpectation(StrictModel):
    preferred_tools: list[ToolName]
    preferred_tool_calls: int
    max_tool_calls: int
    max_duplicate_tool_calls: int
    allowed_tools: list[ToolName]


class GoldenCase(StrictModel):
    case_id: str
    dataset_version: str
    snapshot_date: date
    category: RouteCategory
    difficulty: Literal["easy", "medium", "hard"]
    user_query: str
    expected_answer_facts: list[str]
    expected_tools: list[ToolName]
    forbidden_facts: list[str]
    reference_sources: list[str]
    process_expectation: ProcessExpectation
    evaluation_focus: list[str]
    tags: list[str]


class JudgeResult(StrictModel):
    case_id: str
    correctness: float = Field(ge=0, le=1)
    completeness: float = Field(ge=0, le=1)
    groundedness: float = Field(ge=0, le=1)
    hallucination: bool
    forbidden_fact_violation: bool
    passed: bool = Field(alias="pass")
    reason: str

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ProcessEvaluation(StrictModel):
    case_id: str
    outcome_gate_passed: bool
    efficient: bool
    tool_call_count: int
    retrieval_count: int
    duplicate_tool_call_count: int
    invalid_tool_call_count: int
    input_tokens: int
    output_tokens: int
    latency_ms: float
    violations: list[str] = Field(default_factory=list)
    tool_grounded: bool = True
