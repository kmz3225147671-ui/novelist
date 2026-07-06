"""Tool specification helpers for skills packages."""

from __future__ import annotations

from typing import Any

from novelist_core.agents.tools.archive_tools import build_archive_tools
from novelist_core.agents.tools.chapter_tools import build_chapter_tools
from novelist_core.agents.tools.memory_tools import build_memory_tools
from novelist_core.agents.tools.outline_tools import build_outline_tools
from novelist_core.agents.tools.project_tools import build_project_tools
from novelist_core.agents.tools.rag_tools import build_rag_tools
from novelist_core.agents.tools.workspace_tools import build_workspace_tools
from novelist_core.agents.factory import get_llm
from novelist_core.agents.memory.store import get_store

FORBIDDEN_TOOL_NAMES = {"delete_project"}


def _schema_for_tool(tool: Any) -> dict[str, Any]:
    args_schema = getattr(tool, "args_schema", None)
    if args_schema is None:
        return {"type": "object", "properties": {}}
    if hasattr(args_schema, "model_json_schema"):
        return args_schema.model_json_schema()
    if hasattr(args_schema, "schema"):
        return args_schema.schema()
    return {"type": "object", "properties": {}}


def collect_core_tools(user_id: str = "local") -> list[Any]:
    """Collect public core tools for schema generation, excluding forbidden tools."""
    tools: list[Any] = []
    tools.extend(build_workspace_tools(user_id))
    tools.extend(build_project_tools(user_id))
    tools.extend(build_archive_tools(user_id))
    tools.extend(build_chapter_tools(user_id))
    tools.extend(build_outline_tools(user_id, get_llm()))
    tools.extend(build_rag_tools(user_id))
    tools.extend(build_memory_tools(user_id, get_store()))
    filtered = [tool for tool in tools if getattr(tool, "name", "") not in FORBIDDEN_TOOL_NAMES]
    return filtered


def command_specs() -> list[dict[str, Any]]:
    """Return CLI command specs exposed to skills packages."""
    return [
        {"name": "doctor", "command": "novel doctor", "description": "检查文件存储、Redis/RediSearch、embedding、LLM 配置。"},
        {"name": "config_init", "command": "novel config init", "description": "交互式生成本机 .env（首次配置入口）。"},
        {"name": "config_show", "command": "novel config show", "description": "打印当前生效配置（密钥掩码）。"},
        {"name": "ask", "command": "novel ask <message> --thread <thread>", "description": "单轮流式调用小说 Agent。"},
        {"name": "chat", "command": "novel chat --thread <thread>", "description": "进入交互式小说 Agent 对话。"},
        {"name": "project_list", "command": "novel project list", "description": "列出本地项目。"},
        {"name": "project_create", "command": "novel project create <name>", "description": "创建新小说项目。"},
        {"name": "project_info", "command": "novel project info <project_id>", "description": "读取项目详情。"},
        {"name": "project_archive", "command": "novel project archive <project_id>", "description": "软归档项目；不得永久删除。"},
        {"name": "project_export", "command": "novel project export <project_id> --out <file.zip>", "description": "导出项目为 zip 备份（章节、元数据；检索索引为派生缓存,不打包,导入后自动重建）。"},
        {"name": "project_import", "command": "novel project import <file.zip> [--new-id]", "description": "从 zip 导入项目；ID 冲突默认拒绝，--new-id 导入为新副本。"},
        {"name": "skill_build", "command": "novel skill build --target <target> --out dist", "description": "生成 skills 导入压缩包。"},
    ]


def openai_tool_specs() -> list[dict[str, Any]]:
    """Return OpenAI-compatible function tool specs for available core tools."""
    specs: list[dict[str, Any]] = []
    for tool in collect_core_tools():
        name = getattr(tool, "name", "")
        if not name or name in FORBIDDEN_TOOL_NAMES:
            continue
        specs.append({
            "type": "function",
            "function": {
                "name": name,
                "description": getattr(tool, "description", "") or "",
                "parameters": _schema_for_tool(tool),
            },
        })
    return specs


def skills_manifest(target: str) -> dict[str, Any]:
    """Return a common manifest for one skill package target."""
    return {
        "name": "novelist-local-core",
        "version": "0.1.0",
        "target": target,
        "description": "Local long-form novel writing assistant powered by novelist-core and the novel CLI.",
        "runtime": {
            "requires_cli": "novel",
            "requires_env": ["REDIS_URL", "OPENAI_API_KEY", "OPENAI_BASE_URL", "AGENT_MODEL_NAME"],
            "storage": "storage/projects/<project_id>/.novel",
            "self_configured": False,
            "config_command": "novel config init",
        },
        "safety": {
            "no_permanent_project_delete": True,
            "forbidden_tools": sorted(FORBIDDEN_TOOL_NAMES),
            "project_removal_command": "novel project archive <project_id>",
        },
        "commands": command_specs(),
    }
