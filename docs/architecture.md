# Open-source Core / CLI / Skills Architecture

> 定位：本地优先的开源小说创作核心引擎。提供 CLI 与 Skills 两种入口，不提供登录、注册、JWT、速率限制、用户等级、配额或 SaaS 计费能力，也不提供 HTTP/FastAPI 入口。

## 目标

- 保留小说创作核心能力：项目、章节、档案、Agent 对话、子 Agent 写章、长期偏好、RAG 检索、一致性审查。
- 保留可恢复会话：Redis checkpointer 按 `thread_id` 持久化 Agent 对话历史。
- 保留长篇上下文能力：本地 sqlite3 FTS5 + jieba 中文分词（BM25 关键词检索），零服务、无需 Ollama。
- 简化部署：单机 Redis 8+/Redis Stack + LLM API key；项目与章节元数据走文件系统，无数据库。RAG 检索走标准库 sqlite + 默认 deps 的 jieba，无需额外服务。

## 非目标

- 不做公开 SaaS 多租户。
- 不做用户注册/登录、邮箱验证、JWT/refresh token。
- 不做速率限制、tier、quota、订阅/计费。
- 不做跨用户隔离；默认是本地单人工作区。
- 不提供 HTTP/FastAPI 入口；仅 CLI 与 Skills。

## 技术栈

| 层 | 技术 | 用途 |
|---|---|---|
| Core | `novelist_core` | 共享配置、服务、Agent、RAG、runtime facade |
| CLI | Typer + Rich | `novel` 命令行入口 |
| Skills | zip package | Claude Code / Codex / OpenClaw / Trae / generic Agent 导入包 |
| 文件 | 本地 `storage/projects/<project_id>/.novel/` | 项目与章节元数据、正文、人物卡、摘要、大纲、BM25 检索索引（rag.sqlite3） |
| Agent | deepagents + LangGraph | novel-manager、chapter-writer、consistency-checker |
| Checkpoint | Redis 8+ / Redis Stack + RediSearch | Agent thread 持久化 |
| RAG | sqlite3 FTS5 + jieba（默认 deps，零服务） | 章节/档案关键词检索（BM25 排序） |

## 运行时组件

```text
novel CLI / Skills zip
        │  复用 novelist_core.runtime（流式事件、thread namespace、doctor、tool schema）
        ▼
novelist_core
  ├─ services: project/chapter/storage
  ├─ agents:
  │   ├─ novel-manager
  │   ├─ chapter-writer
  │   └─ consistency-checker
  └─ integrations:
      ├─ storage/projects/<project_id>/.novel/: 项目/章节元数据 + 正文 + rag.sqlite3
      ├─ Redis DB 0 + RediSearch: LangGraph checkpoints
      └─ sqlite3 FTS5 + jieba: RAG（本地, 零服务）
```

CLI 与 Skills 不复制业务逻辑，都通过 `novelist_core.runtime` 复用同一套 Agent、services、RAG、checkpointer 和安全约束。Skills zip 默认调用本机 `novel` CLI，因此目标机器仍需配置 Redis 与 LLM（RAG 已是本地零服务，无需额外配置）。

## 数据模型

### `projects`

一本小说项目。无 `owner_id`。

关键字段：`id`、`name`、`genre`、`target_words`、`chapter_target_words`、`style_lock`、`status`、`storage_path`、`created_at`、`updated_at`。

### `chapters`

章节元数据，与正文同存于本地 markdown 文件的 frontmatter（`chapters/NNN-标题.md`）。

关键字段：`id`、`project_id`、`chapter_num`、`title`、`word_count`、`pov`、`story_day`、`location`、`characters`、`foreshadowing_set`、`foreshadowing_recalled`、`foreshadowing_hinted`、`file_path`。

## 文件存储

每个项目独立 `.novel` 目录：

```text
storage/
└── projects/
    └── <project_id>/
        └── .novel/
            ├── meta.yaml
            ├── chapters/
            │   └── 001-标题.md
            ├── characters/
            ├── summaries/
            ├── outlines/
            │   └── main.yaml
            ├── log/
            └── rag.sqlite3        # BM25 检索索引(派生缓存,可删重建)
```

所有路径解析都走 `novelist_core.services.storage.safe_resolve()`，禁止 `..` 越界。

## Agent 设计

### `novel-manager`

