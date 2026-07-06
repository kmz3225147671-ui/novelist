"""Indexer——把章节正文 / 档案文本落进本地 sqlite FTS5 表。

替换前(chromadb): 切片 + bge-m3 向量化 + cosine, 需 Ollama 服务。
现(BM25): jieba 分词 + FTS5 全文索引, bm25() 排序, 零服务。

分词策略:
- 写入: jieba.cut 文本, 空格连接存进 FTS5 列(unicode61 按空白切)
- 查询: 同样 jieba.cut, OR 连接成 MATCH 表达式(召回优先, bm25 自带词频加权)
- 不再手动切片: FTS5 的 snippet() 在检索时按命中位置抽 ~12 token 窗口, 比
  预切 400-600 字 chunk 更精准(直接给到命中段落)

调用接口(异步, 与旧版完全一致):
- index_chapter(user_id, project_id, chapter_num, title, body, pov?)
  → 先按 chapter_num 删旧行再写新行
- index_archive(user_id, project_id, path, content)
  → 先按 path 删旧行再写新行
- remove_chapter(user_id, project_id, chapter_num)  → 章节删除时清理
- rebuild_index(project_id)  → 全量重建(扫描所有章节 + 档案 .md 文件)

性能:
- jieba 单章分词 ~10-30ms, sqlite upsert < 10ms, 异步触发不阻塞主流程
- jieba 首次调用加载默认词典 ~8MB 到内存(进程级, 只一次)

错误处理:
- 任何环节出错只 logger.warning, 不抛——索引失败不应影响章节落盘
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from novelist_core.agents.rag.fts_store import get_connection, reset_index
from novelist_core.services import storage as storage_svc


logger = logging.getLogger("novelist_core.agents.rag.indexer")


# 索引并发锁, 按 (uid, pid) 互斥——同一项目并发写会引起 sqlite busy
_locks: dict[tuple[str, str], asyncio.Lock] = {}


def _get_lock(user_id: str, project_id: str) -> asyncio.Lock:
    key = (user_id, project_id)
    if key not in _locks:
        _locks[key] = asyncio.Lock()
    return _locks[key]


def _tokenize(text: str) -> str:
    """jieba 分词后空格连接(FTS5 unicode61 按空白切)。

    过滤纯标点 token(避免 FTS5 MATCH 语法字符触发解析错误), 保留所有含字母/数字/CJK 的 token。
    """
    import jieba  # 惰性: jieba 在默认 deps, 但首次 import 加载词典, 放函数内避免影响模块导入时延

    tokens = [
        t for t in jieba.cut(text, HMM=True)
        if t.strip() and any(c.isalnum() for c in t)
    ]
    return " ".join(tokens)


def _query_match(query: str) -> str:
    """把查询文本转成 FTS5 MATCH 表达式: 各 token 双引号包裹, OR 连接。

    双引号包裹避免含 - / * 等 FTS5 特殊语法字符的 token 触发解析错误;
    OR 连接保证召回(任一词命中即返回, bm25 排序决定相关性)。
    """
    tokens = _tokenize(query).split()
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens)


async def index_chapter(
    user_id: str,
    project_id: str,
    chapter_num: int,
    title: str,
    body: str,
    pov: str | None = None,
) -> None:
    """索引一章。先删旧行再写——保证更新一致。"""
    lock = _get_lock(user_id, project_id)
    async with lock:
        try:
            await asyncio.to_thread(
                _index_chapter_sync,
                project_id, chapter_num, title, body, pov,
            )
        except Exception as e:
            logger.warning(
                "index_chapter failed: user=%s project=%s ch=%d err=%s",
                user_id, project_id, chapter_num, e,
            )


def _index_chapter_sync(
    project_id: str,
    chapter_num: int,
    title: str,
    body: str,
    pov: str | None,
) -> None:
    """章节索引同步实现。在线程池里跑(sqlite 同步 API)。"""
    conn = get_connection(project_id)
    try:
        conn.execute(
            "DELETE FROM chapters_fts WHERE chapter_num = ?",
            (str(chapter_num),),
        )
        if body and body.strip():
            conn.execute(
                "INSERT INTO chapters_fts(chapter_num, title, pov, body) "
                "VALUES(?, ?, ?, ?)",
                (str(chapter_num), title or "", pov or "", _tokenize(body)),
            )
        conn.commit()
        logger.info(
            "indexed chapter: project=%s ch=%d", project_id, chapter_num,
        )
    finally:
        conn.close()


async def index_archive(
    user_id: str,
    project_id: str,
    path: str,
    content: str,
) -> None:
    """索引一个档案文件(人物卡 / 摘要 / world.md / 伏笔台账等)。"""
    lock = _get_lock(user_id, project_id)
    async with lock:
        try:
            await asyncio.to_thread(
                _index_archive_sync, project_id, path, content,
            )
        except Exception as e:
            logger.warning(
                "index_archive failed: user=%s project=%s path=%s err=%s",
                user_id, project_id, path, e,
            )


def _index_archive_sync(
    project_id: str,
    path: str,
    content: str,
) -> None:
    conn = get_connection(project_id)
    try:
        conn.execute("DELETE FROM archives_fts WHERE path = ?", (path,))
        if content and content.strip():
            conn.execute(
                "INSERT INTO archives_fts(path, content) VALUES(?, ?)",
                (path, _tokenize(content)),
            )
        conn.commit()
        logger.info(
            "indexed archive: project=%s path=%s", project_id, path,
        )
    finally:
        conn.close()


async def remove_chapter(user_id: str, project_id: str, chapter_num: int) -> None:
    """章节被删时清理对应行。"""
    lock = _get_lock(user_id, project_id)
    async with lock:
        try:
            await asyncio.to_thread(
                _remove_chapter_sync, project_id, chapter_num,
            )
        except Exception as e:
            logger.warning(
                "remove_chapter failed: user=%s project=%s ch=%d err=%s",
                user_id, project_id, chapter_num, e,
            )


def _remove_chapter_sync(project_id: str, chapter_num: int) -> None:
    conn = get_connection(project_id)
    try:
        cur = conn.execute(
            "DELETE FROM chapters_fts WHERE chapter_num = ?",
            (str(chapter_num),),
        )
        if cur.rowcount:
            logger.info("removed chapter rows: ch=%d n=%d", chapter_num, cur.rowcount)
        conn.commit()
    finally:
        conn.close()


async def rebuild_index(project_id: str) -> int:
    """全量重建索引: 扫描所有章节 + 档案 .md 文件, 重新索引。

    用于:
    - 项目导入后(章节从 zip 解出, FTS 索引是派生缓存, 不在 zip 内)
    - 索引损坏/丢失后的恢复
    - EMBEDDING/分词策略变更后的重建

    返回已索引的文档数(章 + 档案)。
    """
    lock = _get_lock("__rebuild__", project_id)
    async with lock:
        try:
            return await asyncio.to_thread(_rebuild_sync, project_id)
        except Exception as e:
            logger.warning("rebuild_index failed: project=%s err=%s", project_id, e)
            return 0


def _rebuild_sync(project_id: str) -> int:
    """重建同步实现: 清空 + 扫描章节 + 扫描档案 .md。"""
    reset_index(project_id)
    count = 0

    # ---- 章节 ----
    for fp in storage_svc.list_chapter_files(project_id):
        fm = storage_svc.parse_chapter_frontmatter(fp)
        body = storage_svc.read_chapter_body(fp)
        chapter_num = fm.get("chapter")
        if chapter_num is None:
            continue
        title = fm.get("title", "")
        pov = fm.get("pov", "")
        _index_chapter_sync(project_id, int(chapter_num), title, body, pov)
        count += 1

    # ---- 档案: 走 .novel/ 下所有 .md, 跳过 chapters/(已上面处理) ----
    proj_root = storage_svc.project_root(project_id)
    for fp in proj_root.rglob("*.md"):
        rel = fp.relative_to(proj_root).as_posix()
        if rel.startswith("chapters/"):
            continue
        try:
            content = fp.read_text(encoding="utf-8")
        except OSError:
            continue
        _index_archive_sync(project_id, rel, content)
        count += 1

    logger.info("rebuild_index done: project=%s docs=%d", project_id, count)
    return count
