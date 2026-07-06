"""
按项目隔离的本地文件存储（开源本地模式）。
"""

from __future__ import annotations

import importlib.util
import json
import re
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Literal

import yaml

from novelist_core.exceptions import NotFoundError, ValidationError
from novelist_core.settings import get_settings


_settings = get_settings()


def project_root(project_id: str) -> Path:
    """返回某项目的 .novel/ 根目录绝对路径。不保证存在。"""
    return _settings.storage_root_path / "projects" / project_id / ".novel"


def init_project_storage(project_id: str) -> Path:
    """创建项目存储目录骨架，返回根路径。"""
    root = project_root(project_id)
    root.mkdir(parents=True, exist_ok=True)
    (root / "chapters").mkdir(exist_ok=True)
    (root / "characters").mkdir(exist_ok=True)
    (root / "summaries").mkdir(exist_ok=True)
    (root / "log").mkdir(exist_ok=True)

    meta_path = root / "meta.yaml"
    if not meta_path.exists():
        meta = {
            "project_id": project_id,
            "current_chapter": 0,
            "current_words": 0,
            "created": date.today().isoformat(),
        }
        meta_path.write_text(
            yaml.safe_dump(meta, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    return root


# ---- 项目元数据 meta.yaml ----

def _yamlable(value: Any) -> Any:
    """递归把 datetime/date 转成 ISO 字符串，便于 yaml.safe_dump 稳定落盘。"""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):  # date 但不是 datetime
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _yamlable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_yamlable(v) for v in value]
    return value


