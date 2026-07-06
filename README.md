# novelist-core

本地优先的长篇小说创作 Agent 引擎。用 deepagents + LangGraph 把"主编 / 编辑 / 校对 / 文笔教练"拆成多个协作 Agent，配合 Chroma 向量检索做长篇一致性管理。提供 **CLI** 与 **可导入的 Skills 压缩包**（面向 Claude Code / Codex / OpenClaw / Trae 等）两种使用形态。

> 本地开源模式：内部使用 `local` 命名空间，**不引入登录、注册、Authorization、配额/限流**。项目移除一律走软归档，**不提供永久删除**。

## 特性

- **多 Agent 协作**：`novel-manager` 主 Agent 委派 `chapter-writer`（写章）与 `consistency-checker`（只读审查）。
- **长篇一致性**：跨会话记忆与 RAG 检索为可选增强——`[redis]` extras 持久化会话历史，`[rag]` extras 提供 Chroma + OpenAI 兼容 embedding 的语义检索；极简默认仅用单会话内存记忆。
- **档案系统**：每个项目独立 `.novel/` 目录存人物卡、设定、大纲、总结。
- **两种入口**：`novel` CLI / 主流 Agent 工具的 Skills zip。
- **统一事件流**：CLI 渲染 Rich、Skills 输出 JSON/markdown，共用 `novelist_core.runtime` 一份逻辑。

## 架构

monorepo 多包结构，业务逻辑只在 core 一份：

```text
packages/
  novelist-core/    # 共享核心：settings/services/agents/rag/runtime
  novelist-cli/     # Typer/Rich CLI，命令名 novel
  novelist-skills/  # 生成各平台可导入 zip
```

详见 [docs/architecture.md](docs/architecture.md)、[docs/package-layout.md](docs/package-layout.md)。

## 快速开始

### 1. 一键安装

需要 Python ≥ 3.11。一条命令装好极简默认（文件系统元数据 + LLM Agent 写章，单会话内存记忆，无 Redis、无 RAG），立刻能写小说：

```bash
# Windows
.\install.ps1
# Linux / macOS
./install.sh
```

脚本会建 `.venv`、装三包、按需引导 `.env`、跑 `novel doctor`。装在 `extras` 之外的增强能力一条命令即可补齐：

| 能力 | 命令 | 需要的额外服务 |
|------|------|---------------|
| 极简默认（写小说 + 单会话记忆） | `.\install.ps1` | 仅需 OpenAI 兼容 LLM |
| 跨会话记忆持久化 | `.\install.ps1 -Extras redis` | + Redis 8+ / Redis Stack（DB 0） |
| 语义检索 RAG | `.\install.ps1 -Extras rag` | + OpenAI 兼容 embedding 端点 |
| 全功能 | `.\install.ps1 -All` | 全部以上 |

> 也可手动：`python -m pip install -e packages/novelist-core[all] -e packages/novelist-cli -e packages/novelist-skills`

### 2. 配置 + 验证

```bash
novel config init     # 交互式生成本机 .env（LLM API、embedding、Redis）
novel doctor          # 验证配置；未装 [redis]/[rag] 时对应项标 FAIL（属正常降级）
```

### 3. 试用

```bash
novel project create "我的小说" --genre 科幻 --target 120000 --chapter-target 3000
novel ask "帮我看看当前有哪些项目" --thread main
novel chapter write <project_id> 1 --prompt "按大纲写第一章，3000字"
novel check consistency <project_id> --scope all
```

完整命令见 [docs/cli.md](docs/cli.md)。

## Skills 包

```bash
novel skill build --target all --out dist
```

生成的 zip 导入到 Claude Code / Codex / OpenClaw / Trae 等工具后，**无需单独配置**——它调用本机已配好 `.env` 的 `novel` CLI。详见 [docs/skills.md](docs/skills.md)。

## 安全约束

- 永远不调用 `delete_project`；项目移除只能 `novel project archive`（软归档）。
- 覆盖写、归档、删除偏好等操作默认需确认。
- 不绕过 `storage/projects/<id>/.novel/` 安全路径直接写文件。

详见 [SECURITY.md](SECURITY.md)。

## 测试

- `tests/test_static.py`：无外部依赖的静态门禁（导入、工具暴露、安全断言），CI 自动跑。
- `tests/integration_*.py`：需活的服务 + LLM，手动运行。流程见 [docs/test-plan.md](docs/test-plan.md)。

## 许可证

[MIT](LICENSE)
