"""档案文件读写 schemas。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ArchiveReadResponse(BaseModel):
    path: str
    content: str
    size_bytes: int
    truncated: bool = False


class ArchiveWriteRequest(BaseModel):
    """更新档案文件——复用 archive.py 的语义。"""

    mode: Literal["append", "replace_section", "overwrite"]
    content: str
    section_header: str | None = Field(
        default=None, description="mode=replace_section 时必传，如 '## F003'"
    )
