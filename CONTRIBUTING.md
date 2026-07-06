# 贡献指南

感谢参与 novelist-core！开始前请先读完本文件。

## 开发环境

需要 Python ≥ 3.11、一个 OpenAI 兼容 LLM（极简默认即够开发/跑测试）。若要跑含 Redis/RAG 的集成场景，再装 `[all]` 并准备对应服务。项目与章节元数据走文件系统（STORAGE_ROOT），无需数据库。

```bash
# 贡献者推荐装全功能 + 测试依赖
python -m pip install -e packages/novelist-core[all,dev] -e packages/novelist-cli -e packages/novelist-skills
# 或用一键脚本：
.\install.ps1 -All          # Windows
./install.sh --all          # Linux / macOS

# 配置本机环境
novel config init
novel doctor
```

> `[dev]` extras 含 `pytest`；`[redis]` 含 redis + langgraph-checkpoint-redis。RAG 检索（sqlite3 FTS5 + jieba, BM25）已随默认 deps 安装，不再需要 `[rag]` extras 或 Ollama。极简默认（无 extras）即可写小说与跑静态测试，redis 重依赖按需安装。

## 跑测试

```bash
# 静态门禁：无外部依赖，CI 也跑这个
pytest tests/test_static.py
# 或
python tests/test_static.py

# 编译检查
python -m compileall packages
```

> 静态测试含 `test_lazy_imports_no_heavy_deps`（确保 redis 等重依赖未被加回顶层 import）与 `test_doctor_runs_without_crash`（doctor 在缺 extras 时不崩）。改了 `rag/fts_store.py` / `checkpointer.py` / `redis.py` / `lifecycle.py` 的 import 位置后务必跑这两个。

端到端手动验证流程见 [docs/test-plan.md](docs/test-plan.md)。

## 代码结构

- **业务逻辑只在 `novelist_core` 一份**。CLI/Skills 都是适配层，只做渲染，不复制业务。
- 流式 Agent 事件统一走 `novelist_core.runtime.agent.stream_agent_events`，各端只渲染。
- 改动请改 core，CLI/Skills 自动复用。

## 必须保留的安全约束

提 PR 前请确认：

1. **不引入** `delete_project` 作为可调用工具/命令；项目移除一律走 `novel project archive` 软归档。
2. **不重新引入** 登录、注册、Authorization、owner_id、quota/rate-limit。本地开源模式用 `local` 命名空间。
3. 覆盖写、归档、删除偏好等破坏性操作默认需确认。
4. 不绕过 `storage/projects/<id>/.novel/` 安全路径直接写文件。
5. 不把 `.env`、API key、运行日志、`storage/` 提交进仓库（见 `.gitignore`）。

## PR 清单

- [ ] `pytest tests/test_static.py` 通过
- [ ] `python -m compileall packages` 通过
- [ ] 没有引入 `delete_project` 暴露
- [ ] 没有重新引入 auth/owner_id/quota
- [ ] 若改了 CLI 命令或工具，同步更新 `docs/` 与 skills manifest
- [ ] 提交信息清晰，不包含密钥

## 报告问题

请先运行 `novel doctor` 并附上结果（注意遮蔽 API key），便于定位环境问题。
