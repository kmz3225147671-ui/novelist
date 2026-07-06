"""项目/章节数据模型（文件系统元数据载体，无 ORM）。"""

from novelist_core.models.chapter import Chapter
from novelist_core.models.project import Project

__all__ = [
    "Project",
    "Chapter",
]
