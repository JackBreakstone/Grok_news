from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

MaterialType = Literal["A", "B", "C"]
Reliability = Literal["ПОДТВЕРЖДЕНО", "ВЕРОЯТНО", "ТРЕБУЕТ ПРОВЕРКИ", "ОПРОВЕРГНУТО"]
Bucket = Literal["main", "context", "drop"]


class SourceRecord(BaseModel):
    id: int | None = None
    ext_number: int | None = None
    country: str = ""
    name: str
    url: str = ""
    source_type: str = ""
    language: str = ""
    priority: int = 3
    rss_url: str = ""
    enabled: bool = True
    is_candidate: bool = False


class PersonRecord(BaseModel):
    id: int | None = None
    ext_number: int | None = None
    country_org: str = ""
    position: str = ""
    military_rank: str = ""
    full_name: str
    gender: str = ""
    rank: int = 3
    data_status: str = ""
    special_rank: int | None = None
    from_directory: bool = True


class TypicalPosition(BaseModel):
    ext_number: int | None = None
    title: str
    rank: int = 3
    notes: str = ""


class SpecialCase(BaseModel):
    ext_number: str = ""
    case: str
    decision: str = ""


class SourceRef(BaseModel):
    source_name: str
    url: str
    published_at: datetime | None = None
    note: str = ""
    hierarchy: int = 6
    priority: int = 3
    is_official_site: bool = False
    is_social: bool = False
    is_media: bool = False
    is_primary: bool = False
    is_base: bool = False
    outlet_key: str = ""
    quote: str | None = None
    paraphrase: str | None = None


class Draft(BaseModel):
    item_id: str
    source_name: str
    source_url: str = ""
    url: str
    title: str = ""
    text: str = ""
    published_at: datetime | None = None
    statement_at: datetime | None = None
    language: str = ""
    quote: str | None = None
    quote_valid: bool = False
    quote_rejected_reason: str | None = None
    translation: str | None = None
    paraphrase: str | None = None
    paraphrase_translation: str | None = None
    paraphrase_valid: bool = False
    person_name: str | None = None
    position_at_time: str | None = None
    speaker_from_text: bool = False
    country: str | None = None
    organ_name: str | None = None
    material_hint: str | None = None
    anonymous: bool = False
    hierarchy_hint: str | None = None
    event_key: str = ""
    event_title: str = ""
    event_type: str = ""
    event_place: str = ""
    event_occasion: str = ""
    event_description: str = ""
    event_trigger: str | None = None
    topics: list[str] = Field(default_factory=list)
    outside_topic: bool = False
    outside_reason: str = ""
    significant: bool = False
    headline: str = ""
    description: str = ""
    thread_index: int | None = None
    thread_total: int | None = None
    deleted: bool = False
    edited: bool = False
    archive_url: str = ""
    status_noted_at: datetime | None = None
    full_text_unavailable: bool = False
    refuted: bool = False
    refutation_note: str = ""
    literal: bool = False
    official_translation: bool = False
    transcript_mark: bool = False
    ref_note: str = ""
    stitched: bool = False
    stitch_parts: list[str] = Field(default_factory=list)
    sibling_refs: list[dict] = Field(default_factory=list)
    source_map: list[dict] = Field(default_factory=list)
    acting: bool = False
    forbidden: bool = False
    original_url: str = ""
    original_source_name: str = ""
    original_missing: bool = False
    priority_override: int | None = None


class Statement(BaseModel):
    statement_key: str
    event_key: str
    bucket: Bucket = "main"
    person_id: int | None = None
    author_label: str
    person_name: str = ""
    position: str = ""
    organ_name: str = ""
    country: str = ""
    material_type: MaterialType
    reliability: Reliability
    quote_original: str | None = None
    quote_translation: str | None = None
    paraphrase_original: str | None = None
    paraphrase_translation: str | None = None
    quote_valid: bool = False
    language: str = ""
    statement_time: datetime | None = None
    published_at: datetime | None = None
    original_tz_label: str | None = None
    date_unknown: bool = False
    main_topic: str = ""
    main_topic_title: str = ""
    tags: list[str] = Field(default_factory=list)
    description: str = ""
    headline: str = ""
    event_type: str = ""
    event_place: str = ""
    event_occasion: str = ""
    event_title: str = ""
    event_description: str = ""
    event_trigger: str | None = None
    service_notes: list[str] = Field(default_factory=list)
    person_rank: int = 3
    resonance: int = 1
    is_archive: bool = False
    outside_topic: bool = False
    translation_official: bool = False
    translation_literal: bool = False
    translation_missing: bool = False
    media_name: str = ""
    context_reason: str = ""
    context_quote: str | None = None
    context_required: bool = False
    refs: list[SourceRef] = Field(default_factory=list)
    full_text_unavailable: bool = False
    not_in_directory: bool = False
    refuted: bool = False
    stitched: bool = False


class Catalog(BaseModel):
    sources: list[SourceRecord]
    persons: list[PersonRecord]
    typical: list[TypicalPosition]
    specials: list[SpecialCase]
    activate_candidates: bool = False

    model_config = {"arbitrary_types_allowed": True}


class Highlight(BaseModel):
    time: str
    text: str


class ReviewDocument(BaseModel):
    title: str
    since: datetime
    until: datetime
    empty: bool
    empty_phrase: str = ""
    highlights: list[Highlight] = Field(default_factory=list)
    toc: list[dict[str, str]] = Field(default_factory=list)
    groups: list[dict] = Field(default_factory=list)
    additional: list[dict] = Field(default_factory=list)
    markdown: str = ""
    dropped: list[str] = Field(default_factory=list)
    withheld: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    truncated_context: int = 0
