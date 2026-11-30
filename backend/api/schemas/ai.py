from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    mode: Literal["general", "single_node", "multi_nodes"] = "general"
    node_id: str | None = None
    node_ids: list[str] | None = None
    force_web: bool = False
    context_node_ids: list[str] | None = None
    context_edge_ids: list[str] | None = None
    context_article_ids: list[str] | None = None
    context_data: dict[str, Any] | None = None


class ProcessPDFRequest(BaseModel):
    pdf_url: str
    session_id: str
    node_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class GenerateEdgesRequest(BaseModel):
    all_nodes_data: list[dict[str, Any]]


class FollowupRequest(BaseModel):
    lastMessage: str = Field(min_length=1)
    conversationHistory: list[dict[str, Any]] = Field(default_factory=list)
    context: dict[str, Any] | None = None
    suggestion_type: str = "followup"


class SuggestionRequest(BaseModel):
    query: str
    context: dict[str, Any] | None = None
    suggestion_type: Literal["input", "followup"] = "input"
    chat_history: list[dict[str, str]] | None = None
