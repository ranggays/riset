from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from api.schemas.ai import ChatRequest, FollowupRequest, GenerateEdgesRequest, ProcessPDFRequest
from services.ai import chat, delete_document_chunks, followup_suggestions, generate_edges, process_pdf

router = APIRouter(prefix="/api/v1", tags=["AI"])


class DeleteDocumentChunksRequest(BaseModel):
    document_ids: list[str] = Field(default_factory=list)


@router.post("/chat")
async def create_chat_response(request: ChatRequest):
    return await chat(request)


@router.post("/documents/process")
async def process_document(request: ProcessPDFRequest):
    return await process_pdf(request)


@router.post("/graph/edges")
async def create_graph_edges(request: GenerateEdgesRequest):
    return await generate_edges(request)


@router.post("/documents/chunks/delete")
async def delete_chunks(request: DeleteDocumentChunksRequest):
    if not delete_document_chunks(request.document_ids):
        raise HTTPException(status_code=500, detail="Unable to remove processed document chunks")
    return {"success": True}


@router.post("/suggestions/followup")
async def create_followup_suggestions(request: FollowupRequest):
    return await followup_suggestions(request)
