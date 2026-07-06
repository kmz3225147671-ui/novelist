"""
长期记忆工具——跨 thread 跨项目记住本地工作区偏好/事实。

设计:
- 开源本地模式使用固定 local namespace,不依赖登录用户
- namespace = ("local", "preferences", category)
- value 都包成 dict {"value": ..., "updated_at": iso, "note": ?},
  方便后期加 ttl / source / confidence 字段不破坏老数据

调用语义:
- remember_preference(category, key, value, note?)  →  覆写
- recall_preferences(category=None)                  →  读全部 / 读某类
- forget_preference(category, key)                   →  删

什么时候用:
- 用户说"我**总是**用第三人称"、"我**不喜欢**对话太多"、
  "我的反派**永远**叫陈深野" → 记下
- 用户问"我之前说过我喜欢什么风格"等 → 调出来念给他

不该记的:
- 单本书的设定(风格锁、人物卡)——那是项目级的,走 archive_tools
- 一次性偏好(本章想冷一点)——一次性的不必跨 thread

namespace category 建议:
- "narration"  人称、视角、距离
- "tone"       文风调性
- "tropes"     喜欢/讨厌的桥段
- "forbidden"  禁忌词、禁忌情节
- "characters" 跨书复用的角色名忌
- "misc"       兜底
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from langchain_core.tools import tool
from langgraph.store.base import BaseStore


logger = logging.getLogger("novelist_core.agents.tools.memory")


def _ns(user_id: str, category: str | None = None) -> tuple[str, ...]:
    """构造本地 namespace tuple。category=None 时返回 prefix(用于 search)。"""
    if category:
        return ("local", "preferences", category)
    return ("local", "preferences")


def build_memory_tools(
    user_id: str,
    store: BaseStore,
) -> list[Callable[..., Any]]:
    """构造记忆工具组。store 由 factory 注入。"""

    @tool
    async def remember_preference(
        category: str,
        key: str,
        value: str,
        note: str | None = None,
    ) -> str:
        """记住用户的一条长期偏好(跨 thread 跨项目)。

        参数:
        - category: 偏好分类。建议固定取值:
          - 'narration'  人称、视角(例:key='person',value='第三人称限制')
          - 'tone'       文风调性
          - 'tropes'     喜欢/讨厌的桥段(value 里写"喜欢"或"讨厌")
          - 'forbidden'  禁忌词/情节
          - 'characters' 跨书复用的角色名/原型
          - 'misc'       不属于上面的
        - key: 该 category 下的细分键,**短**、**英文/拼音/数字**(如
          'narrator_voice'、'no_explicit_violence'、'love_third_person')
        - value: 偏好的实际描述,完整中文短句(不超过 200 字)
        - note: 可选——记下用户原话或上下文(如"用户在 2025-12 说的")

        什么时候用:
        - 用户说"我**总是**...""我**永远**...""我**不喜欢**...""禁止...""必须..."
        - 用户在多本书里反复出现的偏好

        ⚠️ 不该用:
        - 项目级设定(风格锁、人物卡)——走 update_style_lock / write_archive
        - 用户只是这一章想试试的东西

        返回:成功提示 / 失败原因。
        """
        if not category or not key:
            return "❌ category 和 key 都不能为空"
        if len(value) > 1000:
            return "❌ value 太长(>1000 字),请精简"

        record = {
            "value": value.strip(),
            "updated_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        }
        if note:
            record["note"] = note.strip()[:500]

        try:
            await store.aput(_ns(user_id, category), key, record)
        except Exception as e:
            logger.exception("remember_preference failed user=%s", user_id)
            return f"❌ 记忆写入失败: {e}"

        return (
            f"✅ 已记住偏好 [{category}/{key}]\n"
            f"- value: {value.strip()}\n"
            f"- 跨所有项目和会话生效"
        )

    @tool
    async def recall_preferences(category: str | None = None) -> str:
        """召回用户的长期偏好。

        参数:
        - category: 可选——指定某个分类只读这一类;不传则读所有偏好

        什么时候用:
        - 主 Agent 开场前(新 thread)想回顾用户的常用风格
        - 用户问"我之前跟你说过我喜欢什么"、"我的禁忌是哪些"
        - 创建新项目前,先看看用户的 narration / tone 偏好,主动推荐
        - 委派 chapter-writer 之前(尤其是用户没明确风格锁时),
          可以把偏好揉进 task description

        返回:
        - 没记忆:简短提示
        - 有:按 category 分组的 markdown 列表
        """
        try:
            # search prefix——传 ("local", "preferences") 拿全部偏好
            # LangGraph Store 的 search 支持 namespace prefix
            if category:
                items = await store.asearch(_ns(user_id, category))
            else:
                items = await store.asearch(_ns(user_id))
        except Exception as e:
            logger.exception("recall_preferences failed user=%s", user_id)
            return f"❌ 记忆读取失败: {e}"

        if not items:
            if category:
                return f"📭 暂无 [{category}] 类偏好记录"
            return "📭 暂无任何长期偏好记录"

        # 按 category 分组
        by_cat: dict[str, list[tuple[str, dict]]] = {}
        for item in items:
            # item 是 langgraph.store.base.Item,有 .namespace / .key / .value
            ns = item.namespace
            cat = ns[2] if len(ns) >= 3 else "misc"
            by_cat.setdefault(cat, []).append((item.key, item.value))

        lines = [f"# 📒 长期偏好({sum(len(v) for v in by_cat.values())} 条)", ""]
        for cat in sorted(by_cat.keys()):
            lines.append(f"## {cat}")
            for key, val in sorted(by_cat[cat]):
                if not isinstance(val, dict):
                    lines.append(f"- **{key}**: {val}")
                    continue
                v = val.get("value", "")
                updated = val.get("updated_at", "")
                note = val.get("note", "")
                line = f"- **{key}**: {v}"
                meta_parts = []
                if note:
                    meta_parts.append(f"备注: {note}")
                if updated:
                    meta_parts.append(f"更新: {updated[:10]}")
                if meta_parts:
                    line += f" *({'; '.join(meta_parts)})*"
                lines.append(line)
            lines.append("")
        return "\n".join(lines).rstrip()

    @tool
    async def forget_preference(category: str, key: str) -> str:
        """删除一条长期偏好。

        参数:
        - category: 偏好分类
        - key: 该 category 下的具体 key

        什么时候用:
        - 用户说"忘掉之前那条偏好"、"我改主意了,不要再...""你记错了"
        - 主 Agent 通过 recall_preferences 列出来后,用户指定删某条

        ⚠️ 这是破坏性操作——执行前向用户确认,确保 category + key 是他想删的。
        """
        if not category or not key:
            return "❌ category 和 key 都不能为空"

        try:
            existing = await store.aget(_ns(user_id, category), key)
        except Exception as e:
            return f"❌ 检查失败: {e}"

        if existing is None:
            return f"📭 [{category}/{key}] 本来就没记录,无需操作"

        try:
            await store.adelete(_ns(user_id, category), key)
        except Exception as e:
            logger.exception("forget_preference failed user=%s", user_id)
            return f"❌ 删除失败: {e}"

        return f"✅ 已删除偏好 [{category}/{key}]"

    return [remember_preference, recall_preferences, forget_preference]
