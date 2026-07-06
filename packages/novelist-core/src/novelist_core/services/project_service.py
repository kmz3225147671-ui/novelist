"""Project 服务——纯文件系统元数据 CRUD（开源本地模式，无数据库）。

项目元数据落 storage/projects/<id>/.novel/meta.yaml，章节元数据落章节
文件 frontmatter（见 chapter_service）。这里只做项目级 meta 的读写，
所有函数保持 async 签名（最小化调用方改动），但内部是纯文件 IO。
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from novelist_core.exceptions import ConflictError, NotFoundError, ValidationError
from novelist_core.models import Project
from novelist_core.schemas.project import ProjectCreate, ProjectUpdate
from novelist_core.services import storage


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_dt(value: Any) -> datetime:
    """把 meta 里的时间字段（ISO 字符串 / datetime）解析成 datetime，失败回退当前时间。"""
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            pass
    return _utcnow()


def _project_from_meta(meta: dict[str, Any]) -> Project:
    """从 meta.yaml 字典组装 Project dataclass。"""
    return Project(
        id=meta.get("project_id") or "",
        name=meta.get("name", ""),
        genre=meta.get("genre"),
        target_words=int(meta.get("target_words", 800_000) or 800_000),
        chapter_target_words=int(meta.get("chapter_target_words", 4000) or 4000),
        style_lock=meta.get("style_lock"),
        status=meta.get("status", "active"),
        storage_path=meta.get("storage_path", ""),
        created_at=_parse_dt(meta.get("created_at")),
        updated_at=_parse_dt(meta.get("updated_at")),
    )


def _project_to_meta(project: Project) -> dict[str, Any]:
    """Project dataclass → meta.yaml 字典。"""
    return {
        "project_id": project.id,
        "name": project.name,
        "genre": project.genre,
        "target_words": project.target_words,
        "chapter_target_words": project.chapter_target_words,
        "style_lock": project.style_lock,
        "status": project.status,
        "storage_path": project.storage_path,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
        # 兼容旧 meta 的计数字段；不再由服务维护（字数实时从章节 frontmatter 求和）
        "current_chapter": 0,
        "current_words": 0,
        "created": project.created_at.date().isoformat(),
    }


async def create_project(payload: ProjectCreate) -> Project:
    project = Project(
        name=payload.name,
        genre=payload.genre,
        target_words=payload.target_words,
        chapter_target_words=payload.chapter_target_words,
        style_lock=payload.style_lock,
        status="active",
    )
    root = storage.init_project_storage(project.id)
    now = _utcnow()
    project.storage_path = str(root)
    project.created_at = now
    project.updated_at = now
    storage.write_project_meta(project.id, _project_to_meta(project))
    return project


async def list_all_projects() -> list[Project]:
    """列出所有项目（含已归档），按 updated_at 倒序。"""
    projects: list[Project] = []
    for pid in storage.iter_project_ids():
        try:
            meta = storage.read_project_meta(pid)
        except (NotFoundError, ValidationError, OSError):
            continue
        projects.append(_project_from_meta(meta))
    projects.sort(key=lambda p: p.updated_at, reverse=True)
    return projects


async def list_projects() -> list[Project]:
    """列出所有"未归档"项目，按 updated_at 倒序。"""
    return [p for p in await list_all_projects() if p.status == "active"]


async def get_project(project_id: str) -> Project:
    meta = storage.read_project_meta(project_id)  # 不存在抛 NotFoundError
    return _project_from_meta(meta)


async def update_project(project: Project, payload: ProjectUpdate) -> Project:
    data = payload.model_dump(exclude_unset=True)
    for key, value in data.items():
        setattr(project, key, value)
    project.updated_at = _utcnow()
    storage.write_project_meta(project.id, _project_to_meta(project))
    return project


async def archive_project(project: Project) -> None:
    """软归档——status 改 archived，文件保留。"""
    project.status = "archived"
    project.updated_at = _utcnow()
    storage.write_project_meta(project.id, _project_to_meta(project))


# ---- 项目导入 / 导出 ----
#
# export：把项目 .novel/ 打包成 zip（含 manifest），供备份/交付/换机。
# import：从 zip 还原项目。冲突策略——默认拒绝（ConflictError），--new-id 生成新 UUID
#   导入为副本。**永不覆盖**已有项目。
#
# 检索索引（rag.sqlite3）是派生缓存, export 不打包、import 不还原, 导入完成后
# 异步触发 rebuild_index 从章节/档案文本重建——零额外配置, 不依赖 embedding 模型对齐。


@dataclass
class ImportResult:
    """导入结果，供 CLI/工具格式化展示。"""

    project: Project
    new_id_assigned: bool
    warnings: list[str] = field(default_factory=list)


def _default_export_filename(meta: dict[str, Any], project_id: str) -> Path:
    """默认导出文件名：<安全书名>-<id前8位>.zip，落在当前工作目录。"""
    name = meta.get("name", "") or project_id
    safe = re.sub(r'[\\/:*?"<>|]', "", str(name)).strip() or project_id
    short_id = project_id[:8]
    return Path.cwd() / f"{safe}-{short_id}.zip"


async def export_project(
    project_id: str,
    out_path: Path | None = None,
) -> Path:
    """导出项目为 zip。

    - 校验项目存在（不存在抛 NotFoundError）。
    - out_path 默认当前工作目录下 _default_export_filename。
    - 检索索引（rag.sqlite3）是派生缓存, 不打包——换机后 import 自动重建。
    - 返回 resolve 后的 zip 绝对路径。
    """
    project = await get_project(project_id)  # 不存在抛 NotFoundError
    meta = storage.read_project_meta(project_id)
    if out_path is None:
        out_path = _default_export_filename(meta, project_id)
    return storage.export_project_to_zip(project_id, Path(out_path))


async def import_project(zip_path: Path, new_id: bool = False) -> ImportResult:
    """从 zip 导入项目。

    - new_id=True：总是生成新 UUID（导入为副本，用于规避冲突或显式复制）。
    - new_id=False（默认）：保留源 project_id；若该 ID 已存在 → 抛 ConflictError（**绝不覆盖**）。
    - 导入后重写 meta 的 project_id / storage_path（新机绝对路径）/ updated_at，
      保留其余字段（含 current_chapter 等兼容字段，dict patch 不经 dataclass 往返）。
    - 检索索引不在 zip 内（派生缓存）, 导入完成后异步触发 rebuild_index 重建。
    """
    manifest = storage.read_zip_manifest(zip_path)
    source_id = manifest.get("project_id") or ""
    if not source_id:
        raise ValidationError("zip manifest 缺少 project_id")

    if new_id:
        target_id = uuid.uuid4().hex
    else:
        target_id = source_id
        # 冲突检测：目标 ID 已存在则拒绝（不覆盖）
        if (storage.project_root(target_id) / "meta.yaml").exists():
            raise ConflictError(
                f"项目 ID 已存在: {target_id}（导入会覆盖，已拒绝）。"
                "改用 new_id=True 导入为新副本，或先归档/删除现有项目。"
            )

    storage.import_project_from_zip(zip_path, target_id)
    # 幂等补齐空目录（zip 不保留空目录，characters/summaries/log 等可能缺失）
    storage.init_project_storage(target_id)

    # 重写 meta 的 project_id / storage_path / updated_at（dict patch，保留未知字段）
    meta = storage.read_project_meta(target_id)
    meta["project_id"] = target_id
    meta["storage_path"] = str(storage.project_root(target_id))
    meta["updated_at"] = _utcnow()
    storage.write_project_meta(target_id, meta)

    project = await get_project(target_id)

    # 异步重建检索索引——派生缓存不在 zip 内, 从已导入的章节/档案文本重建。
    # 失败只 warning（rebuild_index 内部已 catch, 这里再加一层保险）, 不影响导入成功。
    try:
        import asyncio

        from novelist_core.agents.rag import indexer as rag_indexer

        asyncio.create_task(rag_indexer.rebuild_index(target_id))
    except Exception:  # noqa: BLE001
        pass

    return ImportResult(
        project=project,
        new_id_assigned=(target_id != source_id),
        warnings=[],
    )
