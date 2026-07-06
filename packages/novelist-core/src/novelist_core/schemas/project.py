"""项目相关 schemas（文件系统元数据版）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    genre: str | None = Field(default=None, max_length=50)
    target_words: int = Field(default=800_000, ge=1000)
    chapter_target_words: int = Field(default=4000, ge=100)
    style_lock: dict[str, Any] | None = None


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    genre: str | None = Field(default=None, max_length=50)
    target_words: int | None = Field(default=None, ge=1000)
    chapter_target_words: int | None = Field(default=None, ge=100)
    style_lock: dict[str, Any] | None = None
    status: str | None = Field(default=None, pattern=r"^(active|archived)$")


class ProjectListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    genre: str | None
    status: str
    target_words: int
    created_at: datetime
    updated_at: datetime


class ProjectDetail(ProjectListItem):
    chapter_target_words: int
    style_lock: dict[str, Any] | None
    storage_path: str
