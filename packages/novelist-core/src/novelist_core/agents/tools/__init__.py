"""Agent 工具层。

分四类:
- workspace_tools: 用户级（只绑 user_id，跨项目操作）
- project_tools:   项目级（project_id 入参，主 Agent 用）
- archive_tools:   项目级（读写 .novel/ 档案）
- chapter_tools:   项目级（章节正文 CRUD,chapter_writer 子 Agent 用）
"""
