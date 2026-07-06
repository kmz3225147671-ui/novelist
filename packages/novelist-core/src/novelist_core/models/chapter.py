"""Chapter 模型——章节元数据来自文件 frontmatter（文件系统，无 ORM）。

章节正文落在 .novel/chapters/NNN-title.md，元数据全部在该文件的 YAML
frontmatter 中（chapter/title/words/pov/story_day/location/characters/
foreshadowing_set/recalled/hinted）。本 dataclass 是内存中的载体，
由 chapter_service 从 frontmatter + 文件 mtime 组装。

字段名与历史 ORM 完全一致，属性访问方式（chapter.word_count /
chapter.foreshadowing_set …）保持不变；列表字段现在是普通 dataclass
字段，读写都是直接赋值，不再走 JSON setter。id 合成为
f"{project_id}#{chapter_num}"，created_at/updated_at 由文件 mtime 派生。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Chapter:
    """章节元数据载体。"""

    id: str = ""
    project_id: str = ""
    chapter_num: int = 0
    title: str = ""
    word_count: int = 0
    pov: str | None = None
    story_day: str | None = None
    location: str | None = None
    characters: list[str] = field(default_factory=list)
    foreshadowing_set: list[str] = field(default_factory=list)
    foreshadowing_recalled: list[str] = field(default_factory=list)
    foreshadowing_hinted: list[str] = field(default_factory=list)
    file_path: str = ""
    created_at: datetime = field(default_factory=_utcnow)
    updated_at: datetime = field(default_factory=_utcnow)
