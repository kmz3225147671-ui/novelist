"""
本地 Agent 工厂——create_user_agent(namespace) 串联工具 + 子 Agent + checkpointer。

设计:
- LLM 模块级单例(无状态、线程安全;HTTP 客户端惰性初始化)。双模型路由:
  get_llm()=写作主模型(主 Agent + chapter-writer),get_llm_light()=轻量模型
  (大纲生成 + consistency-checker)。AGENT_MODEL_LIGHT 留空时回退主模型,向后兼容
- 开源本地模式使用固定 namespace("local") 复用 memory/RAG/checkpointer 结构
- 不预热缓存——每次 chat 调用都新建 Agent。开销主要在 LLM 调用上,
  Agent 构造本身(组装工具列表 + create_deep_agent)是纯 Python,毫秒级
- checkpointer 来自 setup_checkpointer() 单例,Agent 共享同一个
  AsyncRedisSaver,thread_id 隔离不同会话

主 Agent novel_manager 的工具集 = workspace + project + archive(无 chapter 工具)
子 Agent chapter_writer 的工具集 = chapter + archive(可读人物卡/伏笔)
"""

from __future__ import annotations

import logging

from deepagents import create_deep_agent
from langchain_openai import ChatOpenAI
from langgraph.graph.state import CompiledStateGraph

from novelist_core.agents.checkpointer import get_checkpointer
from novelist_core.agents.chapter_writer import CHAPTER_WRITER_PROMPT
from novelist_core.agents.consistency_checker import CONSISTENCY_CHECKER_PROMPT
from novelist_core.agents.memory.store import get_store
from novelist_core.agents.novel_manager import NOVEL_MANAGER_PROMPT
from novelist_core.agents.tools.archive_tools import build_archive_tools
from novelist_core.agents.tools.chapter_tools import build_chapter_tools
from novelist_core.agents.tools.memory_tools import build_memory_tools
from novelist_core.agents.tools.outline_tools import build_outline_tools
from novelist_core.agents.tools.project_tools import build_project_tools
from novelist_core.agents.tools.rag_tools import build_rag_tools
from novelist_core.agents.tools.workspace_tools import build_workspace_tools
from novelist_core.settings import get_settings


logger = logging.getLogger("novelist_core.agents.factory")


# 模块级 LLM 单例。ChatOpenAI 本身是配置对象,HTTP 客户端是惰性初始化的,
# 多协程共享安全。get_llm() 只构造一次。
_llm: ChatOpenAI | None = None
_llm_light: ChatOpenAI | None = None


def get_llm() -> ChatOpenAI:
    """返回写作主模型单例(主 Agent + chapter-writer 用)。OpenAI 兼容。"""
    global _llm
    if _llm is None:
        settings = get_settings()
        _llm = ChatOpenAI(
            model=settings.AGENT_MODEL_NAME,
            base_url=settings.OPENAI_BASE_URL,
            api_key=settings.OPENAI_API_KEY,
            temperature=0.7,   # 写作场景留点创造性,工具调用也还稳
            max_tokens=8192,   # 单次生成上限——一章 4000 字够,留余量给思考
            timeout=120,       # DeepSeek 长输出偶尔慢,放宽到 2 分钟
        )
        logger.info(
            "LLM 已初始化: model=%s base_url=%s",
            settings.AGENT_MODEL_NAME,
            settings.OPENAI_BASE_URL,
        )
    return _llm


def get_llm_light() -> ChatOpenAI:
    """返回轻量模型单例(大纲生成 / 一致性审查用)。

    AGENT_MODEL_LIGHT 留空时回退 AGENT_MODEL_NAME——行为与单模型一致,
    向后兼容。轻量模型 temp 更低(0.4)、追求稳定结构化输出。
    """
    global _llm_light
    if _llm_light is None:
        settings = get_settings()
        model_name = settings.AGENT_MODEL_LIGHT or settings.AGENT_MODEL_NAME
        _llm_light = ChatOpenAI(
            model=model_name,
            base_url=settings.OPENAI_BASE_URL,
            api_key=settings.OPENAI_API_KEY,
            temperature=0.4,   # 大纲/审查要稳定结构化,不需要创造性
            max_tokens=8192,
            timeout=120,
        )
        logger.info(
            "轻量 LLM 已初始化: model=%s (light=%s)",
            model_name,
            bool(settings.AGENT_MODEL_LIGHT),
        )
    return _llm_light


_CHAPTER_WRITER_DESCRIPTION = (
    "专业小说章节写手——委派它来续写新章节、改写已有章节、或润色章节文字。"
    "task description 必须包含: 完整 project_id、章节号、字数目标、"
    "风格锁要点、要呼应的前情、要读的档案路径、情节方向。"
    "它会在独立上下文运行,读不到主 Agent 的对话历史——上下文要一次给够。"
)


