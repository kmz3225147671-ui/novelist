"""
LangGraph Checkpointer（短期记忆，按 thread_id 存对话历史）。

复用项目已有的 Redis(127.0.0.1:6379/5)。AsyncRedisSaver 来自
langgraph-checkpoint-redis 0.4.x。

设计：
- 单例,由 stream_agent_events / initialize_core 首次调用时惰性初始化(__aenter__),
  close_checkpointer / shutdown_core 时 __aexit__
- 失败降级:Redis 不可用时退回到 InMemorySaver(无持久化但能跑)
- TTL:checkpoint 默认 7 天滑窗,防 Redis OOM
- thread_id:由 runtime/agent.full_thread_id 拼成 "local:t:<client_thread_id>"
"""

from __future__ import annotations

import logging

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from novelist_core.settings import get_settings


logger = logging.getLogger("novelist_core.agents.checkpointer")

_CHECKPOINT_TTL_DAYS = 7

# 模块级单例,由 setup_checkpointer() 惰性初始化,close_checkpointer() 关闭
_checkpointer: BaseCheckpointSaver | None = None
_redis_saver = None       # 仅当用 Redis 时持有,关闭时 __aexit__；类型为 AsyncRedisSaver
_using_fallback: bool = False


async def setup_checkpointer() -> BaseCheckpointSaver:
    """启动时调用——建好 Redis 索引并返回 saver。

    Redis 不可用或 langgraph-checkpoint-redis 未安装（[redis] extras）时,
    降级到 InMemorySaver,日志告警但不抛异常,保证 API 能起来。
    """
    global _checkpointer, _redis_saver, _using_fallback

    if _checkpointer is not None:
        return _checkpointer

    settings = get_settings()

    try:
        # 惰性 import：AsyncRedisSaver 来自 langgraph-checkpoint-redis（[redis] extras），
        # 顶层不 import 以免强制拉起 redis。未装包时此行 ImportError，被下面 except 兜住降级。
        from langgraph.checkpoint.redis.aio import AsyncRedisSaver

        # AsyncRedisSaver(...) 是异步上下文管理器,这里手动驱动 __aenter__
        # __aexit__ 在 close_checkpointer() 中调用
        saver_cm = AsyncRedisSaver(
            redis_url=settings.REDIS_URL,
            ttl={
                "default_ttl": _CHECKPOINT_TTL_DAYS * 24 * 60,  # minutes
                "refresh_on_read": True,
            },
        )
        saver = await saver_cm.__aenter__()
        await saver.asetup()  # 创建 Redis 索引(幂等)
        _redis_saver = saver
        _checkpointer = saver
        logger.info(
            "Agent checkpointer 已就绪(Redis,TTL=%d 天)",
            _CHECKPOINT_TTL_DAYS,
        )
    except Exception as e:
        logger.warning(
            "Redis checkpointer 初始化失败,降级到 InMemorySaver(对话历史不会持久化): %s",
            e,
        )
        _checkpointer = InMemorySaver()
        _using_fallback = True

    return _checkpointer


async def close_checkpointer() -> None:
    """关闭时调用——退出 Redis 上下文管理器。"""
    global _checkpointer, _redis_saver, _using_fallback

    if _redis_saver is not None:
        try:
            await _redis_saver.__aexit__(None, None, None)
        except Exception as e:
            logger.warning("关闭 Redis checkpointer 时出错: %s", e)
        _redis_saver = None

    _checkpointer = None
    _using_fallback = False


def get_checkpointer() -> BaseCheckpointSaver:
    """运行时同步获取——必须在 setup_checkpointer() 之后调用。"""
    if _checkpointer is None:
        raise RuntimeError(
            "checkpointer 尚未初始化——请确保已调用 setup_checkpointer()"
        )
    return _checkpointer


def is_persistent() -> bool:
    """当前是否在持久化模式（False = 降级用了 InMemorySaver）。"""
    return not _using_fallback and _checkpointer is not None
