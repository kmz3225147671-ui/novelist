"""Agent runtime helpers shared by CLI and skills adapters."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from novelist_core.agents.checkpointer import setup_checkpointer
from novelist_core.agents.factory import create_user_agent
from novelist_core.redis import get_redis
from novelist_core.schemas.agent import ThreadDeleteResponse, ThreadInfo, ThreadListResponse

# 本地单人工作区固定 namespace：用作 Agent memory / RAG / checkpointer 的 user_id。
# 不代表登录用户（开源本地模式无鉴权），仅为复用既有按 user 隔离的数据结构而保留。
LOCAL_USER_ID = "local"


def _is_redis_error(e: BaseException) -> bool:
    """判断是否为 redis 异常（惰性 import；redis 属 [redis] extras）。

    仅在 ping() 抛异常时才被调用，故 import redis 不影响模块加载惰性。
    redis 未装时返回 False（此时 get_redis 已先抛 RuntimeError，不会走到本函数）。
    """
    try:
        from redis.exceptions import RedisError
    except ImportError:  # pragma: no cover - redis 属 [redis] extras
        return False
    return isinstance(e, RedisError)


SUBAGENT_NAMES = {"chapter-writer", "consistency-checker"}


def full_thread_id(client_thread_id: str) -> str:
    """Return the actual LangGraph checkpoint thread id for a client-facing id."""
    return f"local:t:{client_thread_id}"


def thread_prefix() -> str:
    return "local:t:"


def preview(value: Any, limit: int = 800) -> str:
    """Shorten long tool outputs for streaming adapters."""
    s = value if isinstance(value, str) else str(value)
    if len(s) > limit:
        return s[:limit] + "...[truncated]"
    return s


async def stream_agent_events(
    message: str,
    thread_id: str = "main",
    user_id: str = LOCAL_USER_ID,
) -> AsyncIterator[dict[str, Any]]:
    """Yield normalized agent events independent of terminal rendering."""
    # 确保 checkpointer 已初始化：CLI/Skills 不经过 API lifespan，在此自给自足。
    # 幂等（已初始化则直接返回）；未装 [redis] 时内部降级 InMemorySaver。
    await setup_checkpointer()
    full_tid = full_thread_id(thread_id)
    agent = create_user_agent(user_id)
    config = {"configurable": {"thread_id": full_tid}}

    try:
        async for ev in agent.astream_events(
            {"messages": [{"role": "user", "content": message}]},
            config=config,
            version="v2",
        ):
            etype = ev.get("event")
            name = ev.get("name", "")
            data = ev.get("data", {})

            if etype == "on_chat_model_stream":
                chunk = data.get("chunk")
                content = getattr(chunk, "content", "") if chunk else ""
                if isinstance(content, list):
                    content = "".join(
                        seg.get("text", "")
                        for seg in content
                        if isinstance(seg, dict) and seg.get("type") == "text"
                    )
                if content:
                    yield {"type": "token", "content": content}

            elif etype == "on_tool_start":
                yield {
                    "type": "tool_call",
                    "tool": name,
                    "args": data.get("input", {}),
                    "id": ev.get("run_id", ""),
                }

            elif etype == "on_tool_end":
                output = data.get("output")
                output_text = output.content if hasattr(output, "content") else output
                yield {
                    "type": "tool_result",
                    "tool": name,
                    "id": ev.get("run_id", ""),
                    "output": preview(output_text),
                }

            elif etype == "on_chain_start" and name in SUBAGENT_NAMES:
                yield {"type": "agent_start", "name": name}

            elif etype == "on_chain_end" and name in SUBAGENT_NAMES:
                yield {"type": "agent_end", "name": name}

        yield {"type": "done"}

    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001
        yield {"type": "error", "message": str(e)[:500]}
        yield {"type": "done"}


async def ask_agent(message: str, thread_id: str = "main") -> str:
    """Run one agent turn and return concatenated final token text."""
    chunks: list[str] = []
    async for event in stream_agent_events(message, thread_id):
        if event.get("type") == "token":
            chunks.append(event.get("content", ""))
    return "".join(chunks)


async def list_threads() -> ThreadListResponse:
    """List local LangGraph checkpoint threads."""
    prefix = thread_prefix()
    try:
        redis = await get_redis()
        await redis.ping()  # 提前触发连接；不可达时连接异常在此抛出
    except (RuntimeError, OSError):
        # redis 未装（[redis] extras，RuntimeError）或底层 socket 故障（OSError）——
        # checkpointer 已降级 InMemorySaver，无持久化 thread 可列。
        return ThreadListResponse(threads=[], total=0)
    except Exception as e:
        # redis.exceptions.ConnectionError 等 RedisError 子类（非 OSError 子类，无法被上一分支捕获）。
        # 未装 redis 时不会走到此分支（get_redis 已先抛 RuntimeError）。
        if _is_redis_error(e):
            return ThreadListResponse(threads=[], total=0)
        raise

    found: set[str] = set()
    async for key in redis.scan_iter(match=f"*{prefix}*", count=200):
        idx = key.find(prefix)
        if idx < 0:
            continue
        rest = key[idx + len(prefix):]
        tid = rest.split(":", 1)[0]
        if tid:
            found.add(tid)

    threads = [ThreadInfo(thread_id=t) for t in sorted(found)]
    return ThreadListResponse(threads=threads, total=len(threads))


async def delete_thread(thread_id: str) -> ThreadDeleteResponse:
    """Delete all checkpoint keys for one local thread."""
    full_tid = full_thread_id(thread_id)
    try:
        redis = await get_redis()
        await redis.ping()  # 提前触发连接；不可达时连接异常在此抛出
    except (RuntimeError, OSError):
        # redis 未装（RuntimeError）或底层 socket 故障（OSError）——无可删的持久化 key。
        return ThreadDeleteResponse(thread_id=thread_id, deleted_keys=0)
    except Exception as e:
        # redis.exceptions.ConnectionError 等 RedisError 子类（非 OSError 子类）。
        if _is_redis_error(e):
            return ThreadDeleteResponse(thread_id=thread_id, deleted_keys=0)
        raise

    deleted = 0
    batch: list[str] = []
    async for key in redis.scan_iter(match=f"*{full_tid}*", count=200):
        batch.append(key)
        if len(batch) >= 100:
            deleted += await redis.delete(*batch)
            batch.clear()
    if batch:
        deleted += await redis.delete(*batch)

    return ThreadDeleteResponse(thread_id=thread_id, deleted_keys=deleted)
