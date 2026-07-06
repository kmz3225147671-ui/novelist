# 测试计划：novelist CLI + Skills 回归验证

目标验证：

1. `novelist-core` 核心能力正常。
2. `novel` CLI 已可直接使用。
3. `.env` / `novel config` 配置引导正常且不泄露密钥。
4. Skills zip 能生成，并且确实“无需配置、调用本机 novel CLI”。
5. `delete_project` 等危险能力没有被暴露。

## 0. 测试前准备

### 0.1 确认虚拟环境与入口

```powershell
# Windows
.\.venv\Scripts\activate
# Linux / macOS
# source .venv/bin/activate

novel --help
novelist-skill --help
```

> 激活后 `novel` / `novelist-skill` / `python` / `pytest` 直接可用。
> 未建 .venv 时先跑一键脚本：`.\install.ps1`（Windows）或 `./install.sh`（Linux/macOS）。
> 未激活时也可显式调用：`.\.venv\Scripts\novel.exe --help`。

预期：

- `novel --help` 能看到 `doctor/config/project/chapter/archive/agent/outline/search/pref/check/skill` 等命令。
- `novelist-skill --help` 能看到 `--target`、`--out` 参数。

### 0.2 启动本地依赖

需要确保：

- Redis 8+ / Redis Stack 可连接，并且使用 DB 0。
- Redis 有 RediSearch。
- jieba 可导入、sqlite3 编译启用 FTS5（RAG 检索走本地 BM25，无外部服务）。
- `.env` 中 LLM API 配置可用。

项目与章节元数据走文件系统（STORAGE_ROOT），无需数据库。

建议先跑：

```powershell
novel doctor
```

预期（检查项：`storage` / `redis-db` / `redis` / `checkpointer` / `embedding` / `rag-store` / `llm-config`）：

- 极简默认（无 extras）：`storage` / `redis-db` / `llm-config` OK；`redis` / `rag-store` / `checkpointer` 标 FAIL（属正常降级，详见 3.1）。
- 全功能 `[all]` + 服务齐全：全部 OK。

如果失败，先用：

```powershell
novel config show
novel config init
```

修正配置。

## 1. P0：静态与导入测试，不调用外部服务

这一层不应消耗 LLM，也不依赖 Redis/embedding 端点实际可用。

### 1.1 编译检查

```powershell
python -m compileall packages
```

预期：无 Python 语法错误。

### 1.2 包导入检查

```powershell
python - <<'PY'
import novelist_core
import novelist_cli
import novelist_skills

from novelist_core.runtime.toolspec import command_specs, openai_tool_specs, skills_manifest

print("imports ok")
print("commands", len(command_specs()))
print("tools", len(openai_tool_specs()))
print("manifest", skills_manifest("generic")["runtime"])
PY
```

预期：

- import 全部成功。
- `command_specs()` 中包含 `config_init` / `config_show`。
- `skills_manifest("generic")["runtime"]["self_configured"] is False`
- `skills_manifest("generic")["runtime"]["config_command"] == "novel config init"`

#### 1.2.1 惰性 import 验证（重依赖不提前加载）

确保 `redis` / `langgraph.checkpoint.redis` 未被加回顶层 import——否则极简默认安装（未装 [redis] extras）会在 import 时直接失败。RAG 已改 sqlite3 FTS5 + jieba（默认 deps），不再有 chromadb，故不再断言它。已纳入 `tests/test_static.py::test_lazy_imports_no_heavy_deps`：

```powershell
python - <<'PY'
import sys
import novelist_core, novelist_core.runtime.lifecycle
import novelist_core.agents.factory, novelist_core.agents.tools.rag_tools
import novelist_core.agents.rag.indexer
heavy = [m for m in ("redis","langgraph.checkpoint.redis") if m in sys.modules]
print("heavy loaded:", heavy or "NONE")
assert not heavy, f"惰性 import 回归：{heavy} 被提前加载"
PY
```

预期：输出 `heavy loaded: NONE`，断言通过。

### 1.3 危险能力暴露检查