主 Agent，负责列项目、创建项目、看进度，维护风格锁/人物卡/伏笔表/摘要/大纲，管理长期偏好，并在必要时委派子 Agent。

### `chapter-writer`

章节写作子 Agent，负责读取前文章节、档案、大纲、RAG 检索结果，调 `write_chapter` 或 `update_chapter_metadata`。写章后异步触发 RAG 索引；传 `summary` 参数时自动落 `summaries/chapter-<NNN>.md`，并自动重建伏笔台账 `archives/foreshadowing.md`。

### `consistency-checker`

只读一致性审查子 Agent，负责读取章节、档案、大纲，调 `search_chapters` / `search_archives`，输出伏笔、人设、时间线、名字/术语、情节自洽报告。它不挂载 `write_chapter` / `write_archive` 等写工具。优先读系统自动维护的伏笔台账 `archives/foreshadowing.md`（待回收/已回收/凭空回收三段表），再对存疑项用语义检索复核。

### 模型路由

双模型省钱：写作主模型 `AGENT_MODEL_NAME` 用于 `novel-manager` 与 `chapter-writer`（写作质量优先）；轻量模型 `AGENT_MODEL_LIGHT` 用于大纲生成（`generate_outline` / `append_outline`）与 `consistency-checker`（结构化只读任务）。`AGENT_MODEL_LIGHT` 留空时回退主模型，行为与单模型一致，向后兼容。

### 删除约束

Agent 不能永久删除项目。对 Agent 只暴露 `archive_project`（软归档），不暴露 `delete_project`。

## Checkpointer

- 使用 `langgraph-checkpoint-redis` 的 `AsyncRedisSaver`。
- Redis 必须是 Redis 8+ 或 Redis Stack，且 `REDIS_URL` 指向 DB 0。
- 本地线程命名空间形如：`local:t:<client_thread_id>`。
- `novel agent thread list` 通过 Redis SCAN 列出本地线程。

开发启动示例：

```bash
docker run -d --name novel-redis -p 6379:6379 redis:latest
```

## RAG

- 写入章节后（CLI `chapter write` 或 Agent 委派 chapter-writer），异步调用 `index_chapter`。
- 写入档案后，异步调用 `index_archive`（跳过 `chapters/`，其余 `.md` 均入档案索引）。
- 检索索引落在项目 `.novel/rag.sqlite3`（两张 FTS5 虚表：`chapters_fts` / `archives_fts`）。
- 写入前用 jieba 分词、空格连接存进 FTS5 列；查询同样 jieba 分词后 OR 连接成 MATCH 表达式，`bm25()` 排序、`snippet()` 抽片段。
- 索引是派生缓存，可从章节/档案文本完全重建：项目导出不打包 `rag.sqlite3`，导入后自动 `rebuild_index`；损坏时删掉该文件即可（下次写章/检索按需重建）。
- 相对原 Chroma 方案：去掉 Ollama + bge-m3 + onnxruntime 依赖，零服务、纯本地。检索为词法匹配（专有名词/distinctive 短语精准），近义改写不识别——结构化检索（伏笔台账、章节摘要）由独立文件覆盖。


## 多包结构

```text
packages/
  novelist-core/        # 共享核心：settings/services/agents/rag/runtime
  novelist-cli/         # CLI：novel doctor / ask / chat / project / skill build
  novelist-skills/      # Skills zip 生成器：claudecode/codex/openclaw/trae/generic
```

CLI 与 Skills 不复制业务逻辑：它们通过 `novelist_core.runtime` 复用同一套 Agent、services、RAG、checkpointer 和安全约束。skills zip 包默认调用本机 `novel` CLI，因此目标机器仍需配置 Redis 与 LLM（RAG 已是本地零服务）。


依赖：Redis 8+ / Redis Stack（`REDIS_URL=redis://127.0.0.1:6379/0`）、可用的 OpenAI-compatible LLM API key。RAG 检索走标准库 sqlite3 + 默认 deps 的 jieba，无需额外服务。项目与章节元数据走文件系统（STORAGE_ROOT），无数据库。

## 验证

静态门禁无外部依赖，CI 自动运行：

```bash
pytest tests/test_static.py
# 或
python tests/test_static.py
```

端到端手动验证流程（消耗 LLM token）见 [docs/test-plan.md](test-plan.md)。
