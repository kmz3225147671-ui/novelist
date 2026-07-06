"""
项目级工具——project_id 入参,主 Agent novel_manager 用。

设计要点:
- 开源本地模式不暴露登录用户概念,只校验项目是否存在
- 工具不暴露章节正文写入(那是 chapter_writer 子 Agent 的活,见 chapter_tools.py)
- 此处只读章节、读元信息、改风格锁
- 元数据全部来自文件系统,无数据库
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import yaml
from langchain_core.tools import tool

from novelist_core.exceptions import APIError
from novelist_core.schemas.project import ProjectUpdate
from novelist_core.services import chapter_service, project_service


def _yaml_dump(data: dict[str, Any]) -> str:
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False).rstrip()


def build_project_tools(
    user_id: str,
) -> list[Callable[..., Any]]:
    """构造一组项目级工具。"""

    @tool
    async def get_project_info(project_id: str) -> str:
        """读取项目元信息:书名、类型、目标字数、单章目标、风格锁。

        参数:
        - project_id: 完整 UUID(从 list_projects 取)

        什么时候用:
        - 写章前确认风格锁、单章目标字数
        - 用户问"这本书设定的是什么类型/字数"
        - 委派子 Agent 前打包项目元信息
        """
        try:
            project = await project_service.get_project(project_id)
        except APIError as e:
            return f"❌ {e.message}"

        lines = [
            f"# 📖 {project.name}",
            "",
            f"- **project_id**: `{project.id}`",
            f"- **类型**: {project.genre or '未设'}",
            f"- **状态**: {project.status}",
            f"- **目标总字数**: {project.target_words:,}",
            f"- **单章目标字数**: {project.chapter_target_words:,}",
        ]
        if project.style_lock:
            lines.extend([
                "",
                "## 🎯 风格锁",
                "```yaml",
                _yaml_dump(project.style_lock),
                "```",
            ])
        else:
            lines.extend([
                "",
                "## 🎯 风格锁",
                "*(未设定——建议在第一章前用 update_style_lock 锁定人称、文风、节奏)*",
            ])
        return "\n".join(lines)

    @tool
    async def list_chapters(project_id: str) -> str:
        """列出项目的所有章节:编号、标题、字数、最近修改时间。

        参数:
        - project_id: 完整 UUID

        什么时候用:
        - 用户问"我写到第几章了"
        - 续写前确认最新章节号
        - 委派子 Agent 前查找上下文章节
        """
        try:
            project = await project_service.get_project(project_id)
            chapters = await chapter_service.list_chapters(project.id)
        except APIError as e:
            return f"❌ {e.message}"

        if not chapters:
            return f"📭 **{project.name}** 还没有章节。可以让我帮你写第一章。"

        lines = [
            f"# 📚 {project.name} 的章节列表 ({len(chapters)} 章)",
            "",
            "| 章号 | 标题 | 字数 | POV | 最近修改 |",
            "|---:|---|---:|---|---|",
        ]
        for c in chapters:
            mtime = c.updated_at.strftime("%Y-%m-%d %H:%M") if c.updated_at else "-"
            lines.append(
                f"| {c.chapter_num} | {c.title} | {c.word_count:,} | {c.pov or '-'} | {mtime} |"
            )
        total = sum(c.word_count for c in chapters)
        lines.extend(["", f"**累计**: {total:,} 字 / {project.target_words:,} 字目标"])
        return "\n".join(lines)

    @tool
    async def read_chapter(project_id: str, chapter_num: int) -> str:
        """读取单个章节:返回元数据 + 完整正文。

        参数:
        - project_id: 完整 UUID
        - chapter_num: 章节号(从 1 开始)

        什么时候用:
        - 用户让 Agent 评论/修改某章
        - 续写前回看上一章结尾
        - **正文较长时谨慎调用**——读取后会占用主 Agent 上下文。批量
          读连续章节请委派给 chapter-writer 子 Agent(它有独立上下文)。
        """
        try:
            project = await project_service.get_project(project_id)
            chapter, body = await chapter_service.read_chapter_with_body(
                project, chapter_num
            )
        except APIError as e:
            return f"❌ {e.message}"

        lines = [
            f"# 第 {chapter.chapter_num} 章 · {chapter.title}",
            "",
            f"- **字数**: {chapter.word_count:,}",
            f"- **POV**: {chapter.pov or '-'}",
            f"- **故事日**: {chapter.story_day or '-'}",
            f"- **地点**: {chapter.location or '-'}",
        ]
        if chapter.characters:
            lines.append(f"- **出场人物**: {', '.join(chapter.characters)}")
        if chapter.foreshadowing_set:
            lines.append(f"- **本章埋下伏笔**: {', '.join(chapter.foreshadowing_set)}")
        if chapter.foreshadowing_recalled:
            lines.append(f"- **本章回收伏笔**: {', '.join(chapter.foreshadowing_recalled)}")
        if chapter.foreshadowing_hinted:
            lines.append(f"- **本章暗示伏笔**: {', '.join(chapter.foreshadowing_hinted)}")
        lines.extend(["", "---", "", body])
        return "\n".join(lines)

    @tool
    async def update_style_lock(project_id: str, style_lock: dict[str, Any]) -> str:
        """更新项目的"风格锁"——人称、文风、节奏、调性等长期约束。

        参数:
        - project_id: 完整 UUID
        - style_lock: 风格锁字典,例如:
          {
            "person": "第三人称",
            "tense": "过去时",
            "tone": "冷峻克制",
            "pacing": "中速,场景切换不超过 3 个 / 章",
            "narrator_distance": "贴角色心理"
          }
          字段 free-form,但建议一旦定下就不要轻易改——子 Agent 写章
          时会严格遵守这套锁。

        什么时候用:
        - 用户首次设定文风
        - 用户明确要求调整文风(执行前先在对话中确认)

        ⚠️ 这是破坏性操作(影响后续所有章节风格统一)——执行前向用户确认。
        """
        if not isinstance(style_lock, dict) or not style_lock:
            return "❌ style_lock 必须是非空字典。"

        try:
            project = await project_service.get_project(project_id)
            await project_service.update_project(
                project, ProjectUpdate(style_lock=style_lock)
            )
        except APIError as e:
            return f"❌ {e.message}"
        except Exception as e:
            return f"❌ 更新失败: {e}"

        return (
            f"✅ 已更新 **{project.name}** 的风格锁:\n\n"
            f"```yaml\n{_yaml_dump(style_lock)}\n```\n\n"
            "后续章节写作会遵守这套约束。"
        )

    @tool
    async def export_project(
        project_id: str,
        out_path: str | None = None,
    ) -> str:
        """导出项目为 zip 备份（章节正文 + 元数据）。

        参数:
        - project_id: 完整 UUID（从 list_projects 取）
        - out_path: 输出 zip 路径；不填则当前目录 <书名>-<短ID>.zip

        什么时候用:
        - 用户说"帮我备份这个项目""导出这本书""打包交付"
        - 换机器迁移前、交付项目给他人前

        ⚠️ 导出是只读操作（不修改/删除项目）。检索索引是派生缓存, 不打包——
          换机 import 后自动从章节/档案文本重建, 无需额外配置。
        """
        from pathlib import Path

        from novelist_core.services import project_service

        try:
            path = await project_service.export_project(
                project_id,
                out_path=Path(out_path) if out_path else None,
            )
            project = await project_service.get_project(project_id)
            return (
                f"✅ 已导出 **{project.name}**\n\n"
                f"- zip: `{path}`\n\n"
                "用 `novel project import <zip>` 可在另一台机器还原。"
            )
        except APIError as e:
            return f"❌ {e.message}"

    @tool
    async def import_project(zip_path: str, new_id: bool = False) -> str:
        """从 zip 导入项目（绝不覆盖已有项目）。

        参数:
        - zip_path: 本地 zip 文件路径
        - new_id: True=总是生成新项目 ID（导入为副本，规避冲突或显式复制）；
          False=保留源 ID，但若该 ID 已存在则拒绝（提示改用 new_id=True）

        什么时候用:
        - 用户说"导入这个项目文件""恢复备份""把这本书加进来"
        - 接收他人导出的项目包、换机后恢复

        ⚠️ 安全：ID 冲突默认拒绝，永不覆盖已有项目。导入后检索索引会异步自动重建。
        """
        from pathlib import Path

        from novelist_core.services import project_service

        try:
            result = await project_service.import_project(
                Path(zip_path), new_id=new_id
            )
        except APIError as e:
            return f"❌ {e.message}"

        lines = [
            f"✅ 已导入 **{result.project.name}**",
            f"- ID: `{result.project.id}`",
        ]
        if result.new_id_assigned:
            lines.append("- （已分配新 ID）")
        for w in result.warnings:
            lines.append(f"  ⚠ {w}")
        return "\n".join(lines)

    return [
        get_project_info,
        list_chapters,
        read_chapter,
        update_style_lock,
        export_project,
        import_project,
    ]