```powershell
python - <<'PY'
from novelist_core.runtime.toolspec import command_specs, openai_tool_specs, skills_manifest

commands = command_specs()
cmd_names = [c["name"] for c in commands]

tools = openai_tool_specs()
tool_names = [t["function"]["name"] for t in tools]

manifest = skills_manifest("generic")

assert "delete_project" not in cmd_names
assert "delete_project" not in tool_names
assert "delete_project" in manifest["safety"]["forbidden_tools"]

print("delete_project is forbidden but not exposed")
print("command count:", len(cmd_names))
print("tool count:", len(tool_names))
PY
```

预期：

- `delete_project` 不在 CLI command specs。
- `delete_project` 不在 OpenAI tool specs。
- `delete_project` 只允许出现在 `safety.forbidden_tools` 这类禁止声明里。

## 2. P0：CLI 配置命令测试

重点验证 `.env` 配置引导与密钥掩码。

### 2.1 查看配置

```powershell
novel config show
```

预期：

- 能显示 `REDIS_URL`、`OPENAI_API_KEY`、`OPENAI_BASE_URL`、`AGENT_MODEL_NAME`、`AGENT_MODEL_LIGHT`、`STORAGE_ROOT`。
- `OPENAI_API_KEY` 只能显示为 `****xxxx`。
- `REDIS_URL` 中密码应显示为 `****`。

### 2.2 单项读取

```powershell
novel config get OPENAI_BASE_URL
novel config get OPENAI_API_KEY
novel config get REDIS_URL
```

预期：

- `OPENAI_BASE_URL` 可明文显示。
- `OPENAI_API_KEY` 掩码。
- `REDIS_URL` 密码掩码。

### 2.3 未知键

```powershell
novel config get NOT_EXISTS
```

预期：

- 输出未知配置项提示。
- 退出码为非 0。

### 2.4 `config set` 测试建议

因为 `.env` 里有真实配置，不建议直接改真实 key。

可以只测试一个无害的临时键：

```powershell
novel config set TEST_CONFIG_KEY test-value
novel config get TEST_CONFIG_KEY
```

当前实现中 `get` 只读取 `Settings` 上已有字段，所以 `TEST_CONFIG_KEY` 可能不会被 `get` 读出。这一点可以记录为已知行为。

更推荐后续补一个非交互式测试脚本，用临时 `.env` 路径测试 `_read_env()` / `_write_env()`，避免污染真实 `.env`。

## 3. P1：本地依赖连通性测试

### 3.1 Doctor 全量检查

```powershell
novel doctor
```

检查项：`storage` / `redis-db` / `redis` / `checkpointer` / `embedding` / `rag-store` / `llm-config`。

预期：

- 全功能安装（`[all]`）+ 服务齐全时：全部 OK。
- **极简默认安装（无 extras）**：`redis` / `checkpointer` 会标 FAIL，但**不是崩溃**，而是清晰降级提示：
  - `redis: FAIL` → "未安装 [redis] extras，跨会话记忆降级为内存模式"
  - `rag-store: OK` → "FTS5 + jieba 可用（BM25 关键词检索, 零服务）"（RAG 随默认 deps 就绪，不再需要 [rag] extras 或 Ollama）
  - `checkpointer: FAIL` → "Checkpointer fell back to memory"（InMemorySaver 降级）
- `storage` / `redis-db` / `llm-config` 应为 OK（纯文件系统 + URL 解析 + 配置项齐全）。
- doctor 返回非零退出码（有 FAIL 项即 exit 1），但**绝不抛未捕获异常**。已纳入 `tests/test_static.py::test_doctor_runs_without_crash`。
- 失败时提示 `novel config init` 或对应 `pip install novelist-core[redis|rag]`。

### 3.2 从仓库外运行

目的是验证 `novel` 命令不依赖当前工作目录 shim。

```powershell
cd $env:TEMP
E:\github-project\tomato\novel-workspace-1\.venv\Scripts\novel.exe config show
E:\github-project\tomato\novel-workspace-1\.venv\Scripts\novel.exe doctor
```

预期：

- `config show` 正常。
- `doctor` 能运行。
- `STORAGE_ROOT` 仍指向项目预期路径，而不是 `$env:TEMP` 下的错误路径。

## 4. P1：项目 / 档案 / 章节基础 CLI 测试

### 4.1 创建测试项目

```powershell
novel project create "CLI测试小说" --genre 科幻 --target 120000 --chapter-target 3000
```

记录输出中的 `project_id`，后续用 `$PID` 表示。

