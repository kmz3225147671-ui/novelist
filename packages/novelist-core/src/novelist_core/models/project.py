"""Project 模型——开源本地模式下的一本小说项目（文件系统元数据，无 ORM）。

元数据持久化在 storage/projects/<id>/.novel/meta.yaml，由 project_service
负责读写。本 dataclass 只是内存中的载体，字段名与历史 ORM 完全一致，
属性访问方式（project.name / project.updated_at …）保持不变。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _uuid_str() -> str:
    return str(uuid4())


@dataclass
class Project:
    """项目元数据。"""

    id: str = field(default_factory=_uuid_str)
    name: str = ""
    genre: str | None = None
    target_words: int = 800_000
    chapter_target_words: int = 4000
    style_lock: dict[str, Any] | None = None
    status: str = "active"
    storage_path: str = ""
    created_at: datetime = field(default_factory=_utcnow)
    updated_at: datetime = field(default_factory=_utcnow)
