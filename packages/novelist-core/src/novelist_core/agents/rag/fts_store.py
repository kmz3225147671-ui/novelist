"""sqlite3 FTS5 本地检索库——按 project_id 隔离。

设计:
- 每项目一个 sqlite 文件: storage/projects/<pid>/.novel/rag.sqlite3
- 两张 FTS5 虚表:
    chapters_fts(chapter_num UNINDEXED, title, pov, body)
    archives_fts(path UNINDEXED, content)
- 中文分词: 写入前用 jieba 分词、空格连接(jieba 负责切词, FTS5 unicode61
  按空白切), 查询同理。UNINDEXED 的 chapter_num/path 只存可取, 不参与全文匹配。
- 检索: query jieba 分词后 MATCH(OR 连接), bm25(表) 排序, snippet() 抽片段。
- 并发: 每次调用各自打开短连接(check_same_thread=False), 开 WAL + busy_timeout,
  sqlite 文件锁兜底跨线程读写。indexer 的 asyncio.Lock 已串行化同项目写。
- 派生缓存: 整库可从章节/档案文本完全重建, export 不打包, import 后调
  rebuild_index 重建——这是相对 chroma 的关键简化(无需 embedding 模型对齐)。

替换前(chromadb)需 Ollama bge-m3 服务 + onnxruntime ~400MB; 现 BM25 零服务、
纯 stdlib sqlite3 + jieba, 与项目「本地低门槛」一致。
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from novelist_core.services import storage as storage_svc


logger = logging.getLogger("novelist_core.agents.rag.fts_store")


def _db_path(project_id: str) -> Path:
    """返回该项目专属 sqlite 文件路径, 确保父目录存在。"""
    proj = storage_svc.project_root(project_id)
    return proj / "rag.sqlite3"


def _open(project_id: str) -> sqlite3.Connection:
    """打开该项目 sqlite 连接, 建好 FTS5 表, 开 WAL + busy_timeout。"""
    path = _db_path(project_id)
    conn = sqlite3.connect(str(path), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS chapters_fts USING fts5(
            chapter_num UNINDEXED,
            title,
            pov,
            body,
            tokenize='unicode61'
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS archives_fts USING fts5(
            path UNINDEXED,
            content,
            tokenize='unicode61'
        );
        """
    )
    conn.commit()
    return conn


def get_connection(project_id: str) -> sqlite3.Connection:
    """返回该项目专属 sqlite 连接(每次新建短连接, 调用方用完即 close)。

    不做连接缓存: sqlite 连接开销 ~ms, 且避免跨线程共享连接的复杂加锁。
    WAL 模式下读写在文件级并发安全。
    """
    return _open(project_id)


def reset_index(project_id: str) -> None:
    """清空并重建 FTS 表——全量重建索引用(rebuild_index 第一步)。

    直接删 rag.sqlite3 文件再由下次 get_connection 重建空表, 比逐条 DELETE 快。
    """
    path = _db_path(project_id)
    path.unlink(missing_ok=True)
    logger.info("Reset FTS index: project=%s", project_id)
