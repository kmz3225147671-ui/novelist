"""功能批次 1-4 的确定性单测(均不调 LLM)。

覆盖:
- 任务1:write_chapter 传 summary → summaries/chapter-NNN.md 落盘
- 任务2:edit_outline_chapter 改字段 / append_outline 拒绝与已有章重叠
- 任务3:rebuild_foreshadowing_ledger 匹配分类
- 任务4:get_llm_light 空→回退 / 设→独立
"""

from __future__ import annotations

import asyncio
import tempfile

import pytest

from novelist_core.settings import get_settings


# ---- 共用:临时 STORAGE_ROOT 隔离(沿用 test_static 的 get_settings() 突变约定) ----

@pytest.fixture
def temp_root(tmp_path):
    """把 storage 指到临时目录,测完还原。"""
    settings = get_settings()
    saved = settings.STORAGE_ROOT
    settings.STORAGE_ROOT = str(tmp_path)
    try:
        yield tmp_path
    finally:
        settings.STORAGE_ROOT = saved


def _make_project(tmp_path, name="测试书", genre="科幻"):
    """建一个真实项目(写 meta.yaml),返回 project_id。"""
    from novelist_core.services import project_service
    from novelist_core.schemas.project import ProjectCreate

    project = asyncio.run(
        project_service.create_project(
            ProjectCreate(
                name=name,
                genre=genre,
                target_words=100_000,
                chapter_target_words=1000,
                style_lock=None,
            )
        )
    )
    return project.id


def _disable_rag_index(monkeypatch):
    """write_chapter 会 fire-and-forget 触发 RAG 索引;测试里 no-op 掉避免 sqlite/jieba 副作用。"""
    async def _noop(*args, **kwargs):
        return None

    from novelist_core.agents.tools import chapter_tools as ct
    monkeypatch.setattr(ct.rag_indexer, "index_chapter", _noop)
    monkeypatch.setattr(ct.rag_indexer, "index_archive", _noop)


# ---- 任务 3:伏笔台账 ----

def test_foreshadowing_ledger_classifies(temp_root):
    from novelist_core.services import chapter_service, storage
    from novelist_core.schemas.chapter import ChapterCreate
    from novelist_core.services import project_service

    pid = _make_project(temp_root)
    project = asyncio.run(project_service.get_project(pid))

    # 第1章埋"童年失忆";第2章 hinted"胶卷";第3章回收"童年失忆"
    asyncio.run(chapter_service.create_chapter(project, ChapterCreate(
        chapter_num=1, title="异常信号", body="正文一",
        foreshadowing_set=["童年失忆"])))
    asyncio.run(chapter_service.create_chapter(project, ChapterCreate(
        chapter_num=2, title="胶卷", body="正文二",
        foreshadowing_hinted=["陆海生的胶卷"])))
    asyncio.run(chapter_service.create_chapter(project, ChapterCreate(
        chapter_num=3, title="回收", body="正文三",
        foreshadowing_recalled=["童年失忆"])))

    summary = storage.rebuild_foreshadowing_ledger(pid)
    assert "待回收 1" in summary and "已回收 1" in summary and "凭空回收 0" in summary

    content, _, _ = storage.read_archive(pid, "archives/foreshadowing.md")
    assert "童年失忆" in content
    assert "第 1 章" in content and "第 3 章" in content   # 埋设/回收
    assert "陆海生的胶卷" in content                       # hinted 待回收


# ---- 任务 2:大纲编辑 / 续写校验 ----

def _save_outline_yaml(pid, outlines, premise="主角发现异常信号"):
    from novelist_core.services import storage
    import yaml
    data = {
        "project_id": pid,
        "total_chapters": len(outlines),
        "premise": premise,
        "generated_at": "2026-07-02",
        "outlines": outlines,
    }
    storage.update_archive(
        project_id=pid, rel_path="outlines/main.yaml", mode="overwrite",
        content=yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
    )


def test_edit_outline_chapter_updates_fields(temp_root):
    from novelist_core.agents.tools.outline_tools import build_outline_tools

    pid = _make_project(temp_root)
    _save_outline_yaml(pid, [
        {"chapter_num": 1, "title": "旧标题", "summary": "旧概要",
         "key_beats": ["a"], "foreshadowing_to_set": ["旧伏笔"]},
        {"chapter_num": 2, "title": "第二章", "summary": "...", "key_beats": [], "foreshadowing_to_set": []},
    ])

    tools = {t.name: t for t in build_outline_tools("local", None)}
    result = asyncio.run(tools["edit_outline_chapter"].ainvoke({
        "project_id": pid,
        "chapter_num": 1,
        "title": "新标题",
        "summary": "新概要方向",
        "foreshadowing_to_set": ["新伏笔A", "新伏笔B"],
    }))
    assert "新标题" in result and "新伏笔A" in result

    # 第 2 章未受影响
    read2 = asyncio.run(tools["read_outline"].ainvoke(
        {"project_id": pid, "chapter_num": 2}))
    assert "第二章" in read2


