"""Outline, search, preference, and check commands backed by Agent turns."""

from __future__ import annotations

import asyncio

import typer

from novelist_cli.streaming import stream_to_terminal

outline_app = typer.Typer(help="大纲命令")
search_app = typer.Typer(help="RAG 搜索命令")
pref_app = typer.Typer(help="长期偏好命令")
check_app = typer.Typer(help="一致性检查命令")


@outline_app.command("generate")
def outline_generate(project_id: str, chapters: int = typer.Option(..., "--chapters"), premise: str = typer.Option(..., "--premise"), thread: str = "cli-outline") -> None:
    asyncio.run(stream_to_terminal(
        f"项目 ID 是 {project_id}。请调用 generate_outline 生成 {chapters} 章大纲。premise: {premise}",
        thread_id=thread,
    ))


@outline_app.command("read")
def outline_read(project_id: str, chapter_num: int | None = None, thread: str = "cli-outline") -> None:
    extra = f"第 {chapter_num} 章" if chapter_num else "完整大纲"
    asyncio.run(stream_to_terminal(f"项目 ID 是 {project_id}。请调用 read_outline 读取{extra}。", thread_id=thread))


@outline_app.command("append")
def outline_append(
    project_id: str,
    from_chapter: int = typer.Option(..., "--from", help="续写起始章号(须大于现有最大章号)"),
    count: int = typer.Option(..., "--count", help="续写章数(1-100)"),
    premise: str = typer.Option("", "--premise", help="可选,覆盖作品设定;不传沿用现有"),
    hint: str = typer.Option("", "--hint", help="可选,额外指令"),
    thread: str = "cli-outline",
) -> None:
    """为已有大纲续写后面 N 章(不动已有章节)。"""
    msg = f"项目 ID 是 {project_id}。请调用 append_outline 续写大纲: from_chapter={from_chapter}, count={count}。"
    if premise:
        msg += f" premise={premise}"
    if hint:
        msg += f" hint={hint}"
    asyncio.run(stream_to_terminal(msg, thread_id=thread))


@outline_app.command("edit")
def outline_edit(
    project_id: str,
    chapter_num: int = typer.Option(..., "--chapter", help="要改的章号"),
    title: str = typer.Option("", "--title", help="新标题;空表示不改"),
    summary: str = typer.Option("", "--summary", help="新剧情概要;空表示不改"),
    thread: str = "cli-outline",
) -> None:
    """定向修改大纲中某章的标题/概要(不动其他章节,不调 LLM)。"""
    parts = [f"项目 ID 是 {project_id}", f"请调用 edit_outline_chapter 改第 {chapter_num} 章"]
    if title:
        parts.append(f"title={title}")
    if summary:
        parts.append(f"summary={summary}")
    asyncio.run(stream_to_terminal("。".join(parts) + "。", thread_id=thread))


@search_app.command("chapters")
def search_chapters(project_id: str, query: str, top_k: int = 5, thread: str = "cli-search") -> None:
    asyncio.run(stream_to_terminal(f"项目 ID 是 {project_id}。请调用 search_chapters: query={query!r}, top_k={top_k}，并原样展示结果。", thread_id=thread))


@search_app.command("archives")
def search_archives(project_id: str, query: str, top_k: int = 5, thread: str = "cli-search") -> None:
    asyncio.run(stream_to_terminal(f"项目 ID 是 {project_id}。请调用 search_archives: query={query!r}, top_k={top_k}，并原样展示结果。", thread_id=thread))


@pref_app.command("list")
def pref_list(category: str | None = None, thread: str = "cli-pref") -> None:
    msg = f"请调用 recall_preferences 读取 {category} 类偏好。" if category else "请调用 recall_preferences 读取所有长期偏好。"
    asyncio.run(stream_to_terminal(msg, thread_id=thread))


@pref_app.command("set")
def pref_set(category: str, key: str, value: str, thread: str = "cli-pref") -> None:
    asyncio.run(stream_to_terminal(f"请调用 remember_preference 记住偏好: category={category}, key={key}, value={value}", thread_id=thread))


@pref_app.command("delete")
def pref_delete(category: str, key: str, yes: bool = typer.Option(False, "--yes", "-y"), thread: str = "cli-pref") -> None:
    if not yes:
        typer.confirm(f"确认删除偏好 {category}/{key}?", abort=True)
    asyncio.run(stream_to_terminal(f"请调用 forget_preference 删除偏好: category={category}, key={key}", thread_id=thread))


@check_app.command("consistency")
def check_consistency(project_id: str, scope: str = typer.Option("all", "--scope"), thread: str = "cli-check") -> None:
    asyncio.run(stream_to_terminal(
        f"项目 ID 是 {project_id}。请委派 consistency-checker 做一致性审查，范围={scope}。重点关注伏笔、人设、时间线、名字拼写。",
        thread_id=thread,
    ))
