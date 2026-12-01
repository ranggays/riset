from fastapi import APIRouter, Query

from services.legacy_runtime import debug_chroma_metadata, submit_feedback, system_info

router = APIRouter(tags=["System"])


@router.post("/api/feedback")
async def record_feedback(interaction_id: str, feedback: str, rating: int):
    return await submit_feedback(interaction_id, feedback, rating)


@router.get("/api/system-info")
async def get_system_info():
    return await system_info()


@router.get("/api/debug/chroma-metadata")
async def get_debug_metadata(limit: int = Query(default=3, ge=-1, le=10)):
    return await debug_chroma_metadata(limit=limit)
