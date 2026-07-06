"""Direct non-HTTP operations shared by CLI and skills adapters.

纯文件系统实现：项目/章节元数据走 storage，无数据库会话。
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from novelist_core.schemas.archive import ArchiveWriteRequest
from novelist_core.schemas.project import ProjectCreate, ProjectUpdate
from novelist_core.services import chapter_service, project_service, storage
from novelist_core.services.project_service import ImportResult


async def list_projects():
    return await project_service.list_projects()


async def create_project(
    name: str,
    genre: str | None = None,
    target_words: int = 800_000,
    chapter_target_words: int = 4_000,
    style_lock: dict | None = None,
):
    payload = ProjectCreate(
        name=name,
        genre=genre,
        target_words=target_words,
        chapter_target_words=chapter_target_words,
        style_lock=style_lock,
    )
    return await project_service.create_project(payload)


async def get_project(project_id: str):
    return await project_service.get_project(project_id)


async def update_project(project_id: str, payload: ProjectUpdate):
    project = await project_service.get_project(project_id)
    return await project_service.update_project(project, payload)


async def archive_project(project_id: str) -> None:
    project = await project_service.get_project(project_id)
    await project_service.archive_project(project)


async def export_project(
    project_id: str,
    out: Path | None = None,
) -> Path:
    return await project_service.export_project(project_id, out_path=out)


async def import_project(zip_path: Path, new_id: bool = False) -> ImportResult:
    return await project_service.import_project(zip_path, new_id=new_id)


async def list_chapters(project_id: str):
    await project_service.get_project(project_id)  # 校验项目存在（不存在抛 NotFoundError）
    return await chapter_service.list_chapters(project_id)


async def read_chapter(project_id: str, chapter_num: int):
    """返回 (chapter, body)。"""
    project = await project_service.get_project(project_id)
    return await chapter_service.read_chapter_with_body(project, chapter_num)


async def read_archive(project_id: str, rel_path: str, max_chars: int = 200_000):
    return storage.read_archive(project_id, rel_path, max_chars=max_chars)


async def write_archive(
    project_id: str,
    rel_path: str,
    mode: Literal["append", "replace_section", "overwrite"],
    content: str,
    section_header: str | None = None,
) -> str:
    payload = ArchiveWriteRequest(mode=mode, content=content, section_header=section_header)
    return storage.update_archive(
        project_id=project_id,
        rel_path=rel_path,
        mode=payload.mode,
        content=payload.content,
        section_header=payload.section_header,
    )