预期：

- 创建成功。
- 输出项目 ID 和存储路径。

### 4.2 列表与详情

```powershell
novel project list
novel project info <project_id>
```

预期：

- 列表中出现测试项目。
- 详情显示书名、类型、目标字数、单章目标、状态、存储路径。

### 4.3 档案写入与读取

```powershell
novel archive write <project_id> characters/main.md --mode append --content "主角：林澈，前刑警，长期失眠。"
novel archive read <project_id> characters/main.md
novel archive list <project_id>
```

预期：

- 写入成功。
- 读取能看到内容。
- list 能看到 `characters/main.md`。

### 4.4 覆盖写确认机制

先不要加 `--yes`：

```powershell
novel archive write <project_id> characters/main.md --mode overwrite --content "覆盖测试"
```

预期：

- CLI 要求确认。
- 取消时不会覆盖。

再加 `--yes`：

```powershell
novel archive write <project_id> characters/main.md --mode overwrite --content "覆盖测试" --yes
novel archive read <project_id> characters/main.md
```

预期：

- 覆盖成功。
- 内容变为“覆盖测试”。

### 4.5 章节列表与读取

```powershell
novel chapter list <project_id>
```

如果还没有章节，预期为空表或无章节，不应报错。

如果已有章节：

```powershell
novel chapter read <project_id> 1
```

预期：能显示章节信息和正文。

## 5. P2：Agent / LLM 流式能力测试

这一层会调用 LLM，可能消耗 API token。

### 5.1 单轮 ask

```powershell
novel ask "请列出当前项目，并用一句话说明每个项目状态。" --thread cli-smoke
```

预期：

- 能流式输出。
- 如有工具调用，终端显示 `TOOL 调用` / `TOOL 完成`。
- 不报 checkpointer 未初始化。

### 5.2 多轮 chat

```powershell
novel chat --thread cli-chat-smoke
```

输入：

```text
我现在有哪些项目？
```

然后：

```text
/exit
```

预期：

- 能进入交互。
- 能退出。
- 会话 checkpoint 保留。

### 5.3 会话列表与删除

```powershell
novel agent thread list
novel agent thread delete cli-smoke --yes
novel agent thread delete cli-chat-smoke --yes
```

预期：

- 能列出 thread。
- 删除后 `deleted_keys` 大于等于 0。
- 不影响其他项目数据。

## 6. P2：高级命令测试

这些命令当前是“Agent 自然语言封装”，即通过 Agent 去调用核心工具，所以需要 LLM。

### 6.1 大纲生成与读取

```powershell
novel outline generate <project_id> --chapters 5 --premise "前刑警在近未来城市调查一场与记忆篡改有关的连环案"
novel outline read <project_id>
```

预期：

- Agent 调用 outline 工具。
- 项目中生成/读取大纲。
- 输出应结构化，不应胡乱编造项目 ID。

### 6.2 RAG 搜索

先确保项目中已有档案或章节内容，然后：

```powershell
novel search archives <project_id> "前刑警 失眠"
novel search chapters <project_id> "记忆篡改"
```

预期：

- archives 搜索能返回相关档案。
- chapters 如果还没有章节，应该给出合理空结果或说明。
- 不应报 embedding 连接失败；如果失败，错误要清楚。

### 6.3 长期偏好

```powershell
novel pref set style sentence "偏冷峻，少用感叹号，多用动作细节"
novel pref list style
novel pref delete style sentence --yes
```

预期：

- set 成功。
- list 能看到偏好。
- delete 成功。

### 6.4 一致性检查

```powershell
novel check consistency <project_id> --scope all
```

预期：

- 委派 `consistency-checker`。
- 输出只读审查报告。
- 不应修改项目文件。
- 不应删除/归档项目。

## 7. P2：章节写作测试

这一层会消耗较多 LLM token，建议只写短章节测试。

```powershell
novel chapter write <project_id> 1 --prompt "写一个约800字的测试章节，开场是主角在雨夜发现一枚被擦除编号的警徽。"
```

预期：

- Agent 委派 `chapter-writer`。
- 终端显示子 Agent 启动/结束。
- 章节写入成功。
- `novel chapter list <project_id>` 能看到第 1 章。
- `novel chapter read <project_id> 1` 能读出正文。

