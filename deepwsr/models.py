from enum import StrEnum

from pydantic import BaseModel, Field


class SearchResult(BaseModel):
    title: str
    url: str
    content: str = ""
    engine: str
    score: float | None = None


class Citation(BaseModel):
    url: str
    title: str = ""


class SearchMode(StrEnum):
    FAST = "fast"
    DEEP = "deep"


class SearchResponse(BaseModel):
    query: str
    mode: SearchMode
    answer: str = ""
    results: list[SearchResult] = Field(default_factory=list)
    search_queries: list[str] = Field(default_factory=list)
    usage: dict[str, object] = Field(default_factory=dict)
    citations: list[Citation] = Field(default_factory=list)


class ReadResponse(BaseModel):
    url: str
    title: str = ""
    markdown: str = ""
    status_code: int | None = None
    used_cdp: bool = False


class ComponentStatus(BaseModel):
    status: str
    details: dict[str, object] = Field(default_factory=dict)


class HealthResponse(BaseModel):
    status: str
    capabilities: dict[str, bool] = Field(default_factory=dict)
    components: dict[str, ComponentStatus] = Field(default_factory=dict)
