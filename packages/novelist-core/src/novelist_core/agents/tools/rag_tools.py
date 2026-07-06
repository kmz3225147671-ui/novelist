"""
RAG 检索工具——主 Agent 和 chapter-writer 的"按需问"接口。

设计:
- 开源本地模式不暴露登录用户概念,只按 project_id 校验项目存在
- 走 sqlite FTS5 全文检索(BM25 排序 + snippet 抽片段)
- 替换前是 chromadb 向量相似度(需 Ollama bge-m3), 现 BM25 零服务、纯本地
- top_k 默认 5,LLM 觉得够用,太多反而干扰判断

返回格式:markdown,每个 hit 一段:章号/路径 + 文本片段 + bm25 分(可选,越小越相关)
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from langchain_core.tools import tool

from novelist_core.agents.rag.fts_store import get_connection
from novelist_core.agents.rag.indexer import _query_match
from novelist_core.exceptions import APIError
from novelist_core.services import project_service


logger = logging.getLogger("novelist_core.agents.tools.rag")


def build_rag_tools(
    user_id: str,
) -> list[Callable[..., Any]]:
    """构造 RAG 工具组。"""

    async def _verify_owned(project_id: str) -> str | None:
        try:
            await project_service.get_project(project_id)
        except APIError as e:
            return f"❌ {e.message}"
        return None

    @tool
    async def search_chapters(
        project_id: str,
        query: str,
        top_k: int = 5,
    ) -> str:
        """跨章节关键词检索——前文里跟 query 最相关的片段(BM25 排序)。

        参数:
        - project_id: 完整 UUID
        - query: 自然语言问题或描述。例:"陈深野 苏黎"、"父亲失踪"、"科考队长"
        - top_k: 返回前 N 个片段,默认 5(建议 3-10)

        什么时候用:
        - 写第 30 章前,问"陈深野到目前为止跟科考队长的关系如何"
        - 用户问"主角的童年伏笔我都埋在哪几章"
        - 一致性检查:"以前提过的'冷场'是不是 X 章里说的"
        - 主 Agent 上下文塞不下前 50 章时,**用这个代替 read_chapter_range**

        检索方式:中文分词后 BM25 关键词匹配(非语义向量)。专有名词/ distinctive
        短语命中精准;近义改写(如"失踪"↔"不见踪影")不会被识别——这类结构化检索
        请改读 archives/foreshadowing.md 伏笔台账或 summaries/ 章节摘要。

        返回:markdown 格式,每个 hit 标注章号 + 标题 + 命中段落。
        没建过索引返回空,提示用户先写章(写章时自动建索引)。
        """
        if err := await _verify_owned(project_id):
            return err
        if not query.strip():
            return "❌ query 不能为空"
        top_k = max(1, min(top_k, 20))

        try:
            rows = await asyncio.to_thread(_search_chapters_sync, project_id, query, top_k)
        except Exception as e:
            logger.exception("fts query failed user=%s project=%s", user_id, project_id)
            return f"❌ 检索失败: {e}"

        return _format_hits(query, rows, kind="chapter")

    @tool
    async def search_archives(
        project_id: str,
        query: str,
        top_k: int = 5,
    ) -> str:
        """跨档案关键词检索——人物卡/摘要/世界设定/伏笔表里相关的片段(BM25 排序)。

        参数:
        - project_id: 完整 UUID
        - query: 自然语言问题。例:"主角的禁忌""跨国机构的成员名单""科技设定"
        - top_k: 默认 5

        什么时候用:
        - 写章前快速找相关人物卡 / 设定段落,而不是 list_archives + read 全部
        - 一致性检查:"我之前在哪份文档里说过 X"

        ⚠️ 这个搜不到章节正文(那个用 search_chapters)。
        """
        if err := await _verify_owned(project_id):
            return err
        if not query.strip():
            return "❌ query 不能为空"
        top_k = max(1, min(top_k, 20))

        try:
            rows = await asyncio.to_thread(_search_archives_sync, project_id, query, top_k)
        except Exception as e:
            logger.exception("fts query failed user=%s project=%s", user_id, project_id)
            return f"❌ 检索失败: {e}"

        return _format_hits(query, rows, kind="archive")

    return [search_chapters, search_archives]


def _search_chapters_sync(project_id: str, query: str, top_k: int) -> list[dict]:
    """FTS5 检索 chapters_fts。返回 hit dict 列表(chapter_num/title/pov/snippet/score)。"""
    match = _query_match(query)
    if not match:
        return []
    conn = get_connection(project_id)
    try:
        rows = conn.execute(
            "SELECT chapter_num, title, pov, "
            "snippet(chapters_fts, 3, '【', '】', '…', 12) AS snip, "
            "bm25(chapters_fts) AS score "
            "FROM chapters_fts WHERE chapters_fts MATCH ? "
            "ORDER BY bm25(chapters_fts) LIMIT ?",
            (match, top_k),
        ).fetchall()
        return [
            {
                "chapter_num": r["chapter_num"],
                "title": r["title"] or "",
                "pov": r["pov"] or "",
                "snippet": r["snip"] or "",
                "score": r["score"],
            }
            for r in rows
        ]
    finally:
        conn.close()


def _search_archives_sync(project_id: str, query: str, top_k: int) -> list[dict]:
    """FTS5 检索 archives_fts。返回 hit dict 列表(path/snippet/score)。"""
    match = _query_match(query)
    if not match:
        return []
    conn = get_connection(project_id)
    try:
        rows = conn.execute(
            "SELECT path, "
            "snippet(archives_fts, 1, '【', '】', '…', 12) AS snip, "
            "bm25(archives_fts) AS score "
            "FROM archives_fts WHERE archives_fts MATCH ? "
            "ORDER BY bm25(archives_fts) LIMIT ?",
            (match, top_k),
        ).fetchall()
        return [
            {
                "path": r["path"] or "",
                "snippet": r["snip"] or "",
                "score": r["score"],
            }
            for r in rows
        ]
    finally:
        conn.close()


def _format_hits(query: str, rows: list[dict], kind: str) -> str:
    """把检索结果格式化成 markdown。每个 hit 一段:标题 + 命中片段 + bm25 分。"""
    if not rows:
        kind_zh = "章节" if kind == "chapter" else "档案"
        return (
            f"📭 没有找到跟「{query}」相关的{kind_zh}片段。\n"
            "可能原因:还没写过对应章节/档案,或者索引没建起来"
            "(写章/写档案时会自动触发索引)。"
        )

    lines = [f"# 🔎 检索「{query}」 → 命中 {len(rows)} 段", ""]
    for i, row in enumerate(rows, start=1):
        if kind == "chapter":
            ch = row["chapter_num"]
            title = row["title"]
            pov = row["pov"]
            header = f"## [{i}] 第 {ch} 章「{title}」"
            if pov:
                header += f" · POV: {pov}"
        else:
            path = row["path"]
            header = f"## [{i}] 档案 `{path}`"
        score = row["score"]
        if isinstance(score, (int, float)):
            header += f"  *(bm25: {score:.3f})*"
        lines.append(header)
        lines.append("")
        # snippet 已是 FTS5 按命中窗口抽取的片段, 限长 800 防 LLM 上下文爆
        snippet = row["snippet"].strip()
        if len(snippet) > 800:
            snippet = snippet[:800] + "...[截断]"
        lines.append(snippet)
        lines.append("")

    return "\n".join(lines).rstrip()