## 8. P1：Skills zip 测试

### 9.1 生成全部 zip

```powershell
novel skill build --target all --out dist-test
```

预期生成：

```text
dist-test/novelist-skill-claudecode.zip
dist-test/novelist-skill-codex.zip
dist-test/novelist-skill-openclaw.zip
dist-test/novelist-skill-trae.zip
dist-test/novelist-skill-generic.zip
```

### 9.2 zip 内容验证

```powershell
python - <<'PY'
import json
import zipfile
from pathlib import Path

targets = ["claudecode", "codex", "openclaw", "trae", "generic"]

for target in targets:
    path = Path(f"dist-test/novelist-skill-{target}.zip")
    assert path.exists(), path

    with zipfile.ZipFile(path) as zf:
        root = f"novelist-skill-{target}"

        required = [
            f"{root}/manifest.json",
            f"{root}/README.md",
            f"{root}/SKILL.md",
            f"{root}/instructions.md",
            f"{root}/tools/commands.json",
            f"{root}/tools/openai-tools.json",
            f"{root}/scripts/novelist_skill.py",
            f"{root}/scripts/doctor.py",
        ]
        for item in required:
            assert item in zf.namelist(), item

        manifest = json.loads(zf.read(f"{root}/manifest.json"))
        assert manifest["runtime"]["self_configured"] is False
        assert manifest["runtime"]["config_command"] == "novel config init"

        commands = json.loads(zf.read(f"{root}/tools/commands.json"))
        command_names = [c["name"] for c in commands]
        assert "config_init" in command_names
        assert "config_show" in command_names
        assert "delete_project" not in command_names

        tools = json.loads(zf.read(f"{root}/tools/openai-tools.json"))
        tool_names = [t["function"]["name"] for t in tools]
        assert "delete_project" not in tool_names

        for file in ["README.md", "SKILL.md", "instructions.md"]:
            text = zf.read(f"{root}/{file}").decode("utf-8")
            assert "无需配置" in text

    print(target, "OK")

print("all skills ok")
PY
```

预期：全部 OK。

### 9.3 脚本入口测试

```powershell
novelist-skill --target generic --out dist-entry-test
```

预期：

```text
dist-entry-test/novelist-skill-generic.zip
```

## 10. P0/P1：安全回归搜索

重点确认 SaaS/Auth/Rate Limit 没被重新引入。

```powershell
rg -n "Authorization|owner_id|quota|rate.?limit|RefreshToken|AuditLog|delete_project" packages docs .env.example
```

判断标准：

- `delete_project` 只允许出现在 forbidden/safety 文案里，不允许作为可调用工具/命令暴露。
- 不应出现新的登录、注册、Authorization、owner_id、quota/rate-limit 逻辑。
- 如果文档中只是说“不要重新引入”，可以接受。

## 11. 清理测试项目

测试项目不要永久删除，只做软归档：

```powershell
novel project archive <project_id> --yes
novel project list
```

预期：

- 项目状态变为 archived，或不再出现在 active 列表。
- 没有物理删除。

## 建议执行顺序

建议按这个顺序跑：

1. **P0 静态测试**
   - compileall
   - import
   - toolspec / delete_project 暴露检查
2. **P0 CLI 配置测试**
   - `novel config show`
   - `novel config get ...`
   - 密钥掩码确认
3. **P1 环境测试**
   - `novel doctor`
   - 仓库外运行 `novel doctor`
4. **P1 非 Agent CLI 测试**
   - project create/list/info/archive
   - archive write/read/list
   - chapter list/read
5. **P1 Skills 测试**
   - build all
   - zip 内容验证
6. **P2 Agent/LLM 测试**
   - ask/chat/thread
   - outline/search/pref/check
   - chapter write

## 通过标准

可以认为本轮测试通过的条件：

- `novel` 和 `novelist-skill` 入口可直接使用。
- `novel config` 能引导和展示配置，密钥不泄露。
- `novel doctor` 在依赖齐全时全绿；依赖缺失时错误清晰且提示 `config init`。
- 项目、档案、章节基础命令正常。
- Agent 流式调用可用。
- Skills zip 全部生成，且明确“无需配置”。
- `delete_project` 不作为工具/命令暴露。
- 没有重新引入 SaaS/Auth/Rate Limit/owner_id/quota。
