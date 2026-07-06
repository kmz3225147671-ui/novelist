# Skills Zip Packages

`novelist-skills` 用于生成可导入的 skills 压缩包，面向 Claude Code、Codex、OpenClaw、Trae 和通用 Agent 工具。

## 构建

```bash
novel skill build --target all --out dist
# 或
python -m novelist_skills.build --target claudecode --out dist
```

输出示例：

```text
dist/novelist-skill-claudecode.zip
dist/novelist-skill-codex.zip
dist/novelist-skill-openclaw.zip
dist/novelist-skill-trae.zip
dist/novelist-skill-generic.zip
```

## Zip 内容

每个 zip 包含：

```text
novelist-skill-<target>/
  manifest.json
  README.md
  SKILL.md
  instructions.md
  prompts/
  tools/
    commands.json
    openai-tools.json
  scripts/
    novelist_skill.py
    doctor.py
```

## Skills 包无需配置

**技能包本身不需要任何配置**——它不携带 API key、不读取自己的配置文件，全部能力通过调用本机已安装的 `novel` CLI 获得。所有 LLM / embedding / Redis 配置都在本机的 `.env` 中，由 `novel` CLI 读取。

因此配置只在本机做一次（之后所有技能包共享）：

```bash
novel config init     # 交互式生成本机 .env
novel doctor          # 验证
```

`manifest.json` 中 `runtime.self_configured` 为 `false`，`runtime.config_command` 为 `novel config init`，明确声明技能包不自带配置。

## 运行模型

skills 包不是自包含服务。它要求目标机器已经安装并配置 `novel` CLI：

- 本机 `.env` 已通过 `novel config init` 配置 Redis、LLM（RAG 检索走本地 BM25，无需额外服务）。
- `novel doctor` 通过。
- Agent 工具通过 zip 内说明调用 `novel ...` 命令或 `scripts/novelist_skill.py`。

## 安全约束

- 不永久删除项目；只允许软归档：`novel project archive <project_id>`。
- 不暴露 `delete_project`。
- 覆盖写、归档、删除偏好等操作必须确认用户意图。
- 不绕过 `storage/projects/<project_id>/.novel/` 安全边界直接写文件。