def test_append_outline_rejects_overlap(temp_root):
    from novelist_core.agents.tools.outline_tools import build_outline_tools

    pid = _make_project(temp_root)
    _save_outline_yaml(pid, [
        {"chapter_num": i, "title": f"第{i}章", "summary": "...", "key_beats": [], "foreshadowing_to_set": []}
        for i in range(1, 6)  # 已有 1-5 章
    ])

    tools = {t.name: t for t in build_outline_tools("local", None)}
    # from_chapter=3 <= 现有最大 5 → 应被拒(且不调 LLM,llm=None 也能跑)
    result = asyncio.run(tools["append_outline"].ainvoke({
        "project_id": pid, "from_chapter": 3, "count": 5,
    }))
    assert "已被现有大纲覆盖" in result
    assert "from_chapter=6" in result   # 指引正确续写起点


def test_append_outline_requires_existing(temp_root):
    from novelist_core.agents.tools.outline_tools import build_outline_tools

    pid = _make_project(temp_root)  # 没有大纲
    tools = {t.name: t for t in build_outline_tools("local", None)}
    result = asyncio.run(tools["append_outline"].ainvoke({
        "project_id": pid, "from_chapter": 1, "count": 5,
    }))
    assert "尚未生成大纲" in result


# ---- 任务 1:写章摘要 + 台账联动 ----

def test_write_chapter_persists_summary_and_ledger(temp_root, monkeypatch):
    from novelist_core.agents.tools.chapter_tools import build_chapter_tools

    _disable_rag_index(monkeypatch)
    pid = _make_project(temp_root)
    tools = {t.name: t for t in build_chapter_tools("local")}

    async def _run():
        result = await tools["write_chapter"].ainvoke({
            "project_id": pid,
            "chapter_num": 1,
            "title": "开篇",
            "body": "这是一段测试正文,主角登场。" * 20,
            "pov": "陈深野",
            "characters": ["陈深野"],
            "foreshadowing_set": ["陈深野的失眠症"],
            "summary": "陈深野在实验室发现异常信号,牵出童年失忆的线索。",
        })
        await asyncio.sleep(0.05)  # 让 fire-and-forget 的台账重建任务跑完
        return result

    result = asyncio.run(_run())
    assert "已新建第 1 章" in result
    assert "summaries/chapter-001.md" in result

    from novelist_core.services import storage
    summary_text, _, _ = storage.read_archive(pid, "summaries/chapter-001.md")
    assert "陈深野在实验室发现异常信号" in summary_text   # 摘要正文
    assert "失眠症" in summary_text                        # 伏笔元信息头

    # 台账自动重建(文件含三段表格;计数在 rebuild 返回值里,不写入文件)
    ledger, _, _ = storage.read_archive(pid, "archives/foreshadowing.md")
    assert "陈深野的失眠症" in ledger
    assert "待回收" in ledger              # 待回收段落标题
    assert "第 1 章" in ledger             # 埋设章号


def test_write_chapter_without_summary_skips_file(temp_root, monkeypatch):
    from novelist_core.agents.tools.chapter_tools import build_chapter_tools
    from novelist_core.exceptions import NotFoundError

    _disable_rag_index(monkeypatch)
    pid = _make_project(temp_root)
    tools = {t.name: t for t in build_chapter_tools("local")}

    async def _run():
        result = await tools["write_chapter"].ainvoke({
            "project_id": pid, "chapter_num": 1, "title": "无摘要章",
            "body": "正文内容" * 20,
        })
        await asyncio.sleep(0.05)
        return result

    result = asyncio.run(_run())
    assert "未提供" in result   # summary_note 提示未给 summary

    # summaries 文件不应被创建
    with pytest.raises(NotFoundError):
        storage_read_archive(pid, "summaries/chapter-001.md")


def storage_read_archive(pid, path):
    from novelist_core.services import storage
    return storage.read_archive(pid, path)


# ---- 任务 4:多模型路由 ----

def test_get_llm_light_falls_back_when_empty(monkeypatch):
    from novelist_core.agents import factory

    monkeypatch.setenv("AGENT_MODEL_LIGHT", "")
    get_settings.cache_clear()
    factory._llm = None
    factory._llm_light = None
    try:
        main = factory.get_llm()
        light = factory.get_llm_light()
        assert light.model_name == main.model_name   # 空 → 回退主模型
    finally:
        get_settings.cache_clear()
        factory._llm = None
        factory._llm_light = None


def test_get_llm_light_distinct_when_set(monkeypatch):
    from novelist_core.agents import factory

    monkeypatch.setenv("AGENT_MODEL_LIGHT", "some-cheap-model")
    get_settings.cache_clear()
    factory._llm = None
    factory._llm_light = None
    try:
        main = factory.get_llm()
        light = factory.get_llm_light()
        assert light.model_name == "some-cheap-model"
        assert main.model_name != "some-cheap-model"   # 主模型不受影响
    finally:
        get_settings.cache_clear()
        factory._llm = None
        factory._llm_light = None
