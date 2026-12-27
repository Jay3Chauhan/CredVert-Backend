"""Admin controls for the AI search index."""

from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, verify_admin_key
from app.core.config import settings
from app.schemas.ai import IndexStats
from app.schemas.common import ApiResponse
from app.services.ai.chat_service import chat_service
from app.services.ai.embeddings import embeddings_enabled
from app.services.ai.indexer import index_stats, run_index
from app.services.ai.llm import llm_router

router = APIRouter(
    prefix="/admin/ai", tags=["Admin & AI"], dependencies=[Depends(verify_admin_key)]
)


@router.post("/reindex", response_model=ApiResponse[None])
async def reindex(background_tasks: BackgroundTasks):
    """Refreshes the index in the background. Only changed passages are written."""
    background_tasks.add_task(run_index)
    return ApiResponse(message="Index refresh started.")


@router.get("/stats", response_model=ApiResponse[IndexStats])
async def stats(db: AsyncSession = Depends(get_db)):
    up, down = await chat_service.rating_counts(db)
    return ApiResponse(
        data=IndexStats(
            **await index_stats(db),
            embeddings_configured=embeddings_enabled(),
            llm_configured=llm_router.configured(),
            llm_calls_today=await chat_service.llm_calls_today(),
            llm_daily_limit=settings.AI_GLOBAL_DAILY_LLM_LIMIT,
            ratings_up=up,
            ratings_down=down,
        )
    )
