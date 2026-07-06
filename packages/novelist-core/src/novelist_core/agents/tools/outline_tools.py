"""
大纲工具——主 Agent 一次性出 N 章纲,落到 .novel/outlines/main.yaml;
子 Agent chapter-writer 写章前可调 read_outline(chapter_num) 拿到方向。

设计要点:
- generate_outline 用闭包里的 LLM 单例直接出大纲,不走子 Agent——
  生成大纲是一次性的"短脉冲"任务,不需要工具循环
- 落盘走 storage.update_archive(rel_path='outlines/main.yaml'),
  跟人物卡/摘要走同一套路径校验和所有权检查
- read_outline(chapter_num=None) 读全部;给定 chapter_num 时返回单章

yaml schema(尽量稳定,后期改不动):

  project_id: <uuid>
  total_chapters: 100
  premise: "用户给的一句话设定"
  generated_at: "2026-06-17"
  outlines:
    - chapter_num: 1
      title: "异常信号"
      summary: "陈深野在例行检测时发现冰芯有不该存在的有机信号..."
      key_beats:
        - "样本异常出现"
        - "对照检测确认"
        - "结尾留钩子:谁先离开了实验室"
      foreshadowing_to_set:
        - "陈深野童年高烧后的失忆"
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import date
from typing import Any

import yaml
from langchain_core.tools import tool

from novelist_core.exceptions import APIError
from novelist_core.services import project_service, storage


logger = logging.getLogger("novelist_core.agents.tools.outline")


_OUTLINE_PATH = "outlines/main.yaml"


_OUTLINE_PROMPT = """\
你是资深小说编辑,要为一本{genre}小说生成 {total_chapters} 章大纲。

【作品设定】
{premise}

{hint_block}\
【硬要求】
1. 输出**纯 YAML**,不要 markdown 代码块包裹,不要任何解释文字
2. 每一章 1 个 entry,字段固定:chapter_num / title / summary / key_beats / foreshadowing_to_set
3. summary 80-150 字,key_beats 3-5 条短句(每条 < 30 字)
4. 节奏:开篇钩子要狠,中段冲突递进,后 1/3 是 climax,最后一章收尾
5. 整体围绕"作品设定"展开,不要跑题

【输出格式示例】
outlines:
  - chapter_num: 1
    title: "异常信号"
    summary: "陈深野在例行检测时发现..."
    key_beats:
      - "冷开篇:实验室异常"
      - "对照检测确认非污染"
      - "钩子:有人先离开了"
    foreshadowing_to_set:
      - "童年失忆"

现在请输出 {total_chapters} 章的完整 YAML(只输出 outlines 列表,不要其他键):
"""


_APPEND_PROMPT = """\
你是资深小说编辑,要为这本{genre}小说**续写**大纲——已规划前 {existing_max} 章,
现在从第 {from_chapter} 章起再补 {count} 章,到第 {to_chapter} 章。

【作品设定】
{premise}

【已有章节末尾(续写衔接参考,不要重复这些章)】
{recent_block}

{hint_block}\
【硬要求】
1. 输出**纯 YAML**,不要 markdown 代码块包裹,不要任何解释文字
2. 每一章 1 个 entry,字段固定:chapter_num / title / summary / key_beats / foreshadowing_to_set
3. chapter_num 从 {from_chapter} 起、连续递增到 {to_chapter}(系统会强制校正,你大致对即可)
4. summary 80-150 字,key_beats 3-5 条短句(每条 < 30 字)
5. **承接已有末尾的情节线**,不能断裂;可回收前文埋的伏笔(在 summary 里点一句)
6. 节奏继续推进,避免和前面重复

【输出格式示例】
outlines:
  - chapter_num: {from_chapter}
    title: "..."
    summary: "..."
    key_beats:
      - "..."
    foreshadowing_to_set:
      - "..."

