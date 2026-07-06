"""rag 包——sqlite FTS5 + jieba 本地关键词检索(BM25 排序)。

替换前是 Chroma 向量库 + Ollama bge-m3 embedding; 现 BM25 零服务、纯本地:
- fts_store: 每项目 rag.sqlite3, 两张 FTS5 虚表
- indexer: jieba 分词写入 + index_chapter/index_archive/remove_chapter/rebuild_index
- 检索工具见 agents/tools/rag_tools.py(search_chapters / search_archives)
"""
