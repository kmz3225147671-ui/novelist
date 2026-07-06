"""
Redis 异步连接工厂。

用途：
- 健康检查 / LangGraph checkpointer 的连接探活
- Agent thread 列举与删除（SCAN checkpoint key）

使用 redis.asyncio（aredis 已并入官方 redis 库）。
redis 是可选依赖（[redis] extras），顶层不 import，未装时 get_redis() 抛
RuntimeError 提示安装 extras，由上层（lifespan / doctor / agent.py）兜底降级。
"""

from __future__ import annotations

from typing import Any

from novelist_core.settings import get_settings

_settings = get_settings()

_redis: Any = None


async def get_redis() -> Any:
    """获取 Redis 单例。FastAPI 依赖注入友好。

    socket_keepalive + health_check_interval 防 Docker 网络层回收闲置连接。

    redis 包未安装（[redis] extras）时抛 RuntimeError，调用方负责 try/except 降级。
    """
    global _redis
    if _redis is None:
        try:
            from redis.asyncio import Redis
        except ImportError as e:
            raise RuntimeError(
                "未安装 redis（[redis] extras），跨会话记忆持久化不可用。"
                "安装: pip install novelist-core[redis]"
            ) from e
        _redis = Redis.from_url(
            _settings.REDIS_URL,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
            socket_keepalive=True,
            health_check_interval=30,
            retry_on_timeout=True,
        )
    return _redis


async def close_redis() -> None:
    """应用关闭时调用。"""
    global _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None


async def ping_redis() -> str:
    """健康检查：返回 PONG 或抛异常。"""
    r = await get_redis()
    return await r.ping()