现在请输出这 {count} 章的完整 YAML(只输出 outlines 列表,不要其他键):
"""


def build_outline_tools(
    user_id: str,
    llm: Any,  # ChatOpenAI,但避免循环 import
) -> list[Callable[..., Any]]:
    """构造大纲工具组。llm 由 factory 注入(共享单例)。"""

    async def _verify_owned(project_id: str) -> tuple[str | None, Any]:
        """所有权校验。成功返回 (None, project),失败返回 (err_msg, None)。"""
        try:
            proj = await project_service.get_project(project_id)
        except APIError as e:
            return f"❌ {e.message}", None
        return None, proj

    @tool
    async def generate_outline(
        project_id: str,
        total_chapters: int,
        premise: str,
        hint: str | None = None,
    ) -> str:
        """为整本书生成 N 章大纲,落盘到 outlines/main.yaml。

        参数:
        - project_id: 完整 UUID
        - total_chapters: 大纲总章数(建议 20-100,太少没结构,太多 LLM 容易乱)
        - premise: 一句话核心设定(主角 + 核心冲突 + 世界观钩子,
          例:"南极极南站的微生物学家在 78 万年前的冰芯里发现活性有机信号")
        - hint: 可选的额外指令(节奏偏好、必须埋的伏笔、结局倾向)

        什么时候用:
        - 用户开新书,锁完风格 + 主角后,要求"出个 30 章大纲"
        - 已写若干章后,用户要求重新规划后半本——但要先警告会覆盖现有大纲

        ⚠️ overwrite 已有大纲——执行前请先用 read_outline 看一下,
        如果已有大纲,要向用户确认再覆盖。

        返回:
        - 成功:大纲摘要(前 10 章 title 列表 + 总章数 + 落盘路径)
        - 失败:错误信息
        """
        if total_chapters < 5 or total_chapters > 200:
            return "❌ total_chapters 必须在 5-200 之间(太少没结构,太多易乱)"
        if len(premise.strip()) < 10:
            return "❌ premise 太短——至少 10 字,描述核心设定"

        err, proj = await _verify_owned(project_id)
        if err:
            return err

        genre = proj.genre or "通用类型"
        hint_block = f"【额外要求】\n{hint.strip()}\n\n" if hint else ""

        prompt = _OUTLINE_PROMPT.format(
            genre=genre,
            total_chapters=total_chapters,
            premise=premise.strip(),
            hint_block=hint_block,
        )

        # 调 LLM 出大纲。直接 ainvoke,不走工具循环
        try:
            resp = await llm.ainvoke(prompt)
            raw = resp.content if hasattr(resp, "content") else str(resp)
        except Exception as e:
            logger.exception("LLM 生成大纲失败 user=%s project=%s", user_id, project_id)
            return f"❌ LLM 调用失败: {e}"

        # 模型有时还是会带 ```yaml ... ``` 代码块——剥掉
        yaml_text = _strip_code_fence(raw)

        # 校验 YAML 能 parse,且至少有 outlines 列表
        try:
            data = yaml.safe_load(yaml_text)
        except yaml.YAMLError as e:
            return f"❌ LLM 返回的不是合法 YAML: {e}\n\n原始输出前 500 字:\n{raw[:500]}"

        if not isinstance(data, dict) or "outlines" not in data:
            # 有的模型直接输出 list——兼容一下
            if isinstance(data, list):
                data = {"outlines": data}
            else:
                return (
                    "❌ LLM 输出不含 outlines 列表。"
                    f"原始输出前 500 字:\n{raw[:500]}"
                )

        outlines = data.get("outlines", [])
        if not isinstance(outlines, list) or len(outlines) == 0:
            return "❌ outlines 列表为空"

        # 章数兼容——LLM 可能少给/多给一两章,只警告不报错
        actual = len(outlines)
        warn = ""
        if abs(actual - total_chapters) > 2:
            warn = (
                f"⚠️ 实际生成 {actual} 章,与请求的 {total_chapters} 章相差较多;"
                "如不满意可重试。\n\n"
            )

        # 补完整 yaml 包装(把元数据放进去,方便 read 直接给 chapter-writer 用)
        full_data = {
            "project_id": project_id,
            "total_chapters": actual,
            "premise": premise.strip(),
            "generated_at": date.today().isoformat(),
            "outlines": outlines,
        }
        full_yaml = yaml.safe_dump(
            full_data, allow_unicode=True, sort_keys=False, default_flow_style=False,
        )

        # 落盘
        try:
            msg = storage.update_archive(
                project_id=project_id,
                rel_path=_OUTLINE_PATH,
                mode="overwrite",
                content=full_yaml,
            )
        except APIError as e:
            return f"❌ 落盘失败: {e.message}"
        except Exception as e:
            return f"❌ 落盘失败: {e}"

        # 给主 Agent 一个紧凑的回执——前 10 章标题列表
        preview_lines = [f"{warn}✅ 大纲已生成并落盘到 `{_OUTLINE_PATH}`", ""]
        preview_lines.append(f"- 总章数: **{actual}**")
        preview_lines.append(f"- 设定: {premise.strip()[:80]}{'...' if len(premise) > 80 else ''}")
        preview_lines.append("")
        preview_lines.append("**前 10 章标题:**")
        for entry in outlines[:10]:
            if not isinstance(entry, dict):
                continue
            num = entry.get("chapter_num", "?")
            title = entry.get("title", "(无标题)")
            preview_lines.append(f"- 第 {num} 章「{title}」")
        if actual > 10:
            preview_lines.append(f"- ...(剩余 {actual - 10} 章)")

        return "\n".join(preview_lines)

    @tool
    async def read_outline(project_id: str, chapter_num: int | None = None) -> str:
        """读取项目大纲。

        参数:
        - project_id: 完整 UUID
        - chapter_num: 可选——指定某章号则只返回那一章,不指定返回全部章节标题 + 设定

        什么时候用:
        - chapter-writer 子 Agent 写章前,调 read_outline(chapter_num=N) 拿方向
        - 主 Agent 用户问"我这本书后面要写什么",调 read_outline() 列出后续章节
        - 用户要修改某章方向,先 read_outline(chapter_num=N) 看现有规划

        返回:
        - 没有大纲:提示去 generate_outline
        - 有大纲、未指定章号:总章数 + 设定 + 全部章节标题列表
        - 指定章号:该章完整 entry(title + summary + key_beats + 伏笔)
        """
        err, _proj = await _verify_owned(project_id)
        if err:
            return err

        try:
            content, _size, _truncated = storage.read_archive(
                project_id, _OUTLINE_PATH,
            )
        except APIError as e:
            # 没有 outline 文件
            if "找不到" in e.message or "不存在" in e.message:
                return (
                    "📭 此项目尚未生成大纲。\n"
                    "建议:让用户给一句核心设定后,调 generate_outline。"
                )
            return f"❌ {e.message}"
        except Exception as e:
            return f"❌ 读取大纲失败: {e}"

        try:
            data = yaml.safe_load(content)
        except yaml.YAMLError as e:
            return f"❌ 大纲文件 YAML 解析失败: {e}"

        if not isinstance(data, dict):
            return "❌ 大纲文件格式异常(顶层不是 dict)"

        outlines = data.get("outlines", [])
        if not isinstance(outlines, list) or not outlines:
            return "📭 大纲为空,需要重新生成"

        # 单章查询。LLM 偶尔传字符串 "5" 而不是 int 5,做个兜底转换
        if chapter_num is not None:
            try:
                target_num = int(chapter_num)
            except (TypeError, ValueError):
                return f"❌ chapter_num 必须是整数,收到 {chapter_num!r}"
            for entry in outlines:
                if isinstance(entry, dict) and entry.get("chapter_num") == target_num:
                    return _format_single_chapter(entry)
            return (
                f"❌ 第 {target_num} 章不在大纲里(总章数 {len(outlines)})。"
                "可能没规划那么远,或大纲是用旧版生成的。"
            )

        # 全量预览
        lines = [
            f"# 📋 大纲(总 {len(outlines)} 章)",
            "",
            f"**设定**: {data.get('premise', '(未记录)')}",
            f"**生成时间**: {data.get('generated_at', '?')}",
            "",
            "## 章节列表",
            "",
        ]
        for entry in outlines:
            if not isinstance(entry, dict):
                continue
            num = entry.get("chapter_num", "?")
            title = entry.get("title", "(无标题)")
            summary = (entry.get("summary") or "").strip()
            short = summary[:60] + ("..." if len(summary) > 60 else "")
            lines.append(f"- **第 {num} 章「{title}」** — {short}")
        return "\n".join(lines)

    @tool
    async def append_outline(
        project_id: str,
        from_chapter: int,
        count: int,
        premise: str | None = None,
        hint: str | None = None,
    ) -> str:
        """为已有大纲**续写**后面 N 章,追加到 outlines/main.yaml(不动已有章节)。

        参数:
        - project_id: 完整 UUID
        - from_chapter: 续写起始章号(必须 > 现有大纲的最大章号,
          否则报错——要改已有章节请用 edit_outline_chapter)
        - count: 续写章数(1-100)
        - premise: 可选——覆盖作品设定;不传则沿用现有大纲的 premise
        - hint: 可选——额外指令(节奏、必埋伏笔、结局倾向)

        什么时候用:
        - 已出过 30 章大纲,写完后用户要"再补 20 章规划"
        - 接近大纲结尾,要规划真正的结局弧线

        返回:新增章标题预览 + 总章数。
        """
        if count < 1 or count > 100:
            return "❌ count 必须在 1-100 之间"
        if from_chapter < 1:
            return f"❌ from_chapter 必须 >= 1,收到 {from_chapter}"

        err, _proj = await _verify_owned(project_id)
        if err:
            return err

        data = _load_outline(project_id)
        if data is None:
            return (
                "📭 此项目尚未生成大纲,无法续写。请先用 generate_outline 生成初始大纲。"
            )

        outlines = data.get("outlines") or []
        if not isinstance(outlines, list) or not outlines:
            return "❌ 现有大纲为空(无 outlines),请先用 generate_outline 重新生成"

        existing_max = 0
        for entry in outlines:
            if isinstance(entry, dict):
                try:
                    existing_max = max(existing_max, int(entry.get("chapter_num", 0)))
                except (TypeError, ValueError):
                    continue
        if from_chapter <= existing_max:
            return (
                f"❌ from_chapter={from_chapter} 已被现有大纲覆盖"
                f"(现有最大章号 {existing_max})。要改已有章节请用 edit_outline_chapter;"
                f"要续写请用 from_chapter={existing_max + 1}。"
            )

        to_chapter = from_chapter + count - 1
        # premise:优先参数,否则沿用现有大纲
        use_premise = (premise.strip() if premise and premise.strip() else data.get("premise", "")).strip()
        if len(use_premise) < 10:
            return "❌ premise 太短——至少 10 字,描述核心设定(可显式传 premise,或确保现有大纲含 premise)"

        genre = "通用类型"
        try:
            genre = (await project_service.get_project(project_id)).genre or "通用类型"
        except APIError:
            pass

        # 取末尾 3 章 summary 做续写衔接参考
        recent = [e for e in outlines if isinstance(e, dict)][-3:]
        recent_block = "\n".join(
            f"- 第 {e.get('chapter_num', '?')} 章「{e.get('title', '?')}」: {(e.get('summary') or '').strip()}"
            for e in recent
        ) or "(无)"
        hint_block = f"【额外要求】\n{hint.strip()}\n\n" if hint else ""

        prompt = _APPEND_PROMPT.format(
            genre=genre,
            existing_max=existing_max,
            from_chapter=from_chapter,
            to_chapter=to_chapter,
            count=count,
            premise=use_premise,
            recent_block=recent_block,
            hint_block=hint_block,
        )

        try:
            resp = await llm.ainvoke(prompt)
            raw = resp.content if hasattr(resp, "content") else str(resp)
        except Exception as e:
            logger.exception("LLM 续写大纲失败 user=%s project=%s", user_id, project_id)
            return f"❌ LLM 调用失败: {e}"

        yaml_text = _strip_code_fence(raw)
        try:
            parsed = yaml.safe_load(yaml_text)
        except yaml.YAMLError as e:
            return f"❌ LLM 返回的不是合法 YAML: {e}\n\n原始输出前 500 字:\n{raw[:500]}"

        new_outlines = parsed.get("outlines") if isinstance(parsed, dict) else parsed
        if not isinstance(new_outlines, list) or not new_outlines:
            return f"❌ 续写输出不含 outlines 列表。原始输出前 500 字:\n{raw[:500]}"

        # 强制校正 chapter_num——LLM 可能从 1 重新编号
        for i, entry in enumerate(new_outlines):
            if isinstance(entry, dict):
                entry["chapter_num"] = from_chapter + i

        # 截到 count 条(防 LLM 多给)
        new_outlines = [e for e in new_outlines if isinstance(e, dict)][:count]

        outlines.extend(new_outlines)
        data["outlines"] = outlines
        data["total_chapters"] = to_chapter
        data["premise"] = use_premise
        _save_outline(project_id, data)

        preview_lines = [
            f"✅ 已续写 {len(new_outlines)} 章并追加到 `{_OUTLINE_PATH}`",
            "",
            f"- 总章数: **{to_chapter}**(原 {existing_max} + 新 {len(new_outlines)})",
            "",
            "**新增章标题:**",
        ]
        for entry in new_outlines:
            num = entry.get("chapter_num", "?")
            title = entry.get("title", "(无标题)")
            preview_lines.append(f"- 第 {num} 章「{title}」")
        return "\n".join(preview_lines)

    @tool
    async def edit_outline_chapter(
        project_id: str,
        chapter_num: int,
        title: str | None = None,
        summary: str | None = None,
        key_beats: list[str] | None = None,
        foreshadowing_to_set: list[str] | None = None,
        foreshadowing_to_recall: list[str] | None = None,
    ) -> str:
        """修改大纲中**某一章**的字段,不动其他章节,不调 LLM。

        参数:
        - project_id: 完整 UUID
        - chapter_num: 要改的章号(必须已存在于大纲)
        - title: 新标题(不传则不改)
        - summary: 新剧情概要(不传则不改)
        - key_beats: 新关键节拍 list(不传则不改;传 [] 会清空)
        - foreshadowing_to_set: 本章要埋的伏笔 list(不传不改;传 [] 清空)
        - foreshadowing_to_recall: 本章要回收的伏笔 list(不传不改;传 [] 清空)

        什么时候用:
        - 用户对某章方向不满意,要定向调整(不是整本重来)
        - 写到某章发现原规划不合理,临时改该章 summary / beats

        返回:该章改后完整内容。
        """
        err, _proj = await _verify_owned(project_id)
        if err:
            return err

        data = _load_outline(project_id)
        if data is None:
            return "📭 此项目尚未生成大纲,无章可改。请先用 generate_outline。"

        outlines = data.get("outlines") or []
        target = None
        for entry in outlines:
            if isinstance(entry, dict):
                try:
                    if int(entry.get("chapter_num", -1)) == int(chapter_num):
                        target = entry
                        break
                except (TypeError, ValueError):
                    continue
        if target is None:
            return f"❌ 第 {chapter_num} 章不在大纲里(总章数 {len(outlines)})。"

        updated: list[str] = []
        if title is not None:
            target["title"] = title
            updated.append("title")
        if summary is not None:
            target["summary"] = summary
            updated.append("summary")
        if key_beats is not None:
            target["key_beats"] = key_beats
            updated.append("key_beats")
        if foreshadowing_to_set is not None:
            target["foreshadowing_to_set"] = foreshadowing_to_set
            updated.append("foreshadowing_to_set")
        if foreshadowing_to_recall is not None:
            target["foreshadowing_to_recall"] = foreshadowing_to_recall
            updated.append("foreshadowing_to_recall")

        if not updated:
            return "ℹ️ 没有提供任何要更新的字段。"

        _save_outline(project_id, data)
        return f"✅ 第 {chapter_num} 章已更新字段: {', '.join(updated)}\n\n" + _format_single_chapter(target)

    return [generate_outline, read_outline, append_outline, edit_outline_chapter]


# ---- helpers ----

_FENCE_RE = re.compile(r"^```(?:yaml|yml)?\s*\n(.*?)\n```\s*$", re.DOTALL)


def _strip_code_fence(text: str) -> str:
    """LLM 偶尔会包代码块,剥掉。多余空白一并清理。"""
    s = text.strip()
    m = _FENCE_RE.match(s)
    if m:
        return m.group(1).strip()
    return s


def _format_single_chapter(entry: dict) -> str:
    """把单章 entry 渲染成给 chapter-writer 看的 markdown。"""
    num = entry.get("chapter_num", "?")
    title = entry.get("title", "(无标题)")
    summary = (entry.get("summary") or "").strip()
    beats = entry.get("key_beats") or []
    fs_set = entry.get("foreshadowing_to_set") or []
    fs_recall = entry.get("foreshadowing_to_recall") or []

    lines = [
        f"# 📋 第 {num} 章「{title}」大纲",
        "",
        f"**剧情概要**: {summary}" if summary else "**剧情概要**: (未记录)",
        "",
    ]
    if beats:
        lines.append("**关键节拍**:")
        for b in beats:
            lines.append(f"- {b}")
        lines.append("")
    if fs_set:
        lines.append("**本章要埋的伏笔**:")
        for f in fs_set:
            lines.append(f"- {f}")
        lines.append("")
    if fs_recall:
        lines.append("**本章要回收的伏笔**:")
        for f in fs_recall:
            lines.append(f"- {f}")
        lines.append("")

    return "\n".join(lines).rstrip()


def _load_outline(project_id: str) -> dict | None:
    """读取并解析 outlines/main.yaml。不存在返回 None;解析失败返回 None。"""
    try:
        content, _size, _truncated = storage.read_archive(project_id, _OUTLINE_PATH)
    except APIError:
        return None
    except Exception:
        return None
    try:
        data = yaml.safe_load(content)
    except yaml.YAMLError:
        return None
    return data if isinstance(data, dict) else None


def _save_outline(project_id: str, data: dict) -> None:
    """全量覆盖写 outlines/main.yaml。"""
    full_yaml = yaml.safe_dump(
        data, allow_unicode=True, sort_keys=False, default_flow_style=False,
    )
    storage.update_archive(
        project_id=project_id,
        rel_path=_OUTLINE_PATH,
        mode="overwrite",
        content=full_yaml,
    )
