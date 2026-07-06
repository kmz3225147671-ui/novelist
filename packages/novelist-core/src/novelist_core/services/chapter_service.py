"""Chapter 服务——纯文件系统元数据 + 正文（开源本地模式，无数据库）。

章节元数据全部在 .novel/chapters/NNN-title.md 的 YAML frontmatter 中
（chapter/title/words/pov/story_day/location/characters/foreshadowing_*），
正文在同文件 frontmatter 之后。本服务只做文件 IO：查重（扫 frontmatter
chapter 字段）、写文件、列文件解析 frontmatter、读正文。所有函数保持
async 签名（最小化调用方改动）。Chapter.id 合成为 f"{project_id}#{chapter_num}"，
created_at/updated_at 由文件 mtime 派生。
"""

from __future__ import annotations

from pathlib import Path

from novelist_core.exceptions import ConflictError, NotFoundError
from novelist_core.models import Chapter, Project
from novelist_core.schemas.chapter import ChapterCreate, ChapterUpdate
from novelist_core.services import storage


def _chapter_from_frontmatter(project_id: str, file_path: Path) -> Chapter:
    """从章节文件 frontmatter + mtime 组装 Chapter dataclass。"""
    fm = storage.parse_chapter_frontmatter(file_path)
    chapter_num = int(fm.get("chapter", 0) or 0)
    mtime = storage.file_mtime_dt(file_path)
    return Chapter(
        id=f"{project_id}#{chapter_num}",
        project_id=project_id,
        chapter_num=chapter_num,
        title=fm.get("title", ""),
        word_count=int(fm.get("words", 0) or 0),
        pov=fm.get("pov"),
        story_day=fm.get("story_day"),
        location=fm.get("location"),
        characters=list(fm.get("characters") or []),
        foreshadowing_set=list(fm.get("foreshadowing_set") or []),
        foreshadowing_recalled=list(fm.get("foreshadowing_recalled") or []),
        foreshadowing_hinted=list(fm.get("foreshadowing_hinted") or []),
        file_path=f"chapters/{file_path.name}",
        created_at=mtime,
        updated_at=mtime,
    )


def _find_chapter_file(project_id: str, chapter_num: int) -> Path | None:
    """按章号定位章节文件，找不到返回 None。先按文件名前缀快路径，再扫全部兜底。"""
    chapters_dir = storage.project_root(project_id) / "chapters"
    if chapters_dir.exists():
        for p in chapters_dir.glob(f"{chapter_num:03d}-*.md"):
            fm = storage.parse_chapter_frontmatter(p)
            if int(fm.get("chapter", -1) or -1) == chapter_num:
                return p
    for p in storage.list_chapter_files(project_id):
        fm = storage.parse_chapter_frontmatter(p)
        if int(fm.get("chapter", -1) or -1) == chapter_num:
            return p
    return None


async def create_chapter(project: Project, payload: ChapterCreate) -> Chapter:
    if _find_chapter_file(project.id, payload.chapter_num) is not None:
        raise ConflictError(f"章节 {payload.chapter_num} 已存在")

    full, _word_count = storage.write_chapter_file(
        project_id=project.id,
        chapter_num=payload.chapter_num,
        title=payload.title,
        body=payload.body,
        pov=payload.pov,
        story_day=payload.story_day,
        location=payload.location,
        characters=payload.characters,
        foreshadowing_set=payload.foreshadowing_set,
        foreshadowing_recalled=payload.foreshadowing_recalled,
        foreshadowing_hinted=payload.foreshadowing_hinted,
        overwrite=False,
    )
    return _chapter_from_frontmatter(project.id, full)


async def list_chapters(project_id: str) -> list[Chapter]:
    # list_chapter_files 已按章号升序
    return [_chapter_from_frontmatter(project_id, p) for p in storage.list_chapter_files(project_id)]


async def get_chapter(project_id: str, chapter_num: int) -> Chapter:
    p = _find_chapter_file(project_id, chapter_num)
    if p is None:
        raise NotFoundError(f"章节 {chapter_num} 不存在")
    return _chapter_from_frontmatter(project_id, p)


async def read_chapter_with_body(
    project: Project, chapter_num: int
) -> tuple[Chapter, str]:
    chapter = await get_chapter(project.id, chapter_num)
    full_path = storage.safe_resolve(project.id, chapter.file_path)
    body = storage.read_chapter_body(full_path)
    return chapter, body


async def update_chapter(
    project: Project, chapter: Chapter, payload: ChapterUpdate
) -> Chapter:
    data = payload.model_dump(exclude_unset=True)

    # 章节元数据全部在 frontmatter 里，任何元数据/正文变更都要重写文件。
    file_affecting = {
        "title", "body", "pov", "story_day", "location",
        "characters", "foreshadowing_set", "foreshadowing_recalled", "foreshadowing_hinted",
    }
    if not (file_affecting & data.keys()):
        # 没有可应用的字段——直接返回当前章节（无操作）。
        return chapter

    old_full = storage.safe_resolve(project.id, chapter.file_path)
    new_body = data.get("body") or storage.read_chapter_body(old_full)
    new_title = data.get("title", chapter.title)

    storage.delete_chapter_file(old_full)
    new_full, _new_words = storage.write_chapter_file(
        project_id=project.id,
        chapter_num=chapter.chapter_num,
        title=new_title,
        body=new_body,
        pov=data.get("pov", chapter.pov),
        story_day=data.get("story_day", chapter.story_day),
        location=data.get("location", chapter.location),
        characters=data.get("characters", chapter.characters),
        foreshadowing_set=data.get("foreshadowing_set", chapter.foreshadowing_set),
        foreshadowing_recalled=data.get("foreshadowing_recalled", chapter.foreshadowing_recalled),
        foreshadowing_hinted=data.get("foreshadowing_hinted", chapter.foreshadowing_hinted),
        overwrite=True,
    )
    return _chapter_from_frontmatter(project.id, new_full)


async def delete_chapter(project: Project, chapter: Chapter) -> None:
    full = storage.safe_resolve(project.id, chapter.file_path)
    storage.delete_chapter_file(full)
