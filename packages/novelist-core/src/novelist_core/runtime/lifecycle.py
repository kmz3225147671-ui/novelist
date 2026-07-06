"""Core lifecycle and environment diagnostics for CLI/skills adapters."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from novelist_core.agents.checkpointer import close_checkpointer, is_persistent, setup_checkpointer
from novelist_core.redis import close_redis, ping_redis
from novelist_core.settings import get_settings


@dataclass(slots=True)
class DoctorCheck:
    """One environment diagnostic result."""

    name: str
    ok: bool
    message: str
    detail: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "message": self.message,
            "detail": self.detail,
        }


async def initialize_core() -> None:
    """Initialize storage root, Redis probing, and LangGraph checkpointer."""
    settings = get_settings()
    settings.storage_root_path.mkdir(parents=True, exist_ok=True)
    try:
        await ping_redis()
    except Exception:
        # setup_checkpointer() will do the authoritative fallback handling.
        pass
    await setup_checkpointer()


async def shutdown_core() -> None:
    """Close shared Redis/checkpointer resources."""
    await close_checkpointer()
    await close_redis()


async def doctor() -> list[DoctorCheck]:
    """Run local dependency checks without mutating application data."""
    settings = get_settings()
    checks: list[DoctorCheck] = []

    checks.append(DoctorCheck(
        name="storage",
        ok=True,
        message=f"STORAGE_ROOT={settings.storage_root_path}",
    ))

    parsed = urlparse(settings.REDIS_URL)
    redis_db = (parsed.path or "/0").lstrip("/") or "0"
    if redis_db != "0":
        checks.append(DoctorCheck(
            "redis-db",
            False,
            "Redis checkpointer requires DB 0 for RediSearch indexes",
            f"REDIS_URL={settings.REDIS_URL}",
        ))
    else:
        checks.append(DoctorCheck("redis-db", True, "Redis URL uses DB 0"))

    try:
        from redis.asyncio import Redis  # 惰性 import：redis 属 [redis] extras
        redis = Redis.from_url(settings.REDIS_URL, decode_responses=True, socket_connect_timeout=3)
        pong = await redis.ping()
        modules = await redis.execute_command("MODULE", "LIST")
        modules_text = str(modules).lower()
        await redis.execute_command("FT._LIST")
        await redis.aclose()
        ok_search = "search" in modules_text or "redisearch" in modules_text
        checks.append(DoctorCheck(
            "redis",
            bool(pong and ok_search),
            "Redis + RediSearch OK" if ok_search else "Redis reachable but RediSearch module not detected",
            None if ok_search else modules_text[:500],
        ))
    except ImportError:
        checks.append(DoctorCheck(
            "redis",
            False,
            "未安装 [redis] extras，跨会话记忆降级为内存模式",
            "安装: pip install novelist-core[redis]",
        ))
    except Exception as e:  # noqa: BLE001
        checks.append(DoctorCheck("redis", False, "Redis/RediSearch check failed", str(e)))

    try:
        await setup_checkpointer()
        checks.append(DoctorCheck(
            "checkpointer",
            is_persistent(),
            "Redis checkpointer persistent" if is_persistent() else "Checkpointer fell back to memory",
        ))
    except Exception as e:  # noqa: BLE001
        checks.append(DoctorCheck("checkpointer", False, "Checkpointer initialization failed", str(e)))

    # RAG 检索(sqlite FTS5 + jieba, 已随默认 deps 安装, 零服务)。检查 FTS5
    # 编译可用 + jieba 可导入——个别自定义 sqlite 构建未启用 FTS5 时报 FAIL。
    try:
        import sqlite3

        probe = sqlite3.connect(":memory:")
        probe.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        probe.close()
        import jieba  # noqa: F401

        checks.append(DoctorCheck(
            "rag-store",
            True,
            "FTS5 + jieba 可用（BM25 关键词检索, 零服务）",
        ))
    except ImportError as e:
        checks.append(DoctorCheck(
            "rag-store",
            False,
            "jieba 未安装, 关键词检索不可用",
            f"安装: pip install jieba; err={e}",
        ))
    except Exception as e:  # noqa: BLE001
        checks.append(DoctorCheck("rag-store", False, "FTS5 不可用", str(e)))

    llm_ok = bool(settings.OPENAI_API_KEY and settings.OPENAI_BASE_URL and settings.AGENT_MODEL_NAME)
    checks.append(DoctorCheck(
        "llm-config",
        llm_ok,
        f"LLM config {'present' if llm_ok else 'incomplete'}; model={settings.AGENT_MODEL_NAME}",
        None if llm_ok else "OPENAI_API_KEY/OPENAI_BASE_URL/AGENT_MODEL_NAME required; 运行 `novel config init` 进行引导配置。",
    ))

    await close_checkpointer()
    return checks


def run(coro):
    """Run an async core operation from synchronous adapters."""
    return asyncio.run(coro)
