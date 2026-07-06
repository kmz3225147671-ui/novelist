"""
本地工作区工具——主 Agent novel_manager 用来管理整个本地书房。

工具返回 markdown 友好的字符串(给 LLM 看),不直接抛数据对象。
元数据全部来自文件系统(storage/projects/<id>/.novel/),无数据库。
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from langchain_core.tools import tool

from novelist_core.exceptions import APIError
from novelist_core.schemas.project import ProjectCreate
from novelist_core.services import chapter_service, project_service


def _fmt_dt(dt: datetime | None) -> str:
    if dt is None:
        return "-"
    return dt.strftime("%Y-%m-%d %H:%M")


def build_workspace_tools(
    user_id: str,
) -> list[Callable[..., Any]]:
    """构造一组本地工作区工具。user_id 仅保留为内部 namespace 兼容参数。"""

    @tool
    async def list_projects() -> str:
        """列出本地所有"未归档"的小说项目。

        返回每个项目的 ID、名称、类型、目标字数、最近修改时间,以 markdown
        表格呈现。**调用此工具不需要任何参数**。
        """
        try:
            projects = await project_service.list_projects()
        except APIError as e:
            return f"❌ {e.message}"

        if not projects:
            return "📭 目前还没有任何项目。可以让我帮你新建一本——告诉我书名、类型(如悬疑/科幻/言情)和目标字数即可。"

        lines = [
            f"📚 当前本地工作区有 **{len(projects)}** 本书:",
            "",
            "| ID | 书名 | 类型 | 章节数 | 已写字数 | 目标字数 | 完成度 | 最近修改 |",
            "|---|---|---|---:|---:|---:|---:|---|",
        ]
        for p in projects:
            try:
                chapters = await chapter_service.list_chapters(p.id)
            except APIError:
                chapters = []
            ch_count = len(chapters)
            total_words = sum(c.word_count for c in chapters)
            pct = (total_words / p.target_words * 100) if p.target_words else 0
            lines.append(
                f"| `{p.id[:8]}…` | {p.name} | {p.genre or '-'} | {ch_count} | "
                f"{total_words:,} | {p.target_words:,} | {pct:.1f}% | {_fmt_dt(p.updated_at)} |"
            )
        lines.append("")
        lines.append("💡 ID 已截短显示,工具调用时需要完整 project_id。")
        return "\n".join(lines)

    @tool
    async def get_workspace_dashboard() -> str:
        """获取本地写作总览:总项目数、总字数、本月新增字数、最近活跃项目。

        **不需要参数**。用户问"我最近写了多少"、"整体进度怎么样"、"今天写得怎么样"
        时调用。
        """
        try:
            all_projects = await project_service.list_all_projects()
        except APIError as e:
            return f"❌ {e.message}"

        active = [p for p in all_projects if p.status == "active"]
        archived_count = len(all_projects) - len(active)

        total_words = 0
        month_words = 0
        now = datetime.now(timezone.utc)
        month_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
        for p in active:
            try:
                chapters = await chapter_service.list_chapters(p.id)
            except APIError:
                chapters = []
            for c in chapters:
                total_words += c.word_count
                if c.updated_at >= month_start:
                    month_words += c.word_count

        lines = [
            "# 📊 本地写作总览",
            "",
            f"- **项目**: {len(active)} 本进行中 / {archived_count} 本已归档",
            f"- **总字数**: {total_words:,} 字",
            f"- **本月新增**: {month_words:,} 字",
            "",
        ]
        # all_projects 已按 updated_at 倒序，取前 3 本活跃
        recent = active[:3]
        if recent:
            lines.append("## 🔥 最近活跃")
            for p in recent:
                lines.append(f"- **{p.name}** ({p.genre or '未设类型'}) — 最后修改 {_fmt_dt(p.updated_at)}")
        return "\n".join(lines)

    @tool
    async def create_project(
        name: str,
        genre: str | None = None,
        target_words: int = 800_000,
        chapter_target_words: int = 4000,
    ) -> str:
        """新建一本小说项目。

        参数:
        - name: 书名(必填)
        - genre: 类型(可选,如"悬疑"、"科幻"、"言情"、"奇幻")
        - target_words: 目标总字数,默认 80 万
        - chapter_target_words: 单章目标字数,默认 4000
        """
        try:
            payload = ProjectCreate(
                name=name,
                genre=genre,
                target_words=target_words,
                chapter_target_words=chapter_target_words,
            )
        except Exception as e:
            return f"❌ 参数不合法: {e}"

        try:
            project = await project_service.create_project(payload)
        except APIError as e:
            return f"❌ {e.message}"
        except Exception as e:
            return f"❌ 创建失败: {e}"

        return (
            f"✅ 已创建项目 **{project.name}**\n\n"
            f"- project_id: `{project.id}`\n"
            f"- 类型: {project.genre or '未设'}\n"
            f"- 目标: {project.target_words:,} 字 / 单章 {project.chapter_target_words:,} 字\n"
            f"- 存储路径: `{project.storage_path}`\n\n"
            "已初始化 `.novel/` 目录结构(人物卡、伏笔表、摘要、风格锁)。"
            "你可以接下来:\n"
            "1. 设定主角(我会帮你写人物卡)\n"
            "2. 锁定文风(人称、节奏、调性)\n"
            "3. 直接开始写第一章"
        )

    @tool
    async def archive_project(project_id: str) -> str:
        """**软归档**项目——状态改为 archived,文件保留,**可恢复**。

        - 不会永久删除,Agent 也无权永久删除
        - **执行前请向用户确认**——这是破坏性操作
        """
        try:
            project = await project_service.get_project(project_id)
        except APIError as e:
            return f"❌ {e.message}"

        if project.status == "archived":
            return f"ℹ️ 项目 **{project.name}** 已经处于归档状态。"

        try:
            await project_service.archive_project(project)
        except APIError as e:
            return f"❌ {e.message}"
        except Exception as e:
            return f"❌ 归档失败: {e}"

        return (
            f"📦 已归档项目 **{project.name}** (`{project.id[:8]}…`)\n\n"
            "文件已保留,可以之后把它的 status 改回 active 来恢复。"
        )

    @tool
    async def get_project_status(project_id: str) -> str:
        """查看某项目的进度详情:章节数、总字数、完成度、最新章节、最近修改。"""
        try:
            project = await project_service.get_project(project_id)
        except APIError as e:
            return f"❌ {e.message}"

        try:
            chapters = await chapter_service.list_chapters(project.id)
        except APIError:
            chapters = []
        ch_count = len(chapters)
        total_words = sum(c.word_count for c in chapters)
        latest = chapters[-1] if chapters else None

        pct = (total_words / project.target_words * 100) if project.target_words else 0
        lines = [
            f"# 📖 {project.name}",
            "",
            f"- **project_id**: `{project.id}`",
            f"- **类型**: {project.genre or '未设'}",
            f"- **状态**: {project.status}",
            f"- **章节数**: {ch_count}",
            f"- **已写字数**: {total_words:,} / {project.target_words:,}  ({pct:.1f}%)",
            f"- **单章目标**: {project.chapter_target_words:,} 字",
            f"- **创建于**: {_fmt_dt(project.created_at)}",
            f"- **最后修改**: {_fmt_dt(project.updated_at)}",
        ]
        if latest:
            lines.extend([
                "",
                "## 🪶 最新章节",
                f"- 第 {latest.chapter_num} 章 · {latest.title}",
                f"- 字数: {latest.word_count:,}",
                f"- 修改于: {_fmt_dt(latest.updated_at)}",
            ])
        if project.style_lock:
            lines.extend([
                "",
                "## 🎯 风格锁",
                f"```\n{project.style_lock}\n```",
            ])
        return "\n".join(lines)

    return [
        list_projects,
        get_workspace_dashboard,
        create_project,
        archive_project,
        get_project_status,
    ]
