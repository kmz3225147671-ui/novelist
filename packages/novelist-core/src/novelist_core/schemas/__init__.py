"""Pydantic 请求/响应 schemas。"""

from novelist_core.schemas.archive import ArchiveReadResponse, ArchiveWriteRequest
from novelist_core.schemas.chapter import (
    ChapterCreate,
    ChapterDetail,
    ChapterListItem,
    ChapterUpdate,
)
from novelist_core.schemas.project import (
    ProjectCreate,
    ProjectDetail,
    ProjectListItem,
    ProjectUpdate,
)

__all__ = [
    # project
    "ProjectCreate",
    "ProjectUpdate",
    "ProjectDetail",
    "ProjectListItem",
    # chapter
    "ChapterCreate",
    "ChapterUpdate",
    "ChapterDetail",
    "ChapterListItem",
    # archive
    "ArchiveReadResponse",
    "ArchiveWriteRequest",
]