def read_project_meta(project_id: str) -> dict[str, Any]:
    """读项目 meta.yaml，返回完整字段字典。不存在则 NotFoundError。"""
    meta_path = project_root(project_id) / "meta.yaml"
    if not meta_path.exists():
        raise NotFoundError(f"项目元数据不存在: {project_id}")
    data = yaml.safe_load(meta_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValidationError(f"meta.yaml 格式异常: {project_id}")
    return data


def write_project_meta(project_id: str, meta: dict[str, Any]) -> None:
    """全量覆盖写项目 meta.yaml。datetime 字段自动转 ISO 字符串。"""
    meta_path = project_root(project_id) / "meta.yaml"
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(
        yaml.safe_dump(_yamlable(meta), allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def iter_project_ids() -> list[str]:
    """枚举 storage_root/projects/ 下所有含 .novel/meta.yaml 的项目 id。"""
    projects_dir = _settings.storage_root_path / "projects"
    if not projects_dir.exists():
        return []
    ids: list[str] = []
    for entry in projects_dir.iterdir():
        if entry.is_dir() and (entry / ".novel" / "meta.yaml").exists():
            ids.append(entry.name)
    return ids


def safe_resolve(project_id: str, rel_path: str) -> Path:
    """
    把相对路径解析为绝对路径，强制限制在项目 .novel/ 目录内。

    不存在不会报错，只校验路径合法性——读写之前再判存在。
    """
    rel_path = rel_path.strip().lstrip("/").lstrip("\\")
    if not rel_path:
        raise ValidationError("路径不能为空")
    if ".." in Path(rel_path).parts:
        raise ValidationError(f"非法路径（含 ..）: {rel_path}")

    root = project_root(project_id).resolve()
    full = (root / rel_path).resolve()
    try:
        if not full.is_relative_to(root):
            raise ValidationError(f"路径越界: {rel_path}")
    except AttributeError:
        if not str(full).startswith(str(root)):
            raise ValidationError(f"路径越界: {rel_path}")
    return full


# ---- 章节文件 ----

def chapter_filename(chapter_num: int, title: str) -> str:
    safe_title = re.sub(r'[\\/:*?"<>|]', "", title).strip()
    return f"{chapter_num:03d}-{safe_title}.md"


def write_chapter_file(
    project_id: str,
    chapter_num: int,
    title: str,
    body: str,
    pov: str | None,
    story_day: str | None,
    location: str | None,
    characters: list[str],
    foreshadowing_set: list[str],
    foreshadowing_recalled: list[str],
    foreshadowing_hinted: list[str],
    overwrite: bool = False,
) -> tuple[Path, int]:
    """写章节正文到 .novel/chapters/<NNN>-<title>.md，返回 (路径, 字数)。"""
    rel = f"chapters/{chapter_filename(chapter_num, title)}"
    full = safe_resolve(project_id, rel)
    full.parent.mkdir(parents=True, exist_ok=True)

    if full.exists() and not overwrite:
        raise ValidationError(f"章节文件已存在: {rel}")

    word_count = len(re.findall(r"\S", body))
    frontmatter = {
        "chapter": chapter_num,
        "title": title,
        "words": word_count,
        "pov": pov,
        "story_day": story_day,
        "location": location,
        "characters": characters,
        "foreshadowing_set": foreshadowing_set,
        "foreshadowing_recalled": foreshadowing_recalled,
        "foreshadowing_hinted": foreshadowing_hinted,
    }
    fm_text = yaml.safe_dump(frontmatter, allow_unicode=True, sort_keys=False)
    content = f"---\n{fm_text}---\n\n{body.strip()}\n"
    full.write_text(content, encoding="utf-8")

    return full, word_count


def read_chapter_body(file_path: Path) -> str:
    """读章节文件，去掉 frontmatter，只返回正文。"""
    if not file_path.exists():
        raise NotFoundError(f"章节文件不存在: {file_path.name}")
    text = file_path.read_text(encoding="utf-8")
    m = re.match(r"---\n.*?\n---\n+", text, re.DOTALL)
    if m:
        return text[m.end():].strip()
    return text


# ---- 章节 frontmatter 解析 + 列举 ----

_FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n+", re.DOTALL)
_CHAPTER_NUM_RE = re.compile(r"^(\d+)")


def parse_chapter_frontmatter(file_path: Path) -> dict[str, Any]:
    """解析章节文件的 YAML frontmatter，返回字段字典。无 frontmatter 返回 {}。"""
    if not file_path.exists():
        return {}
    text = file_path.read_text(encoding="utf-8")
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}
    data = yaml.safe_load(m.group(1))
    return data if isinstance(data, dict) else {}


def list_chapter_files(project_id: str) -> list[Path]:
    """列出项目 chapters/ 下所有 .md 文件，按章号升序。"""
    chapters_dir = project_root(project_id) / "chapters"
    if not chapters_dir.exists():
        return []
    files = [p for p in chapters_dir.iterdir() if p.is_file() and p.suffix == ".md"]

    def _num(p: Path) -> int:
        m = _CHAPTER_NUM_RE.match(p.name)
        return int(m.group(1)) if m else 0

    return sorted(files, key=_num)


def file_mtime_dt(path: Path) -> datetime:
    """返回文件 mtime（timezone-aware UTC datetime），用于章节 created_at/updated_at。"""
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)


def delete_chapter_file(file_path: Path) -> None:
    if file_path.exists():
        file_path.unlink()


# ---- 通用档案读写 ----

def read_archive(project_id: str, rel_path: str, max_chars: int = 200_000) -> tuple[str, int, bool]:
    """读档案文件，返回 (内容, 原始字节数, 是否截断)。"""
    full = safe_resolve(project_id, rel_path)
    if not full.exists():
        raise NotFoundError(f"档案不存在: {rel_path}")
    if not full.is_file():
        raise ValidationError(f"不是文件: {rel_path}")

    raw = full.read_bytes()
    text = raw.decode("utf-8", errors="replace")
    if len(text) > max_chars:
        return text[:max_chars], len(raw), True
    return text, len(raw), False


def update_archive(
    project_id: str,
    rel_path: str,
    mode: Literal["append", "replace_section", "overwrite"],
    content: str,
    section_header: str | None = None,
) -> str:
    """更新档案文件。返回操作摘要。"""
    if rel_path.startswith("chapters/") or rel_path.startswith("chapters\\"):
        raise ValidationError("章节正文请用 chapters API，不要走 archives")

    full = safe_resolve(project_id, rel_path)
    full.parent.mkdir(parents=True, exist_ok=True)

    if mode == "overwrite":
        full.write_text(
            content if content.endswith("\n") else content + "\n",
            encoding="utf-8",
        )
        return f"已覆盖 {rel_path}"

    if mode == "append":
        existing = full.read_text(encoding="utf-8") if full.exists() else ""
        sep = "" if existing.endswith("\n") or not existing else "\n"
        full.write_text(existing + sep + content + "\n", encoding="utf-8")
        return f"已追加到 {rel_path}"

    if mode == "replace_section":
        if not section_header:
            raise ValidationError("mode=replace_section 必须提供 section_header")
        if not full.exists():
            raise NotFoundError(f"档案不存在: {rel_path}")

        text = full.read_text(encoding="utf-8")
        header_level = len(section_header) - len(section_header.lstrip("#"))
        if header_level == 0:
            raise ValidationError(f"section_header 必须以 # 开头: {section_header}")

        pattern = re.compile(
            rf"^{re.escape(section_header)}\s*$.*?(?=^#{{1,{header_level}}}\s|\Z)",
            re.MULTILINE | re.DOTALL,
        )
        if not pattern.search(text):
            raise NotFoundError(f"未在 {rel_path} 中找到段落 '{section_header}'")

        new_text = pattern.sub(content.rstrip() + "\n\n", text)
        full.write_text(new_text, encoding="utf-8")
        return f"已替换 {rel_path} 的段落 '{section_header}'"

    raise ValidationError(f"未知 mode: {mode}")


# ---- 伏笔台账(自动维护,派生自各章 frontmatter) ----
#
# 设计要点:
# - 扫描全部章节 frontmatter 的 foreshadowing_set/recalled/hinted,按"描述完全一致
#   (strip + 折叠空白)"做精确匹配,产出三段表格:待回收 / 已回收 / 凭空回收
# - 写到 archives/foreshadowing.md(overwrite)——每次写章 / 改元数据后由
#   chapter_tools 自动调用重建。是**派生视图**,禁止手动编辑(会被覆盖)
# - 纯本地文件聚合,无 LLM、无网络;失败由调用方 try/except 兜底

_FORESHADOWING_LEDGER_PATH = "archives/foreshadowing.md"


def _norm_foreshadow(text: str) -> str:
    """归一化伏笔描述:strip + 折叠内部空白,用于精确匹配。"""
    return re.sub(r"\s+", " ", (text or "").strip())


def rebuild_foreshadowing_ledger(project_id: str) -> str:
    """扫描全部章节 frontmatter,重建 archives/foreshadowing.md 伏笔台账。

    返回一行摘要(供调用方日志)。无章节时写"台账为空"占位文件。
    """
    files = list_chapter_files(project_id)

    set_items: list[tuple[str, int]] = []      # (描述, 埋设章)
    hinted_items: list[tuple[str, int]] = []   # (描述, 暗示章)
    recalled_items: list[tuple[str, int]] = [] # (描述, 回收章)
    chapter_nums: list[int] = []

    for fp in files:
        fm = parse_chapter_frontmatter(fp)
        try:
            num = int(fm.get("chapter", 0))
        except (TypeError, ValueError):
            num = 0
        if num:
            chapter_nums.append(num)
        for key, bucket in (
            ("foreshadowing_set", set_items),
            ("foreshadowing_hinted", hinted_items),
            ("foreshadowing_recalled", recalled_items),
        ):
            for raw in fm.get(key) or []:
                norm = _norm_foreshadow(raw if isinstance(raw, str) else str(raw))
                if norm:
                    bucket.append((norm, num))

    latest = max(chapter_nums) if chapter_nums else 0
    recalled_norms = {norm for norm, _ in recalled_items}

    # 已回收:set 中被任一 recalled 命中的;凭空回收:recalled 没命中的
    resolved: list[tuple[str, int, int]] = []   # (描述, 埋设章, 回收章)
    set_first_chapter: dict[str, int] = {}
    for norm, ch in set_items:
        if norm not in set_first_chapter:
            set_first_chapter[norm] = ch
    for norm, rec_ch in recalled_items:
        if norm in set_first_chapter:
            resolved.append((norm, set_first_chapter[norm], rec_ch))
    resolved_norms = {norm for norm, _, _ in resolved}
    orphan_recalled = [(norm, ch) for norm, ch in recalled_items if norm not in resolved_norms]

    # 待回收:set / hinted 未被回收的(去重,保留首次埋设章)
    pending: list[tuple[str, str, int]] = []  # (描述, 类型, 埋设章)
    seen_pending: set[str] = set()
    for norm, ch in set_items:
        if norm not in recalled_norms and norm not in seen_pending:
            seen_pending.add(norm)
            pending.append((norm, "set", ch))
    for norm, ch in hinted_items:
        if norm not in recalled_norms and norm not in seen_pending:
            seen_pending.add(norm)
            pending.append((norm, "hinted", ch))

    lines = [
        "# 伏笔台账",
        "",
        "> 自动维护——每次写章 / 改元数据后自动重建。**请勿手动编辑**(会被下次写章覆盖)。",
        f"> 最后更新: {date.today().isoformat()} · 基于 {len(files)} 章 frontmatter",
        "",
        "## 🔴 待回收(set / hinted 未被回收)",
        "",
    ]
    if pending:
        lines.append("| 伏笔 | 类型 | 埋设章 | 距今 |")
        lines.append("|---|---|---:|---:|")
        for norm, kind, ch in sorted(pending, key=lambda x: x[2]):
            dist = (latest - ch) if latest and ch else 0
            lines.append(f"| {norm} | {kind} | 第 {ch} 章 | {dist} 章 |")
    else:
        lines.append("_(无)_")
    lines.extend(["", "## 🟢 已回收", ""])
    if resolved:
        lines.append("| 伏笔 | 埋设章 | 回收章 |")
        lines.append("|---|---:|---:|")
        for norm, set_ch, rec_ch in sorted(resolved, key=lambda x: x[1]):
            lines.append(f"| {norm} | 第 {set_ch} 章 | 第 {rec_ch} 章 |")
    else:
        lines.append("_(无)_")
    lines.extend(["", "## ⚪ 凭空回收(无对应埋设)", ""])
    if orphan_recalled:
        lines.append("| 伏笔 | 回收章 |")
        lines.append("|---|---:|")
        for norm, ch in orphan_recalled:
            lines.append(f"| {norm} | 第 {ch} 章 |")
    else:
        lines.append("_(无)_")
    lines.extend([
        "",
        "## ℹ️ 说明",
        "- 匹配按「伏笔描述完全一致(strip+折叠空白)」精确比对;措辞不一可能漏配,",
        "  以一致性检查报告为准。",
        "- 要改伏笔标记请用 `update_chapter_metadata`,台账随后自动更新。",
        "",
    ])

    update_archive(
        project_id=project_id,
        rel_path=_FORESHADOWING_LEDGER_PATH,
        mode="overwrite",
        content="\n".join(lines),
    )
    return (
        f"伏笔台账已重建: 待回收 {len(pending)} / 已回收 {len(resolved)} / "
        f"凭空回收 {len(orphan_recalled)}(基于 {len(files)} 章)"
    )


# ---- 项目导入 / 导出（纯文件 zip，stdlib 实现，无新依赖） ----
#
# 设计要点：
# - export 把 .novel/ 整目录平铺打包进 zip（arcname = 相对 .novel/ 的路径），
#   外加一个导入专用 manifest.json（不入 .novel/，import 时跳过）。
# - import 把 zip 内容解到 project_root(target_id)/，每条目做 zip-slip 校验
#   （镜像 safe_resolve 的 .. 段检查 + is_relative_to 双重校验）。
# - 检索索引（rag.sqlite3 + WAL/shm）是派生缓存, 可从章节/档案文本完全重建,
#   export 永不打包, import 永不还原, import 后由 project_service 调 rebuild_index 重建。

_EXPORT_FORMAT_VERSION = 1
_EXPORT_FORMAT_NAME = "novelist-project"


def _build_export_manifest(
    project_id: str, meta: dict[str, Any]
) -> dict[str, Any]:
    """构造 zip 顶层 manifest.json 内容（导入专用，不写进 .novel/）。"""
    return {
        "format": _EXPORT_FORMAT_NAME,
        "version": _EXPORT_FORMAT_VERSION,
        "project_id": project_id,
        "name": meta.get("name", ""),
        "exported_at": _utcnow_iso(),
    }


def _utcnow_iso() -> str:
    """当前 UTC 时间的 ISO 字符串（带时区）。供 manifest 用。"""
    return datetime.now(timezone.utc).isoformat()


def _is_rag_index_entry(name: str) -> bool:
    """该 zip 条目是否为派生检索索引（rag.sqlite3 + WAL/shm），import/export 均跳过。"""
    return name == "rag.sqlite3" or name.startswith("rag.sqlite3-")


def export_project_to_zip(
    project_id: str,
    zip_path: Path,
) -> Path:
    """把项目 .novel/ 整目录打包进 zip_path。

    zip 内布局：manifest.json + .novel/ 下所有文件按相对路径平铺。
    检索索引（rag.sqlite3 等）是派生缓存, 不打包——换机后 import 自动重建。
    项目不存在（meta.yaml 缺）抛 NotFoundError。
    返回 resolve 后的 zip_path。
    """
    root = project_root(project_id)
    meta_path = root / "meta.yaml"
    if not meta_path.exists():
        raise NotFoundError(f"项目不存在或无元数据: {project_id}")

    meta = yaml.safe_load(meta_path.read_text(encoding="utf-8")) or {}
    manifest = _build_export_manifest(project_id, meta)

    zip_path = Path(zip_path).resolve()
    zip_path.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        # 先写 manifest.json（导入专用，不在 .novel/ 树内）
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            arc = path.relative_to(root)
            arc_str = str(arc).replace("\\", "/")
            # manifest.json 是导入专用元数据，绝不从 .novel/ 里打包（即使巧合存在同名文件）
            if arc_str == "manifest.json":
                continue
            # 检索索引是派生缓存, 不打包
            if _is_rag_index_entry(arc_str):
                continue
            zf.write(path, arcname=arc_str)

    return zip_path


def read_zip_manifest(zip_path: Path) -> dict[str, Any]:
    """只读 zip 内 manifest.json，不全解压。

    无 manifest / zip 损坏 / 格式异常 → ValidationError。
    """
    zip_path = Path(zip_path)
    if not zip_path.exists():
        raise NotFoundError(f"zip 文件不存在: {zip_path}")
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            try:
                raw = zf.read("manifest.json")
            except KeyError as e:
                raise ValidationError(f"zip 缺少 manifest.json，不是合法的项目导出包: {zip_path}") from e
            data = json.loads(raw)
    except zipfile.BadZipFile as e:
        raise ValidationError(f"zip 文件损坏: {zip_path}") from e
    if not isinstance(data, dict):
        raise ValidationError(f"manifest.json 格式异常: {zip_path}")
    return data


def zip_has_rag_index(zip_path: Path) -> bool:
    """zip 内是否存在派生检索索引条目（断言/测试用：正常导出应返回 False）。"""
    try:
        with zipfile.ZipFile(Path(zip_path), "r") as zf:
            return any(_is_rag_index_entry(n) for n in zf.namelist())
    except zipfile.BadZipFile:
        return False


def import_project_from_zip(
    zip_path: Path,
    target_project_id: str,
) -> Path:
    """把 zip 内容（manifest.json 除外）解到 project_root(target_project_id)/。

    派生检索索引（rag.sqlite3 等）即使出现在 zip 里也跳过——import 后由
    project_service 调 rebuild_index 重建, 避免维度/分词不一致。
    每条目做 zip-slip 校验：解析后必须落在 root.resolve() 内，
    含 .. 或绝对路径前缀即抛 ValidationError（镜像 safe_resolve 的双重校验）。
    返回已创建的 root。
    """
    zip_path = Path(zip_path)
    if not zip_path.exists():
        raise NotFoundError(f"zip 文件不存在: {zip_path}")

    root = project_root(target_project_id).resolve()
    root.mkdir(parents=True, exist_ok=True)

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                name = info.filename.replace("\\", "/")
                # manifest.json 是导入专用元数据，不解压进项目目录
                if name == "manifest.json":
                    continue
                # 跳过纯目录条目（空目录由 init_project_storage 补齐）
                if name.endswith("/"):
                    continue
                # 派生检索索引跳过——import 后由 rebuild_index 重建
                if _is_rag_index_entry(name):
                    continue

                target = (root / name).resolve()
                # zip-slip 双重校验（镜像 safe_resolve）
                if ".." in Path(name).parts:
                    raise ValidationError(f"zip 含越界路径（..）: {name}")
                try:
                    inside = target.is_relative_to(root)
                except AttributeError:  # Python < 3.9 的回退（本仓 3.11+ 一般不会走，保守保留）
                    inside = str(target).startswith(str(root))
                if not inside:
                    raise ValidationError(f"zip 条目解析越界: {name}")

                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(info))
    except zipfile.BadZipFile as e:
        raise ValidationError(f"zip 文件损坏: {zip_path}") from e

    return root
