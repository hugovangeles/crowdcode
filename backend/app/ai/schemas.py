"""Pydantic schemas that every external LLM reply must satisfy before CrowdCode uses it."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.ai.constants import INTENT_CATEGORIES

Severity = Literal["Critical", "High", "Medium", "Low", "Informational"]


class IntentAnalysisOut(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    normalized_description: str
    intent_category: str
    business_goal: str = ""
    desired_behavior: str = ""
    affected_modules: list[str] = Field(default_factory=list)
    affected_entities: list[str] = Field(default_factory=list)
    affected_apis: list[str] = Field(default_factory=list)
    data_requirements: list[str] = Field(default_factory=list)
    performance_constraints: list[str] = Field(default_factory=list)
    security_constraints: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    potential_files: list[str] = Field(default_factory=list)
    database_impact: str = ""
    security_impact: str = ""
    performance_impact: str = ""
    risk_level: Literal["low", "medium", "high", "critical"] = "medium"
    complexity: Literal["low", "medium", "high"] = "medium"
    confidence_score: float = Field(ge=0.0, le=1.0)
    missing_information: list[str] = Field(default_factory=list)
    recommended_next_step: str = ""

    @field_validator("intent_category")
    @classmethod
    def _known_category(cls, v: str) -> str:
        if v not in INTENT_CATEGORIES:
            raise ValueError(f"intent_category must be one of {INTENT_CATEGORIES}")
        return v


class ConflictOptionOut(BaseModel):
    option_key: str = Field(min_length=1, max_length=4)
    title: str
    description: str
    architecture_impact: str = ""
    pros: list[str] = Field(default_factory=list)
    cons: list[str] = Field(default_factory=list)
    trade_offs: str = ""
    is_recommended: bool = False


class ConflictDetectionOut(BaseModel):
    relationship: Literal["conflict", "duplicate", "compatible", "unclear"]
    conflicting_intent_ids: list[str] = Field(default_factory=list)
    related_intent_ids: list[str] = Field(default_factory=list)
    duplicate_of_intent_ids: list[str] = Field(default_factory=list)
    topic: str = ""
    conflict_category: str = ""
    conflict_type: Literal[
        "direct_code_overlap",
        "api_contract",
        "data_model",
        "business_logic",
        "performance_tradeoff",
        "security",
        "workflow",
        "dependency",
        "duplicate",
        "compatible",
        "unclear",
    ] = "business_logic"
    severity: Severity = "Medium"
    confidence_score: float = Field(ge=0.0, le=1.0)
    summary: str = ""
    evidence: list[str] = Field(default_factory=list)
    actual_disagreement: str = ""
    factual_vs_preference: str = ""
    hidden_assumptions: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    potential_consequences: str = ""
    recommended_resolution: str = ""
    recommended_next_step: str = ""
    options: list[ConflictOptionOut] = Field(default_factory=list)

    @field_validator("options")
    @classmethod
    def _enough_options_for_conflict(cls, v: list[ConflictOptionOut], info) -> list[ConflictOptionOut]:
        if info.data.get("relationship") == "conflict" and len(v) < 2:
            raise ValueError("a conflict must come with at least two alternative options")
        return v


class FacilitatorReplyOut(BaseModel):
    reply_markdown: str = Field(min_length=1)
    summary: str = ""
    areas_of_agreement: list[str] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)
    consensus_ready: bool = False
    meeting_recommended: bool = False
    meeting_reason: str = ""
    meeting_attendees: list[str] = Field(default_factory=list)
    meeting_agenda: list[str] = Field(default_factory=list)
    meeting_duration_minutes: int = Field(default=30, ge=5, le=240)


class GeneratedFile(BaseModel):
    path: str = Field(min_length=1, max_length=400)
    content: str

    @field_validator("path")
    @classmethod
    def _relative_path(cls, v: str) -> str:
        if v.startswith(("/", "\\")) or ".." in v.replace("\\", "/").split("/") or v.startswith(".git"):
            raise ValueError("path must be relative to the repository and stay inside it")
        return v


class CodeGenerationOut(BaseModel):
    summary: str = ""
    files: list[GeneratedFile] = Field(min_length=1, max_length=40)


class ImplementationPlanOut(BaseModel):
    summary: str
    affected_files: list[str] = Field(min_length=1)
    steps: list[str] = Field(min_length=1)
    validation_plan: list[str] = Field(default_factory=list)


class ReviewCommentOut(BaseModel):
    category: Literal[
        "requirements_coverage",
        "incorrect_assumption",
        "regression_risk",
        "security",
        "performance",
        "maintainability",
        "scope_expansion",
        "missing_tests",
    ]
    severity: Literal["info", "warning", "error"] = "info"
    file_path: str = ""
    comment: str


class CodeReviewOut(BaseModel):
    summary: str
    comments: list[ReviewCommentOut] = Field(default_factory=list)
