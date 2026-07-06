"""Agent 相关 schemas。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class AgentChatRequest(BaseModel):
    """对话请求体。"""

    thread_id: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9_\-]+$",
        description=(
            "会话 ID。客户端生成(UUID 或项目 ID 都行)。同 thread 续聊"
            "会自动从 Redis 恢复历史。服务端会拼成 'u:<user_id>:t:<thread_id>',"
            "用户间彻底隔离。只允许字母、数字、下划线、短横线。"
        ),
    )
    message: str = Field(
        min_length=1,
        max_length=5000,
        description="发给 Agent 的当前消息(只传这一条,历史自动恢复)。",
    )


class ThreadInfo(BaseModel):
    """单个会话信息。"""

    thread_id: str = Field(description="客户端短 ID(已去 u:<uid>:t: 前缀)。")


class ThreadListResponse(BaseModel):
    """会话列表响应。"""

    threads: list[ThreadInfo]
    total: int


class ThreadDeleteResponse(BaseModel):
    """删除会话响应。"""

    thread_id: str
    deleted_keys: int = Field(description="实际从 Redis 删除的 key 数(0 表示不存在,幂等)。")
