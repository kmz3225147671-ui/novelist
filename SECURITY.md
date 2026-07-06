# 安全策略

## 设计上的安全约束

novelist-core 是**本地优先**的开源工具，采用以下安全设计，请在二次开发或集成时保留：

### 1. 不永久删除项目

- 代码中存在 `delete_project` 工具，但它被列入 `FORBIDDEN_TOOL_NAMES`（`novelist_core/runtime/toolspec.py`），**不会**暴露给 Agent、CLI 命令或 Skills 工具清单。
- 项目移除一律走软归档：`novel project archive <project_id>`。
- Skills zip 的 `manifest.safety.forbidden_tools` 显式声明 `delete_project` 被禁。

### 2. 本地模式，无 SaaS 鉴权

- 使用内部 `local` 命名空间，**不引入** 登录、注册、Authorization、owner_id、quota/rate-limit。
- 适配层（API/CLI/Skills）不应重新引入这些机制。

### 3. 破坏性操作需确认

- 覆盖写档案（`overwrite`/`replace_section`）、归档项目、删除偏好等操作默认要求交互确认；提供 `--yes` 仅供脚本化。
- Skills 包说明强制要求 Agent 在执行前向用户确认。

### 4. 文件安全边界

- 所有项目文件落在 `storage/projects/<project_id>/.novel/` 下。
- 不绕过该路径直接写文件。

## 凭据保护

- `.env` 含 `OPENAI_API_KEY` 等敏感信息，已被 `.gitignore` 忽略，**严禁提交**。
- `novel config show` / `config get` 对 API key 与 Redis URL 密码自动掩码。
- 运行日志（`*.log`）、`storage/`、`.claude/` 均已 gitignore，避免误提交运行时数据。

## 报告安全漏洞

发现安全问题时，请不要在公开 issue 中披露细节。请私下联系维护者，说明：

- 问题复现步骤
- `novel doctor` 输出（遮蔽密钥）
- 影响范围

确认后会在新版本中修复并致谢。
