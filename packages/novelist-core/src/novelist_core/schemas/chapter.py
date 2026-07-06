"""章节相关 schemas（文件系统元数据版）。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ChapterCreate(BaseModel):
    chapter_num: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1)
    pov: str | None = Field(default=None, max_length=50)
    story_day: str | None = Field(default=None, max_length=50)
    location: str | None = Field(default=None, max_length=200)
    characters: list[str] = Field(default_factory=list)
    foreshadowing_set: list[str] = Field(default_factory=list)
    foreshadowing_recalled: list[str] = Field(default_factory=list)
    foreshadowing_hinted: list[str] = Field(default_factory=list)


class ChapterUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, min_length=1)
    pov: str | None = Field(default=None, max_length=50)
    story_day: str | None = Field(default=None, max_length=50)
    location: str | None = Field(default=None, max_length=200)
    characters: list[str] | None = None
    foreshadowing_set: list[str] | None = None
    foreshadowing_recalled: list[str] | None = None
    foreshadowing_hinted: list[str] | None = None


class ChapterListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    chapter_num: int
    title: str
    word_count: int
    pov: str | None
    story_day: str | None
    location: str | None
    updated_at: datetime


class ChapterDetail(ChapterListItem):
    id: str
    project_id: str
    characters: list[str]
    foreshadowing_set: list[str]
    foreshadowing_recalled: list[str]
    foreshadowing_hinted: list[str]
    body: str = ""                     # 正文，从文件系统现读出来塞进来；默认空，由路由层填充
    created_at: datetime