_CONSISTENCY_CHECKER_DESCRIPTION = (
    "全书一致性审查官——只读 Agent,扫前 N 章 + 档案,产出 markdown 审查"
    "报告(伏笔未回收 / 人设漂移 / 时间线矛盾 / 拼写错乱 / 情节自相矛盾)。"
    "task description 必须包含: 完整 project_id、审查范围(全书 / 前 N 章 / 第 X-Y 章)、"
    "重点关注维度(伏笔/人设/时间线/全部)、已知背景(主要人物名单、风格锁要点)。"
    "它不写章、不改档案,只输出报告。"
)


def create_user_agent(
    user_id: str = "local",
) -> CompiledStateGraph:
    """构造本地 Agent(主 + 子)。

    参数:
    - user_id: 内部 namespace，开源本地模式默认固定为 "local"

    返回:
    - CompiledStateGraph: 可 .astream() / .ainvoke() 的 LangGraph
      调用时必须传 config={"configurable": {"thread_id": "local:t:<tid>"}}

    Agent 已绑定 checkpointer(AsyncRedisSaver 或 InMemorySaver 降级版),
    同 thread_id 续聊自动从 Redis 恢复历史。元数据走文件系统，无数据库会话。
    """
    # ---- 主 Agent 的工具 ----
    workspace_tools = build_workspace_tools(user_id)
    project_tools = build_project_tools(user_id)
    archive_tools_main = build_archive_tools(user_id)
    # 大纲生成用轻量模型(一次性 YAML 输出,不需写作创造性)
    outline_tools_main = build_outline_tools(user_id, get_llm_light())
    memory_tools_main = build_memory_tools(user_id, get_store())
    rag_tools_main = build_rag_tools(user_id)
    main_tools = (
        workspace_tools
        + project_tools
        + archive_tools_main
        + outline_tools_main
        + memory_tools_main
        + rag_tools_main
    )

    # ---- 子 Agent 的工具 ----
    chapter_tools = build_chapter_tools(user_id)
    archive_tools_sub = build_archive_tools(user_id)
    # chapter-writer 只需要 read_outline,不需要 generate(过滤一下)
    # llm 在此未使用(read_outline 不调 LLM),统一传轻量模型
    outline_tools_sub = [
        t for t in build_outline_tools(user_id, get_llm_light())
        if t.name == "read_outline"
    ]
    rag_tools_sub = build_rag_tools(user_id)
    sub_tools = chapter_tools + archive_tools_sub + outline_tools_sub + rag_tools_sub

    # 子 Agent 定义。name 必须和 prompt 里说的 "chapter-writer" 一致——
    # deepagents 的 task() 工具就是按这个 name 路由的。
    # chapter-writer 继承主 Agent 的强模型(写作质量优先),不显式设 model。
    chapter_writer = {
        "name": "chapter-writer",
        "description": _CHAPTER_WRITER_DESCRIPTION,
        "system_prompt": CHAPTER_WRITER_PROMPT,
        "tools": sub_tools,
    }

    # ---- consistency-checker 的工具(只读组合)----
    # 只挑 project_tools 里的只读项 + archive 只读 + read_outline + rag。
    # 用 tool name 过滤,避免子 Agent 误调写工具(虽然它的 prompt 已经约束了,
    # 双保险还是干净)。
    READONLY_PROJECT = {"get_project_info", "list_chapters", "read_chapter"}
    READONLY_ARCHIVE = {"list_archives", "read_archive"}
    cc_project = [t for t in project_tools if t.name in READONLY_PROJECT]
    cc_archive = [t for t in build_archive_tools(user_id) if t.name in READONLY_ARCHIVE]
    cc_outline = [
        t for t in build_outline_tools(user_id, get_llm_light())
        if t.name == "read_outline"
    ]
    cc_rag = build_rag_tools(user_id)
    cc_tools = cc_project + cc_archive + cc_outline + cc_rag

    consistency_checker = {
        "name": "consistency-checker",
        "description": _CONSISTENCY_CHECKER_DESCRIPTION,
        "system_prompt": CONSISTENCY_CHECKER_PROMPT,
        "tools": cc_tools,
        # 审查是只读结构化任务——路由到轻量模型省钱(不配 AGENT_MODEL_LIGHT
        # 时回退主模型,行为不变)
        "model": get_llm_light(),
    }

    agent = create_deep_agent(
        model=get_llm(),
        tools=main_tools,
        system_prompt=NOVEL_MANAGER_PROMPT,
        subagents=[chapter_writer, consistency_checker],
        checkpointer=get_checkpointer(),
        store=get_store(),
    )

    logger.debug(
        "create_user_agent: namespace=%s main_tools=%d sub_tools=%d cc_tools=%d",
        user_id, len(main_tools), len(sub_tools), len(cc_tools),
    )
    return agent
