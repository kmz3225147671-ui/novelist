# CLI Usage

`novel` 是 novelist 本地小说创作引擎的命令行入口。它复用 `novelist-core`，直接在终端运行，无需先启动任何服务。

## 安装 / 启用 `novel` 命令

推荐用一键脚本（建 `.venv`、装三包、引导 `.env`、跑 doctor 一步到位）：

```bash
# Windows（极简默认）
.\install.ps1
# Linux / macOS
./install.sh

# 增强能力（任选其一，重跑即可）
.\install.ps1 -Extras redis       # 跨会话记忆持久化
.\install.ps1 -All                # 全功能
# 注:RAG 检索(BM25)已随默认安装就绪,无需额外 extras 或 Ollama 服务。
```

如需手动可编辑安装（不建 `.venv`，用当前 python）：

```bash
python -m pip install -e packages/novelist-core -e packages/novelist-cli -e packages/novelist-skills
# 全功能：
python -m pip install -e packages/novelist-core[all] -e packages/novelist-cli -e packages/novelist-skills
```

如果 PyPI 访问不稳定，可临时使用国内镜像（给上面任一命令追加）：

```bash
--index-url https://pypi.tuna.tsinghua.edu.cn/simple
```

安装后 `novel` 和 `novelist-skill` 命令可用（`.venv` 下在 `.venv/Scripts/` 或 `.venv/bin/`）。激活虚拟环境后直接运行：

```powershell
.\.venv\Scripts\activate
novel --help
novelist-skill --help
```

未激活虚拟环境时，也可以显式调用：

```powershell
.\.venv\Scripts\novel.exe --help
```

## 首次配置

CLI 依赖一份本机 `.env`（LLM API、embedding、Redis 等；项目与章节元数据走文件系统 STORAGE_ROOT，无数据库）。用交互式向导生成：

```bash
novel config init
```

向导会引导你选择 LLM 服务商（DeepSeek / OpenAI / OpenRouter / 其它自定义），依次填写 `OPENAI_API_KEY`（隐藏输入）、`OPENAI_BASE_URL`、`AGENT_MODEL_NAME`、`AGENT_MODEL_LIGHT`（轻量模型，留空回退主模型）、`REDIS_URL`、`STORAGE_ROOT`，写入仓库根目录 `.env`，并可选立即运行 `novel doctor` 验证。RAG 检索走本地 BM25，无需配置。

其它配置命令：

```bash
novel config show          # 打印当前生效配置（API key / Redis 密码自动掩码）
novel config get <KEY>     # 读取单项（密钥掩码）
novel config set <KEY> <VAL>   # 脚本化设置单项
```

配置完成后运行 `novel doctor` 验证。

## 前置条件

依赖随安装的 extras 而定——极简默认只需 LLM 即可写小说：

- 文件存储（STORAGE_ROOT）：项目与章节元数据，无数据库。**（极简默认即可用）**
- OpenAI-compatible LLM：通过 `OPENAI_API_KEY`、`OPENAI_BASE_URL`、`AGENT_MODEL_NAME` 配置。**（极简默认即可用）**
- Redis 8+ / Redis Stack：仅装了 `[redis]` extras 后才需要。LangGraph checkpointer，需要 RediSearch 且使用 DB 0。未装时自动降级为单会话内存记忆（重启丢历史）。
- RAG 检索：随默认安装就绪（sqlite3 FTS5 + jieba，BM25 关键词排序）。零服务、无需 Ollama / embedding 端点。索引随写章自动落进 `.novel/rag.sqlite3`，损坏时删掉即重建。

先运行：

```bash
novel config init   # 首次配置
novel doctor        # 验证；未装的 extras 对应项会标 FAIL（属正常降级，非崩溃）
```

## 常用命令

```bash
novel project list
novel project create "回声纪元" --genre 科幻 --target 120000 --chapter-target 3000
novel project info <project_id>
novel project archive <project_id>   # 软归档，不永久删除

novel ask "我现在有哪些项目?" --thread main
novel chat --thread main

novel chapter list <project_id>
novel chapter read <project_id> 1
novel chapter write <project_id> 1 --prompt "按大纲写第一章，3000字左右"

novel archive list <project_id>
novel archive read <project_id> characters/main.md
novel archive write <project_id> characters/main.md --mode append --content "..."

novel outline generate <project_id> --chapters 20 --premise "..."
novel outline read <project_id>

novel search chapters <project_id> "冷库 父亲照片"
novel search archives <project_id> "前刑警 失眠症"

novel check consistency <project_id> --scope all

novel skill build --target all --out dist
```

## 安全约束

CLI 不提供 `delete_project`。项目移除统一使用 `novel project archive` 软归档。覆盖写档案、删除偏好、归档项目等操作默认要求确认，可用 `--yes` 做脚本化执行。
