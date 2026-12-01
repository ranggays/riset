"""FastAPI application entry point.

Run from the backend directory with ``uvicorn main:app`` or ``python main.py``.
Business logic is exposed to the HTTP and MCP transports through services.
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.routers.ai import router as ai_router
from api.routers.system import router as system_router
from api.schemas.ai import FollowupRequest, SuggestionRequest
from services.legacy_runtime import (
    ChatRequest,
    GenerateEdgesRequest,
    ProcessPDFRequest,
    debug_chroma_metadata,
    generate_edges_from_all_nodes,
    get_followup_suggestions,
    get_suggestions,
    handle_chat,
    init_system,
    process_pdf_from_url,
    system,
    system_info,
    submit_feedback,
)

app = FastAPI(title="PRAL AI API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(ai_router)
app.include_router(system_router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
