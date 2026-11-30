"""AI service operations shared by REST routes and MCP tools.

The existing AI runtime is kept in ``services.legacy_runtime`` for now; this module is the
transport-independent seam for moving its implementation incrementally.
"""

from api.schemas.ai import ChatRequest, FollowupRequest, GenerateEdgesRequest, ProcessPDFRequest


async def chat(request: ChatRequest):
    from main import handle_chat

    return await handle_chat(request)


async def process_pdf(request: ProcessPDFRequest):
    from main import process_pdf_from_url

    return await process_pdf_from_url(request)


async def generate_edges(request: GenerateEdgesRequest):
    from main import generate_edges_from_all_nodes

    return await generate_edges_from_all_nodes(request.all_nodes_data)


def delete_document_chunks(document_ids: list[str]) -> bool:
    from main import system

    if not document_ids:
        return True
    return bool(system["vector_db"].delete_documents(document_ids))


async def followup_suggestions(request: FollowupRequest):
    from main import get_followup_suggestions

    return await get_followup_suggestions(request)
