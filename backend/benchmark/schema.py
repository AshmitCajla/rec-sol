"""Dataset format for the evaluation benchmark (one JSON object per line in benchmark/data/*.jsonl).

An item is one interview transcript, the approved blueprint it was run against, one or more independent human
reviews, and a reference judgement (consensus or adjudicated) with recorded disagreements.

Only items with source "real_interview" or "pilot" and at least one human review count towards accuracy
metrics. "synthetic" items may be used to smoke-test the pipeline and are always excluded from measured results.
"""
import re
from datetime import date
from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator

SCORED_SOURCES = {"real_interview", "pilot"}
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", re.I)


class Turn(BaseModel):
    role: Literal["interviewer", "candidate"]
    content: str = Field(min_length=1)
    competency: str | None = None
    kind: str | None = None  # question | follow_up | claim_probe | request | answer | ...


class Blueprint(BaseModel):
    version_label: str = Field(min_length=1)  # e.g. "interview-1234/v2"; ties the item to an approved version
    role: str = Field(min_length=1)
    competency_weights: dict[str, float] = Field(min_length=1)
    competency_descriptions: dict[str, str] = {}
    question_bank: list[dict] = []
    required_coverage: float = 0.6


class Judgement(BaseModel):
    status: Literal["assessed", "not_assessed"]
    score: int | None = Field(default=None, ge=1, le=5)
    evidence: list[str] = []  # exact candidate quotes the reviewer relied on
    confidence: Literal["high", "medium", "low"] | None = None
    notes: str = ""

    @model_validator(mode="after")
    def _score_matches_status(self):
        if self.status == "assessed" and self.score is None:
            raise ValueError("an assessed competency needs a score")
        if self.status == "not_assessed" and self.score is not None:
            raise ValueError("a not_assessed competency must have no score")
        return self


class Review(BaseModel):
    reviewer: str = Field(min_length=1, max_length=40)  # anonymised id, e.g. "R07"; never a name or email
    reviewed_at: date | None = None
    competencies: dict[str, Judgement]

    @field_validator("reviewer")
    @classmethod
    def _anonymised(cls, v):
        if _EMAIL.search(v) or " " in v.strip():
            raise ValueError("reviewer must be an anonymised id such as R07, not a name or email")
        return v


class Disagreement(BaseModel):
    competency: str
    reviewers: list[str]
    scores: list[int | None]
    resolution: str = ""


class Reference(BaseModel):
    method: Literal["consensus", "adjudicated", "single_reviewer"]
    competencies: dict[str, Judgement]  # confidence here is the reference confidence
    disagreements: list[Disagreement] = []


class Item(BaseModel):
    id: str = Field(min_length=1)
    source: Literal["real_interview", "pilot", "synthetic"]
    consent_basis: str | None = None  # required for real interviews: how use for benchmarking is permitted
    transcript: list[Turn] = Field(min_length=1)
    blueprint: Blueprint
    reviews: list[Review] = []
    reference: Reference | None = None
    # Attributes for bias analysis, recorded only with consent (e.g. input_mode: voice|text, english_variety: ...)
    slices: dict[str, str] = {}

    @model_validator(mode="after")
    def _consistent(self):
        comps = set(self.blueprint.competency_weights)
        if self.source == "real_interview" and not (self.consent_basis or "").strip():
            raise ValueError("real interviews need a consent_basis")
        for r in self.reviews:
            unknown = set(r.competencies) - comps
            if unknown:
                raise ValueError(f"review {r.reviewer} scores competencies not in the blueprint: {sorted(unknown)}")
        if self.reference:
            missing = comps - set(self.reference.competencies)
            if missing:
                raise ValueError(f"reference is missing competencies: {sorted(missing)}")
        return self

    @property
    def counts_for_accuracy(self) -> bool:
        return self.source in SCORED_SOURCES and bool(self.reviews) and self.reference is not None
