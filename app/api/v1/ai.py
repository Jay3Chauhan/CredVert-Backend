"""AI assistant endpoints. Guests may ask; signed-in users also get history and wallet answers."""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query, Request, Security
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, get_optional_user, security_scheme
from app.core.config import settings
from app.core.exceptions import AuthenticationError
from app.models.user import User
from app.models.user_card import UserCard
from app.schemas.ai import (
    AssistantStatus,
    CardFactsResponse,
    ChatAnswer,
    ChatRequest,
    ConversationDetail,
    ConversationSummary,
    FeedbackRequest,
)
from app.schemas.ai_actions import ActionDecision, ActionResult, WalletCardView
from app.schemas.common import ApiResponse
from app.services.ai.chat_service import DISCLAIMER, Prepared, chat_service, starters
from app.services.ai.llm import llm_router

router = APIRouter(prefix="/ai", tags=["AI Assistant"])

_HEARTBEAT_SECONDS = 8


async def get_guest_or_user(
    header: Optional[HTTPAuthorizationCredentials] = Security(security_scheme),
    user: Optional[User] = Depends(get_optional_user),
) -> Optional[User]:
    """
    Guests send no token. An expired token gets a 401, so the app refreshes it. Treating that
    person as a guest would tell someone who is signed in to sign in.
    """
    if header and user is None:
        raise AuthenticationError("Your session has expired. Please sign in again.")
    return user


async def _prepare(
    req: ChatRequest,
    request: Request,
    user: Optional[User] = Depends(get_guest_or_user),
    db: AsyncSession = Depends(get_db),
) -> Prepared:
    user_id = user.id if user else None
    # An answer can take 20 seconds. Give the connection back before it starts.
    await db.close()
    client_ip = request.client.host if request.client else "unknown"
    return await chat_service.prepare(req, user_id, client_ip)


@router.get("/status", response_model=ApiResponse[AssistantStatus])
async def get_status(
    user: Optional[User] = Depends(get_guest_or_user), db: AsyncSession = Depends(get_db)
):
    """Whether to show the assistant, starter questions for this person, and the disclaimer."""
    has_cards = bool(
        user
        and await db.scalar(
            select(UserCard.id).where(UserCard.user_id == user.id, UserCard.is_active).limit(1)
        )
    )
    return ApiResponse(
        data=AssistantStatus(
            enabled=settings.AI_ENABLED,
            mode="llm" if llm_router.configured() else "basic",
            suggestions=starters(user is not None, has_cards),
            disclaimer=DISCLAIMER,
        )
    )


@router.post("/chat", response_model=ApiResponse[ChatAnswer])
async def chat(prepared: Prepared = Depends(_prepare)):
    """The whole answer at once. Allow 40 seconds, or use /ai/chat/stream."""
    return ApiResponse(data=await chat_service.ask(prepared))


@router.post("/chat/stream", response_class=StreamingResponse)
async def chat_stream(prepared: Prepared = Depends(_prepare)):
    """
    Server-sent events: one `meta`, many `delta`, then `done`. `error` replaces `done` if the
    answer fails midway. Lines starting with ":" keep the connection open and can be ignored.
    """
    return StreamingResponse(
        _sse(prepared),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


async def _sse(prepared: Prepared) -> AsyncIterator[str]:
    def event(name: str, data: dict[str, Any]) -> str:
        return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    events = chat_service.stream(prepared)
    pending: Optional[asyncio.Task] = None
    try:
        while True:
            pending = asyncio.ensure_future(anext(events))
            while not (await asyncio.wait({pending}, timeout=_HEARTBEAT_SECONDS))[0]:
                yield ": keep-alive\n\n"
            try:
                name, data = pending.result()
            except StopAsyncIteration:
                return
            yield event(name, data)
    except Exception:
        logger.exception("AI stream failed.")
        yield event(
            "error", {"code": "AI_FAILED", "message": "Something went wrong. Please try again."}
        )
    finally:
        # On disconnect this stops the model call. The service then saves the partial answer.
        if pending and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        await events.aclose()


@router.get("/cards/{slug}", response_model=ApiResponse[CardFactsResponse])
async def get_card_facts(slug: str, db: AsyncSession = Depends(get_db)):
    """One card with the assistant's own numbers. Unknown values are null, never 0."""
    return ApiResponse(data=await chat_service.card_facts(db, slug))


@router.get("/wallet", response_model=ApiResponse[list[WalletCardView]])
async def get_wallet(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """The signed-in user's cards with days until each payment."""
    return ApiResponse(data=await chat_service.wallet(db, user.id))


@router.get("/conversations", response_model=ApiResponse[list[ConversationSummary]])
async def list_conversations(
    limit: int = Query(30, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The signed-in user's chats, newest first."""
    return ApiResponse(data=await chat_service.list_conversations(db, user.id, limit))


@router.get("/conversations/{conversation_id}", response_model=ApiResponse[ConversationDetail])
async def get_conversation(
    conversation_id: str,
    user: Optional[User] = Depends(get_guest_or_user),
    db: AsyncSession = Depends(get_db),
):
    """One chat with its messages. Guests can open a chat by its id."""
    return ApiResponse(
        data=await chat_service.get_conversation(db, conversation_id, user.id if user else None)
    )


@router.delete("/conversations/{conversation_id}", response_model=ApiResponse[None])
async def delete_conversation(
    conversation_id: str,
    user: Optional[User] = Depends(get_guest_or_user),
    db: AsyncSession = Depends(get_db),
):
    await chat_service.delete_conversation(db, conversation_id, user.id if user else None)
    return ApiResponse(message="Chat deleted.")


@router.post(
    "/conversations/{conversation_id}/messages/{message_id}/feedback",
    response_model=ApiResponse[None],
)
async def rate_message(
    conversation_id: str,
    message_id: int,
    req: FeedbackRequest,
    user: Optional[User] = Depends(get_guest_or_user),
    db: AsyncSession = Depends(get_db),
):
    """Thumbs up (1) or down (-1), with an optional comment."""
    await chat_service.rate(
        db, message_id, conversation_id, user.id if user else None, req.rating, req.comment
    )
    return ApiResponse(message="Thanks for the feedback.")


@router.post(
    "/conversations/{conversation_id}/messages/{message_id}/action",
    response_model=ApiResponse[ActionResult],
)
async def decide_action(
    conversation_id: str,
    message_id: int,
    req: ActionDecision,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Confirms or cancels a proposed wallet change. Confirming twice changes nothing more."""
    result = await chat_service.decide(db, conversation_id, message_id, user.id, req)
    return ApiResponse(message=result.message, data=result)
