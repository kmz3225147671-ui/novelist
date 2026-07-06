"""
章节级工具——chapter_writer 子 Agent 专用。

设计要点:
- 开源本地模式不暴露登录用户概念,project_id 入参只校验项目是否存在
- **写章必须走 chapter_service**(create_chapter / update_chapter)——
  service 会做文件双写(删旧 + 写新 frontmatter/正文),保证 list_chapters
  能查到新章。❌ 不能绕过 service 直接调 storage.write_chapter_file
- 读章节范围(read_chapter_range)是子 Agent 的核心能力——主 Agent 上
  下文宝贵,不能让它读 5 章正文;子 Agent 有独立上下文,可以一次性
  读多章建立写作上下文
- write_chapter 落盘成功后,**异步触发 RAG 索引**——失败仅 logger.warning,
  不影响主流程

主 Agent novel_manager 没有这套工具——它只能 task() 委派给 chapter_writer。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from langchain_core.tools import tool

from novelist_core.agents.rag import indexer as rag_indexer
from novelist_core.exceptions import APIError
from novelist_core.schemas.chapter import ChapterCreate, ChapterUpdate
from novelist_core.services import chapter_service, project_service, storage


logger = logging.getLogger("novelist_core.agents.tools.chapter")


def build_chapter_tools(
    user_id: str,
) -> list[Callable[..., Any]]:
    """构造一组章节工具,闭包绑死 user_id。"""

    @tool
    async def read_chapter_range(project_id: str, start: int, end: int) -> str:
        """批量读取连续章节的正文 + 元数据。子 Agent 写章前的主要上下文来源。

        参数:
        - project_id: 完整 UUID(从 task description 中提取)
        - start: 起始章号(含)
        - end: 结束章号(含)

        ⚠️ 一次最多读 5 章(end - start + 1 <= 5)——超过会被拒绝,
           需分批读。这是为了控制子 Agent 自身的上下文消耗。
        ⚠️ 范围内不存在的章节会跳过并标注。

        什么时候用:
        - 写新章前回顾前 2-3 章
        - 改写某章前回看前后各 1 章保证连贯
        - 检查伏笔时连续翻阅相关章节
        """
        if end < start:
            return f"❌ end({end}) 必须 >= start({start})"
        if end - start + 1 > 5:
            return f"❌ 一次最多读 5 章,你请求了 {end - start + 1} 章。请分批读。"

        try:
            project = await project_service.get_project(project_id)
        except APIError as e:
            return f"❌ {e.message}"

        parts: list[str] = []
        for num in range(start, end + 1):
            try:
                chapter, body = await chapter_service.read_chapter_with_body(
                    project, num
                )
            except APIError:
                parts.append(f"## 第 {num} 章\n\n*(不存在,跳过)*\n")
                continue

            meta_lines = [f"## 第 {chapter.chapter_num} 章 · {chapter.title}"]
            meta_lines.append(f"*字数 {chapter.word_count:,} · POV {chapter.pov or '-'} · "
                              f"故事日 {chapter.story_day or '-'} · 地点 {chapter.location or '-'}*")
            if chapter.characters:
                meta_lines.append(f"*人物: {', '.join(chapter.characters)}*")
            if chapter.foreshadowing_set:
                meta_lines.append(f"*埋下: {', '.join(chapter.foreshadowing_set)}*")
            if chapter.foreshadowing_recalled:
                meta_lines.append(f"*回收: {', '.join(chapter.foreshadowing_recalled)}*")
            if chapter.foreshadowing_hinted:
                meta_lines.append(f"*暗示: {', '.join(chapter.foreshadowing_hinted)}*")
            meta_lines.extend(["", body, ""])
            parts.append("\n".join(meta_lines))

        return "\n\n---\n\n".join(parts)

    @tool
    async def write_chapter(
        project_id: str,
        chapter_num: int,
        title: str,
        body: str,
        pov: str | None = None,
        story_day: str | None = None,
        location: str | None = None,
        characters: list[str] | None = None,
        foreshadowing_set: list[str] | None = None,
        foreshadowing_recalled: list[str] | None = None,
        foreshadowing_hinted: list[str] | None = None,
        summary: str | None = None,
    ) -> str:
        """写入或覆盖章节(文件 frontmatter + 正文双写)。

        参数:
        - project_id: 完整 UUID
        - chapter_num: 章节号(>=1)
        - title: 章节标题(1-200 字符,内部会清理 \\/:*?"<>|)
        - body: 章节正文(完整章节)
        - pov: 视角人物(可选)
        - story_day: 故事时间(可选,如"第三日"或"X+12")
        - location: 主要地点(可选)
        - characters: 出场人物 list,如 ['陈深野', '苏明']
        - foreshadowing_set/recalled/hinted: 伏笔的"埋下/回收/暗示"三类 list
        - summary: 本章剧情摘要(2-3 句纯剧情,不含元信息)。提供则自动落盘到
          summaries/chapter-<NNN>.md,供主 Agent 回顾和一致性检查读取。
          改写时同路径覆盖(一份章一份摘要)。不提供则跳过(不阻断写章)。

        行为:
        - 章节不存在 → create_chapter(文件新建)
        - 章节已存在 → update_chapter(文件覆盖)
          (这是"改写"场景。写完后 list_chapters 立即能看到新字数和标题。)

        ⚠️ 这是破坏性操作(覆盖)——子 Agent 在 task() 委派时应该已经
           被主 Agent 告知是"新章"还是"改写",直接执行;不需要重新
           向用户确认(用户确认应该在主 Agent 层完成)。
        """
        # 把可选字段默认空 list,避免 service 层 None 报错
        chars = characters or []
        fs_set = foreshadowing_set or []
        fs_rec = foreshadowing_recalled or []
        fs_hint = foreshadowing_hinted or []

        try:
            project = await project_service.get_project(project_id)
        except APIError as e:
            return f"❌ {e.message}"

        # 判断 create vs update——查同章号
        try:
            existing = await chapter_service.get_chapter(project.id, chapter_num)
        except APIError:
            existing = None

        try:
            if existing is None:
                payload = ChapterCreate(
                    chapter_num=chapter_num,
                    title=title,
                    body=body,
                    pov=pov,
                    story_day=story_day,
                    location=location,
                    characters=chars,
                    foreshadowing_set=fs_set,
                    foreshadowing_recalled=fs_rec,
                    foreshadowing_hinted=fs_hint,
                )
                chapter = await chapter_service.create_chapter(project, payload)
                action = "新建"
            else:
                # 改写:走 update,service 会做文件覆盖 + 元数据更新
                update_payload = ChapterUpdate(
                    title=title,
                    body=body,
                    pov=pov,
                    story_day=story_day,
                    location=location,
                    characters=chars,
                    foreshadowing_set=fs_set,
                    foreshadowing_recalled=fs_rec,
                    foreshadowing_hinted=fs_hint,
                )
                chapter = await chapter_service.update_chapter(
                    project, existing, update_payload
                )
                action = "改写"
        except APIError as e:
            return f"❌ {e.message}"
        except Exception as e:
            return f"❌ 写入失败: {e}"

        # 异步触发 RAG 索引——失败只警告,不阻塞返回
        try:
            asyncio.create_task(
                rag_indexer.index_chapter(
                    user_id=user_id,
                    project_id=project_id,
                    chapter_num=chapter.chapter_num,
                    title=chapter.title,
                    body=body,
                    pov=chapter.pov,
                )
            )
        except Exception as e:
            logger.warning("schedule index_chapter failed: %s", e)

        # 章节摘要自动落盘——提供 summary 时写 summaries/chapter-<NNN>.md。
        # 改写时同路径覆盖(一份章一份摘要)。失败只警告,不影响写章。
        if summary and summary.strip():
            try:
                storage.update_archive(
                    project_id=project_id,
                    rel_path=f"summaries/chapter-{chapter.chapter_num:03d}.md",
                    mode="overwrite",
                    content=_format_chapter_summary(chapter, summary.strip()),
                )
            except Exception as e:
                logger.warning("persist chapter summary failed: %s", e)

        # 伏笔台账自动重建——纯本地文件聚合,无 LLM;失败仅警告不阻塞
        try:
            storage.rebuild_foreshadowing_ledger(project_id)
        except Exception as e:
            logger.warning("rebuild foreshadowing ledger failed: %s", e)

        summary_note = (
            "- 摘要: 已落盘 summaries/"
            f"chapter-{chapter.chapter_num:03d}.md"
            if summary and summary.strip()
            else "- 摘要: 未提供(建议补 summary 参数,便于后续回顾与一致性检查)"
        )
        return (
            f"✅ 已{action}第 {chapter.chapter_num} 章「{chapter.title}」\n\n"
            f"- 字数: {chapter.word_count:,}\n"
            f"- POV: {chapter.pov or '-'}\n"
            f"- 出场: {', '.join(chapter.characters) if chapter.characters else '-'}\n"
            f"- 埋伏笔: {', '.join(chapter.foreshadowing_set) if chapter.foreshadowing_set else '-'}\n"
            f"- 回收: {', '.join(chapter.foreshadowing_recalled) if chapter.foreshadowing_recalled else '-'}\n"
            f"{summary_note}\n\n"
            f"文件已落盘(元数据 + 正文同步)。"
        )

    @tool
    async def update_chapter_metadata(
        project_id: str,
        chapter_num: int,
        title: str | None = None,
        pov: str | None = None,
        story_day: str | None = None,
        location: str | None = None,
        characters: list[str] | None = None,
        foreshadowing_set: list[str] | None = None,
        foreshadowing_recalled: list[str] | None = None,
        foreshadowing_hinted: list[str] | None = None,
    ) -> str:
        """只更新章节元数据,**不改正文**。

        参数:
        - project_id: 完整 UUID
        - chapter_num: 章节号(必须已存在)
        - 其余字段:None 表示不改,显式传值表示更新该字段
          (传空 list [] 会清空对应字段;不想清空就别传)

        什么时候用:
        - 写完正文后补充伏笔标记
        - 调整章节标题(不重写正文)
        - 修正 pov / story_day / location 等元数据

        ⚠️ 章节不存在会报错——这个工具只能改已有章节。
        """
        # 收集要更新的字段(只把非 None 的塞进 ChapterUpdate)
        updates: dict[str, Any] = {}
        for key, value in [
            ("title", title),
            ("pov", pov),
            ("story_day", story_day),
            ("location", location),
            ("characters", characters),
            ("foreshadowing_set", foreshadowing_set),
            ("foreshadowing_recalled", foreshadowing_recalled),
            ("foreshadowing_hinted", foreshadowing_hinted),
        ]:
            if value is not None:
                updates[key] = value

        if not updates:
            return "ℹ️ 没有提供任何要更新的字段。"

        try:
            project = await project_service.get_project(project_id)
            chapter = await chapter_service.get_chapter(project.id, chapter_num)
            payload = ChapterUpdate(**updates)
            chapter = await chapter_service.update_chapter(project, chapter, payload)
        except APIError as e:
            return f"❌ {e.message}"
        except Exception as e:
            return f"❌ 更新失败: {e}"

        # 伏笔字段可能变了——重建台账。失败仅警告。
        try:
            storage.rebuild_foreshadowing_ledger(project.id)
        except Exception as e:
            logger.warning("rebuild foreshadowing ledger failed: %s", e)

        return (
            f"✅ 第 {chapter.chapter_num} 章元数据已更新\n\n"
            f"- 标题: {chapter.title}\n"
            f"- POV: {chapter.pov or '-'}\n"
            f"- 字数: {chapter.word_count:,} (正文未改)\n"
            f"- 更新字段: {', '.join(updates.keys())}"
        )

    return [read_chapter_range, write_chapter, update_chapter_metadata]


def _format_chapter_summary(chapter: Any, summary: str) -> str:
    """把章节摘要渲染成 summaries/chapter-<NNN>.md 的内容。

    含轻量元信息头(章号/标题/字数/POV/伏笔)+ 纯剧情摘要正文,
    供主 Agent 快速回顾与一致性检查读取。
    """
    lines = [f"# 第 {chapter.chapter_num} 章「{chapter.title}」摘要", ""]
    meta = [f"*字数 {chapter.word_count:,} · POV {chapter.pov or '-'}"]
    if chapter.story_day:
        meta.append(f"故事日 {chapter.story_day}")
    if chapter.location:
        meta.append(f"地点 {chapter.location}")
    lines.append(" · ".join(meta) + "*")
    lines.append("")
    if chapter.characters:
        lines.append(f"*人物: {', '.join(chapter.characters)}*")
    if chapter.foreshadowing_set:
        lines.append(f"*埋下: {', '.join(chapter.foreshadowing_set)}*")
    if chapter.foreshadowing_recalled:
        lines.append(f"*回收: {', '.join(chapter.foreshadowing_recalled)}*")
    if chapter.foreshadowing_hinted:
        lines.append(f"*暗示: {', '.join(chapter.foreshadowing_hinted)}*")
    lines.extend(["", summary.strip(), ""])
    return "\n".join(lines)
