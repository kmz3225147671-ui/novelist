"""LangGraph Store 单例——跨 thread 的长期记忆后端。

阶段 A2 用 InMemoryStore(进程内,纯内存),后期想持久化时换 RedisStore
是兼容升级——namespace 协议保持不变,迁移只换实例。

namespace 约定:
    ("user", "<user_id>", "preferences", "<category>")
    ("user", "<user_id>", "facts")  — 预留:跨项目记住的事实

数据形态:
    key = 任意短串(如 "narrator_voice"、"forbidden_words")
    value = dict,包含至少 {"value": <真实数据>, "updated_at": "<iso>"}

之所以用 namespace 而不是单 key,是为了 Store.search() 能按 category
做 prefix 检索——deepagents 把 store 透传给 LangGraph,
工具内部可以 store.search(("user", uid, "preferences"), ...)。
"""

from __future__ import annotations

import logging

from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore


logger = logging.getLogger("novelist_core.agents.memory.store")


_store: BaseStore | None = None


def get_store() -> BaseStore:
    """返回 Store 单例。第一次调用时初始化。

    现在用 InMemoryStore——进程重启后内存清空。Agent 工厂把这个 store
    交给 deepagents,LangGraph 跨 thread 调用时会找到同一个实例。

    生产升级路径:
    - 短期:换 RedisStore(`langgraph.store.redis.RedisStore`),持久化到 Redis
    - 长期:换 PostgresStore,带向量检索能力(Postgres 17 + pgvector)
    """
    global _store
    if _store is None:
        _store = InMemoryStore()
        logger.info("LangGraph Store 已初始化: %s", type(_store).__name__)
    return _store


def reset_store() -> None:
    """测试用——清空全局单例,下次 get_store 重新建。"""
    global _store
    _store = None
