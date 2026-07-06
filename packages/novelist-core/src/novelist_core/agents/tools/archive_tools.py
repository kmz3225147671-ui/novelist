"""
项目级档案工具——读写 .novel/ 下的"非章节"档案文件。

设计要点:
- 开源本地模式不暴露登录用户概念,只校验项目是否存在
- 章节正文(chapters/ 下的 .md)由 service.update_archive 主动拒写,
  避免 Agent 绕过章节工具直接覆盖正文
- 路径校验依赖 storage.safe_resolve(),禁 ../ 越界
- write_archive 落盘成功后,**异步触发 RAG 索引**(失败仅警告)

主 Agent 和子 Agent 都用这套工具——两者都需要读人物卡、伏笔表、摘要。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any, Literal

from langchain_core.tools import tool

from novelist_core.agents.rag import indexer as rag_indexer
from novelist_core.exceptions import APIError
from novelist_core.services import project_service, storage


logger = logging.getLogger("novelist_core.agents.tools.archive")


# 写入支持的 mode——和 storage.update_archive 对齐
ArchiveMode = Literal["overwrite", "append", "replace_section"]


def build_archive_tools(
    user_id: str,
) -> list[Callable[..., Any]]:
    """构造一组档案工具,闭包绑死 user_id。"""

    async def _verify_owned(project_id: str) -> str | None:
        """所有权校验。验证通过返回 None,失败返回错误消息(给 Agent 看)。"""
        try:
            await project_service.get_project(project_id)
        except APIError as e:
            return f"❌ {e.message}"
        return None

    @tool
    async def list_archives(project_id: str, directory: str = "") -> str:
        """列出项目 .novel/ 下某子目录的所有文件。

        参数:
        - project_id: 完整 UUID
        - directory: 子目录(相对 .novel/),如 'characters'、'summaries';
          空串表示列 .novel/ 根目录

        常见目录:
        - characters/  人物卡
        - summaries/   各幕/卷/弧线摘要
        - log/         写作日志
        - chapters/    章节正文(只看不改;改正文请用章节工具)
        - meta.yaml    项目元数据
        """
        if err := await _verify_owned(project_id):
            return err

        root = storage.project_root(project_id)
        try:
            target = (
                storage.safe_resolve(project_id, directory)
                if directory
                else root
            )
        except APIError as e:
            return f"❌ {e.message}"

        if not target.exists():
            return f"📭 目录不存在: `{directory or '.novel/'}`"
        if not target.is_dir():
            return f"❌ `{directory}` 不是目录,是文件——用 read_archive 读取"

        items = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        if not items:
            return f"📭 目录为空: `{directory or '.novel/'}`"

        lines = [f"# 📂 {directory or '.novel/'} 目录列表", ""]
        for item in items:
            rel = item.relative_to(root).as_posix()
            if item.is_dir():
                count = sum(1 for _ in item.iterdir())
                lines.append(f"- 📁 `{rel}/` ({count} 项)")
            else:
                size = item.stat().st_size
                lines.append(f"- 📄 `{rel}` ({_fmt_bytes(size)})")
        return "\n".join(lines)

    @tool
    async def read_archive(project_id: str, path: str) -> str:
        """读取项目 .novel/ 下的档案文件。

        参数:
        - project_id: 完整 UUID
        - path: 相对 .novel/ 的路径,如 'characters/main.md'、
          'summaries/arc-01.md'、'meta.yaml'

        什么时候用:
        - 写章前读人物卡、风格锁、最新摘要
        - 用户问"主角设定是什么"
        - 子 Agent 委派开始时,通过 path 把上下文一次性读出

        ⚠️ 文件 > 200KB 会自动截断,返回值末尾会标注[内容已截断]。
        """
        if err := await _verify_owned(project_id):
            return err

        try:
            content, size, truncated = storage.read_archive(project_id, path)
        except APIError as e:
            return f"❌ {e.message}"
        except Exception as e:
            return f"❌ 读取失败: {e}"

        header = f"# 📄 {path} ({_fmt_bytes(size)})\n\n"
        suffix = "\n\n*[内容已截断,实际更长]*" if truncated else ""
        return header + content + suffix

    @tool
    async def write_archive(
        project_id: str,
        path: str,
        content: str,
        mode: ArchiveMode = "overwrite",
        section_header: str | None = None,
    ) -> str:
        """写入或更新项目 .novel/ 下的档案文件。

        参数:
        - project_id: 完整 UUID
        - path: 相对 .novel/ 的路径,如 'characters/main.md'
        - content: 文件内容(markdown / yaml / 纯文本)
        - mode:
          - 'overwrite'        覆盖整个文件(没有就创建)
          - 'append'           追加到末尾(适合写日志、增补人物笔记)
          - 'replace_section'  替换某个 markdown 段落(必须配合 section_header)
        - section_header: 仅当 mode='replace_section' 时必填,
          形如 '## 主角'、'### 第一卷主线'。Agent 会在文件中用这个 header
          精确定位段落,只替换该 header 到下一个同级或更高级 header 之间的内容。

        ❌ **禁止** 写 chapters/ 目录下的文件——章节正文请用专门的章节工具
        (主 Agent 没有此工具,需委派给 chapter_writer)。

        什么时候用:
        - 创建/更新人物卡(characters/<name>.md)
        - 写章后追加摘要(summaries/arc-XX.md, mode='append')
        - 修订某幕大纲(replace_section + section_header)

        ⚠️ overwrite/replace_section 是破坏性操作——执行前向用户确认。
        """
        if err := await _verify_owned(project_id):
            return err

        if mode == "replace_section" and not section_header:
            return "❌ mode='replace_section' 必须提供 section_header(如 '## 主角')"

        try:
            msg = storage.update_archive(
                project_id=project_id,
                rel_path=path,
                mode=mode,  # type: ignore[arg-type]
                content=content,
                section_header=section_header,
            )
        except APIError as e:
            return f"❌ {e.message}"
        except Exception as e:
            return f"❌ 写入失败: {e}"

        # 异步触发 RAG 索引——失败只警告。注意 append/replace_section 后
        # 索引的是"用户传进来的 content",不是文件最新全量;够用——LLM 给的
        # 增量本身就是它想让 RAG 找到的内容。要追求 100% 准,后期可以读全文再 index
        try:
            # 跳过明显是元数据/配置的文件,索引意义不大
            skip_paths = ("meta.yaml", "outlines/main.yaml")
            if path not in skip_paths:
                asyncio.create_task(
                    rag_indexer.index_archive(
                        user_id=user_id,
                        project_id=project_id,
                        path=path,
                        content=content,
                    )
                )
        except Exception as e:
            logger.warning("schedule index_archive failed: %s", e)

        return f"✅ {msg}"

    return [list_archives, read_archive, write_archive]


def _fmt_bytes(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.2f} MB"
