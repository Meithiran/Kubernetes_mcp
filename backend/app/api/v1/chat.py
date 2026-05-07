"""
Chat API Router
Endpoints for chat sessions, message sending, and history.
"""

import logging
from typing import List, Optional
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update
from pydantic import BaseModel

from app.db.session import get_db
from app.models.models import ChatSession, Message, MessageRole, ToolExecutionLog, ToolExecutionStatus
from app.llm.nova_client import nova_client
from app.api.v1.auth import get_current_user
from app.models.models import User

logger = logging.getLogger(__name__)
router = APIRouter()


# ─── Schemas ─────────────────────────────────

class SendMessageRequest(BaseModel):
    content: str
    session_id: Optional[str] = None  # None = create new session


class MessageResponse(BaseModel):
    id: str
    session_id: str
    role: str
    content: str
    created_at: datetime
    tools_used: List[str] = []


class SessionResponse(BaseModel):
    id: str
    title: Optional[str]
    message_count: int
    created_at: datetime
    updated_at: Optional[datetime]


class ChatHistoryResponse(BaseModel):
    session: SessionResponse
    messages: List[MessageResponse]


# ─── Endpoints ───────────────────────────────

@router.post("/send", response_model=MessageResponse)
async def send_message(
    request: SendMessageRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Send a message and get an AI response.
    The AI will automatically use MCP tools when needed.
    """
    # Get or create chat session
    session = await _get_or_create_session(
        db=db,
        session_id=request.session_id,
        user_id=current_user.id,
        first_message=request.content,
    )

    # Save user message
    user_message = Message(
        session_id=session.id,
        role=MessageRole.USER,
        content=request.content,
    )
    db.add(user_message)
    await db.flush()

    # Build conversation history for LLM
    conversation = await _build_conversation_history(db, session.id)

    # Call LLM (with tool-calling loop)
    start_time = datetime.utcnow()
    try:
        agent_response = await nova_client.chat(
            messages=conversation,
            session_id=session.id,
        )
    except Exception as e:
        logger.error(f"LLM error in session {session.id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI service temporarily unavailable. Please try again.",
        )

    latency_ms = int((datetime.utcnow() - start_time).total_seconds() * 1000)

    # Save assistant message
    assistant_message = Message(
        session_id=session.id,
        role=MessageRole.ASSISTANT,
        content=agent_response.content,
        raw_content={
            "tools_used": agent_response.tools_used,
            "iterations": agent_response.iterations,
            "usage": agent_response.usage,
        },
        token_count=agent_response.usage.get("total_tokens", 0),
        latency_ms=latency_ms,
    )
    db.add(assistant_message)
    await db.flush()

    # Save tool execution logs
    for tool_result in agent_response.tool_results:
        log = ToolExecutionLog(
            message_id=assistant_message.id,
            tool_name=tool_result.tool_name,
            input_params=None,  # Stored in raw_content
            output_result=tool_result.result if tool_result.success else None,
            error_message=tool_result.error,
            status=ToolExecutionStatus.SUCCESS if tool_result.success else ToolExecutionStatus.FAILED,
            execution_time_ms=tool_result.execution_time_ms,
            started_at=start_time,
            completed_at=datetime.utcnow(),
        )
        db.add(log)

    # Update session metadata
    await db.execute(
        update(ChatSession)
        .where(ChatSession.id == session.id)
        .values(
            message_count=ChatSession.message_count + 2,
            updated_at=datetime.utcnow(),
        )
    )

    await db.commit()

    return MessageResponse(
        id=assistant_message.id,
        session_id=session.id,
        role=MessageRole.ASSISTANT,
        content=agent_response.content,
        created_at=assistant_message.created_at,
        tools_used=agent_response.tools_used,
    )


@router.post("/stream")
async def stream_message(
    request: SendMessageRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stream AI response tokens in real-time (SSE)."""
    session = await _get_or_create_session(
        db=db,
        session_id=request.session_id,
        user_id=current_user.id,
        first_message=request.content,
    )

    conversation = await _build_conversation_history(db, session.id)
    conversation.append({"role": "user", "content": request.content})

    async def event_stream():
        async for token in nova_client.stream_chat(messages=conversation):
            yield f"data: {token}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/sessions", response_model=List[SessionResponse])
async def list_sessions(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    limit: int = 20,
    offset: int = 0,
):
    """List all chat sessions for the current user."""
    result = await db.execute(
        select(ChatSession)
        .where(ChatSession.user_id == current_user.id, ChatSession.is_active == True)
        .order_by(ChatSession.updated_at.desc())
        .limit(limit)
        .offset(offset)
    )
    sessions = result.scalars().all()
    return [
        SessionResponse(
            id=s.id,
            title=s.title,
            message_count=s.message_count,
            created_at=s.created_at,
            updated_at=s.updated_at,
        )
        for s in sessions
    ]


@router.get("/sessions/{session_id}", response_model=ChatHistoryResponse)
async def get_session_history(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get full chat history for a session."""
    result = await db.execute(
        select(ChatSession).where(
            ChatSession.id == session_id,
            ChatSession.user_id == current_user.id,
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    messages_result = await db.execute(
        select(Message)
        .where(Message.session_id == session_id)
        .order_by(Message.created_at.asc())
    )
    messages = messages_result.scalars().all()

    return ChatHistoryResponse(
        session=SessionResponse(
            id=session.id,
            title=session.title,
            message_count=session.message_count,
            created_at=session.created_at,
            updated_at=session.updated_at,
        ),
        messages=[
            MessageResponse(
                id=m.id,
                session_id=m.session_id,
                role=m.role,
                content=m.content,
                created_at=m.created_at,
                tools_used=(m.raw_content or {}).get("tools_used", []),
            )
            for m in messages
        ],
    )


@router.delete("/sessions/{session_id}", status_code=204)
async def delete_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Soft-delete a chat session."""
    await db.execute(
        update(ChatSession)
        .where(
            ChatSession.id == session_id,
            ChatSession.user_id == current_user.id,
        )
        .values(is_active=False)
    )
    await db.commit()


# ─── Helpers ─────────────────────────────────

async def _get_or_create_session(
    db: AsyncSession,
    session_id: Optional[str],
    user_id: str,
    first_message: str,
) -> ChatSession:
    if session_id:
        result = await db.execute(
            select(ChatSession).where(
                ChatSession.id == session_id,
                ChatSession.user_id == user_id,
            )
        )
        session = result.scalar_one_or_none()
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
        return session

    # Auto-generate title from first message
    title = first_message[:60] + ("..." if len(first_message) > 60 else "")
    session = ChatSession(user_id=user_id, title=title)
    db.add(session)
    await db.flush()
    return session


async def _build_conversation_history(
    db: AsyncSession,
    session_id: str,
    limit: int = 20,
) -> List[dict]:
    """Build conversation history in LLM message format."""
    result = await db.execute(
        select(Message)
        .where(Message.session_id == session_id)
        .order_by(Message.created_at.desc())
        .limit(limit)
    )
    messages = list(reversed(result.scalars().all()))

    return [
        {"role": m.role.value, "content": m.content}
        for m in messages
    ]