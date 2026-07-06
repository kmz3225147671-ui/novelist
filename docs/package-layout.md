# Package Layout

本仓库采用 monorepo 多包结构。

```text
packages/
  novelist-core/
    src/novelist_core/      # 共享核心：settings/services/agents/rag/runtime
  novelist-cli/
    src/novelist_cli/       # Typer/Rich CLI，命令名 novel
  novelist-skills/
    src/novelist_skills/    # skills zip 生成器
```

## 设计原则

- `novelist_core` 不依赖 FastAPI，也不依赖 CLI/skills。
- `novelist_cli` 只负责终端参数解析与 Rich 渲染。
- `novelist_skills` 只负责生成 zip 包，不复制核心业务逻辑。
- Agent 流式事件、thread namespace、doctor 检查、tool schema 生成都放在 `novelist_core.runtime`。

## 使用方式

```bash
# 一键脚本（建 .venv、装三包、引导 .env、跑 doctor）——推荐
.\install.ps1               # Windows，极简默认
./install.sh                # Linux / macOS
.\install.ps1 -All          # 全功能

# 或手动可编辑安装（novel / novelist-skill 写入 .venv/Scripts 或 .venv/bin）
python -m pip install -e packages/novelist-core -e packages/novelist-cli -e packages/novelist-skills

novel doctor
novel ask "帮我列出项目" --thread main
novel skill build --target all --out dist
```
