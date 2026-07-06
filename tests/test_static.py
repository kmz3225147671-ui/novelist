"""静态门禁测试：无外部服务依赖，CI 自动运行。

覆盖：
- 三包可导入
- toolspec 命令清单含 config 入口
- delete_project 不作为工具/命令暴露，但仍在 safety 禁止清单中
- skills manifest 声明 self_configured=False
- settings embedding 回退逻辑

这些断言不连 Redis/Ollama/LLM，可在任何干净环境运行。
用 pytest 跑（`pytest tests/test_static.py`），也可 `python tests/test_static.py` 直接跑。
"""

from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
from pathlib import Path

# 把仓库根加入 sys.path，便于直接 `python tests/test_static.py` 运行（editable 安装时亦无害）
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import novelist_cli  # noqa: F401,E402
import novelist_core  # noqa: F401,E402
import novelist_skills  # noqa: F401,E402
from novelist_core.runtime.toolspec import command_specs, openai_tool_specs, skills_manifest
from novelist_core.schemas.chapter import ChapterCreate
from novelist_core.schemas.project import ProjectCreate
from novelist_core.services import chapter_service, project_service, storage
from novelist_core.settings import Settings, get_settings


def test_imports() -> None:
    import novelist_core
    import novelist_cli
    import novelist_skills
    assert novelist_core and novelist_cli and novelist_skills


def test_config_commands_exposed() -> None:
    names = [c["name"] for c in command_specs()]
    assert "config_init" in names
    assert "config_show" in names


def test_delete_project_not_exposed() -> None:
    cmd_names = [c["name"] for c in command_specs()]
    tool_names = [t["function"]["name"] for t in openai_tool_specs()]
    assert "delete_project" not in cmd_names
    assert "delete_project" not in tool_names


def test_delete_project_listed_as_forbidden() -> None:
    manifest = skills_manifest("generic")
    assert "delete_project" in manifest["safety"]["forbidden_tools"]


def test_skills_manifest_self_configured_false() -> None:
    manifest = skills_manifest("generic")
    assert manifest["runtime"]["self_configured"] is False
    assert manifest["runtime"]["config_command"] == "novel config init"


def test_lazy_imports_no_heavy_deps() -> None:
    """惰性 import 回归门禁：导入核心入口子模块后，redis /
    langgraph.checkpoint.redis 都不得驻留 sys.modules。

    防止有人把 `from redis...` 又加回顶层——那会让极简默认
    安装（未装 [redis] extras）在 `import novelist_core` 时直接 ImportError。
    checkpointer / redis / lifecycle 均把重依赖移进函数体惰性 import。

    RAG 已改 sqlite3 FTS5 + jieba(默认 deps), 不再有 chromadb, 故不再断言它。

    实现细节：本测试 del + 重新 import 会换掉 novelist_core.settings 模块对象,
    产生新的 get_settings(新 lru_cache)→ 与 services.storage 模块级缓存的
    `_settings = get_settings()` 失同步, 污染后续测试(它们改 get_settings() 单例
    的 STORAGE_ROOT 但 storage 仍读旧实例)。因此用 try/finally 把被替换前的
    sys.modules 快照还原回去, 让后续测试继续用同一套未分裂的模块对象。
    """
    import importlib
    import sys

    heavies = ("redis", "langgraph.checkpoint.redis")

    def _snapshot() -> dict:
        return {
            k: v for k, v in list(sys.modules.items())
            if k == "novelist_core"
            or k.startswith("novelist_core.")
            or k in heavies
            or any(k.startswith(h + ".") for h in heavies)
        }

    def _drop_matching() -> None:
        for m in [k for k in list(sys.modules) if k in _snapshot()]:
            del sys.modules[m]

    saved = _snapshot()
    try:
        _drop_matching()  # 清掉 novelist_core / heavy 子模块, 强制重新 import 触发顶层代码
        importlib.import_module("novelist_core")
        importlib.import_module("novelist_core.runtime.lifecycle")
        importlib.import_module("novelist_core.agents.factory")
        importlib.import_module("novelist_core.agents.tools.rag_tools")
        importlib.import_module("novelist_core.agents.rag.indexer")

        for heavy in heavies:
            assert heavy not in sys.modules, (
                f"惰性 import 回归：{heavy!r} 在导入 novelist_core 后被提前加载——"
                "检查是否有人把它的 import 加回了模块顶层"
            )
    finally:
        # 还原测试前的模块快照, 避免新 import 产生的分裂 get_settings 单例污染后续测试
        _drop_matching()
        sys.modules.update(saved)


def test_doctor_runs_without_crash() -> None:
    """doctor() 在无 Redis/无 embedding 端点的环境也不抛未捕获异常，
    且检查项覆盖 storage / llm-config / redis / rag-store（可选依赖适配）。

    极简默认安装下 redis 应报 FAIL（未装 [redis] extras）而非崩溃；rag-store
    走 stdlib sqlite3 + jieba（默认 deps），始终 OK。这是"低门槛一键安装"能跑通
    doctor 的前提。用临时 STORAGE_ROOT 隔离，避免污染真实 storage/。
    """
    import asyncio
    import tempfile

    from novelist_core.runtime.lifecycle import doctor

    settings = get_settings()
    saved_root = settings.STORAGE_ROOT
    tmp = Path(tempfile.mkdtemp(prefix="novel_doctor_test_"))
    settings.STORAGE_ROOT = str(tmp)
    try:
        checks = asyncio.run(doctor())
    finally:
        settings.STORAGE_ROOT = saved_root
        shutil.rmtree(tmp, ignore_errors=True)

    names = {c.name for c in checks}
    for required in ("storage", "llm-config", "redis", "rag-store"):
        assert required in names, f"doctor 检查项缺失: {required}（实际: {sorted(names)}）"
    # doctor 必须返回完整结果而非中途抛异常；各检查项 ok 由环境决定，此处只断言不崩。
    assert all(isinstance(c.ok, bool) for c in checks), "doctor 检查项 ok 字段非 bool"


def test_rag_bm25_search_finds_indexed_chapter() -> None:
    """BM25/FTS5 检索端到端: index_chapter 后 search_chapters 按关键词命中。

    全程本地 sqlite3 + jieba, 无 Ollama / embedding 端点 / LLM——验证 RAG 层从
    chroma 向量切换到 BM25 关键词检索后, 检索接口仍正常工作。
    """
    import asyncio

    from novelist_core.agents.rag import indexer
    from novelist_core.agents.tools.rag_tools import build_rag_tools
    from novelist_core.schemas.chapter import ChapterCreate
    from novelist_core.services import chapter_service, project_service

    tmp, saved = _with_tmp_storage()
    settings = get_settings()
    settings.STORAGE_ROOT = str(tmp)
    try:
        project = asyncio.run(project_service.create_project(
            ProjectCreate(name="检索测试", genre="科幻", target_words=10000, chapter_target_words=2000),
        ))
        # 落一章正文(经 chapter_service, 不触发 RAG——手动 index)
        asyncio.run(chapter_service.create_chapter(
            project,
            ChapterCreate(
                chapter_num=1, title="第一章 冷库",
                body="陈深野推开冷库的铁门, 白雾里站着苏黎。父亲失踪那夜, 也是这样的雾。",
            ),
        ))
        # 手动建索引(绕过 write_chapter 工具的 fire-and-forget, 确保 await 完成)
        asyncio.run(indexer.index_chapter(
            "local", project.id, 1, "第一章 冷库",
            "陈深野推开冷库的铁门, 白雾里站着苏黎。父亲失踪那夜, 也是这样的雾。",
            "陈深野",
        ))

        tools = {t.name: t for t in build_rag_tools("local")}
        # 命中: 专有名词"苏黎"
        out = asyncio.run(tools["search_chapters"].ainvoke({
            "project_id": project.id, "query": "苏黎", "top_k": 3,
        }))
        assert "命中 1 段" in out, f"应命中 1 段, 实际:\n{out}"
        assert "苏黎" in out
        # 命中: "父亲失踪"
        out2 = asyncio.run(tools["search_chapters"].ainvoke({
            "project_id": project.id, "query": "父亲失踪", "top_k": 3,
        }))
        assert "命中 1 段" in out2, f"应命中 1 段, 实际:\n{out2}"
        # 不命中: 索引里没有的词
        out3 = asyncio.run(tools["search_chapters"].ainvoke({
            "project_id": project.id, "query": "外星飞船量子跃迁", "top_k": 3,
        }))
        assert "没有找到" in out3, f"无匹配词应返回空, 实际:\n{out3}"
    finally:
        settings.STORAGE_ROOT = saved
        shutil.rmtree(tmp, ignore_errors=True)


# ---- 项目导入/导出往返测试（纯文件 zip，无外部服务依赖） ----


def _export_import_setup(tmp: Path):
    """在临时 STORAGE_ROOT 下建一个含 2 章的项目，返回 (project, zip_path)。"""
    import asyncio as _asyncio
    import tempfile as _tempfile

    from novelist_core.schemas.chapter import ChapterCreate
    from novelist_core.services import chapter_service, project_service, storage

    project = _asyncio.run(project_service.create_project(
        ProjectCreate(name="导出测试", genre="科幻", target_words=10000, chapter_target_words=2000),
    ))
    _asyncio.run(chapter_service.create_chapter(
        project, ChapterCreate(chapter_num=1, title="第一章 雨夜", body="雨夜的正文内容测试。"),
    ))
    _asyncio.run(chapter_service.create_chapter(
        project, ChapterCreate(chapter_num=2, title="第二章 黎明", body="黎明的正文内容测试。"),
    ))
    zip_path = Path(_tempfile.mkdtemp()) / "book.zip"
    _asyncio.run(project_service.export_project(project.id, out_path=zip_path))
    return project, zip_path


def _with_tmp_storage():
    """返回 (tmp_path, saved_root)；调用方 finally 里还原 settings.STORAGE_ROOT。"""
    settings = get_settings()
    return Path(tempfile.mkdtemp(prefix="novel_exp_test_")), settings.STORAGE_ROOT


def test_export_import_roundtrip() -> None:
    """导出→换新 STORAGE_ROOT→导入(无冲突)→id 不变、章节/frontmatter/storage_path 完整。"""
    import asyncio

    from novelist_core.services import chapter_service, project_service, storage

    tmp1, saved = _with_tmp_storage()
    settings = get_settings()
    settings.STORAGE_ROOT = str(tmp1)
    try:
        project, zip_path = _export_import_setup(tmp1)

        # 换到全新 STORAGE_ROOT（模拟换机，原 ID 不存在 → 无冲突）
        tmp2 = Path(tempfile.mkdtemp(prefix="novel_imp_test_"))
        settings.STORAGE_ROOT = str(tmp2)
        result = asyncio.run(project_service.import_project(zip_path, new_id=False))

        # id 保持
        assert result.project.id == project.id, "导入应保留源 project_id"
        # storage_path 重写为新机路径
        assert str(tmp1) not in result.project.storage_path, "storage_path 不应含旧机路径"
        assert str(tmp2) in result.project.storage_path, "storage_path 应指向新机"
        # 章节正文 + frontmatter 完整
        chapters = asyncio.run(chapter_service.list_chapters(result.project.id))
        assert len(chapters) == 2, f"应导入 2 章, 实际 {len(chapters)}"
        _, body1 = asyncio.run(chapter_service.read_chapter_with_body(result.project, 1))
        assert "雨夜的正文" in body1, "第一章正文应完整保留"
    finally:
        settings.STORAGE_ROOT = saved
        shutil.rmtree(tmp1, ignore_errors=True)


def test_import_conflict_rejects_then_new_id() -> None:
    """同 root 已有该 ID：默认 ConflictError；--new-id 成功且 ID 不同，两项目共存。"""
    import asyncio

    from novelist_core.exceptions import ConflictError
    from novelist_core.services import project_service

    tmp, saved = _with_tmp_storage()
    settings = get_settings()
    settings.STORAGE_ROOT = str(tmp)
    try:
        project, zip_path = _export_import_setup(tmp)

        # 同 root 同 ID 导入 → 冲突拒绝
        try:
            asyncio.run(project_service.import_project(zip_path, new_id=False))
            assert False, "ID 冲突应抛 ConflictError"
        except ConflictError:
            pass  # 预期

        # --new-id → 新 ID 副本
        result = asyncio.run(project_service.import_project(zip_path, new_id=True))
        assert result.new_id_assigned, "new_id 应标记为已分配新 ID"
        assert result.project.id != project.id, "新副本 ID 应不同于源 ID"
        # 两项目共存
        all_projects = asyncio.run(project_service.list_all_projects())
        ids = [p.id for p in all_projects]
        assert project.id in ids and result.project.id in ids, "源项目与新副本应共存"
    finally:
        settings.STORAGE_ROOT = saved
        shutil.rmtree(tmp, ignore_errors=True)


def test_import_rewrites_storage_path() -> None:
    """导入后 storage_path 永远是新机绝对路径（即使不换 ID）。"""
    import asyncio

    from novelist_core.services import project_service

    tmp1, saved = _with_tmp_storage()
    settings = get_settings()
    settings.STORAGE_ROOT = str(tmp1)
    try:
        project, zip_path = _export_import_setup(tmp1)
        # meta.yaml 里记录的 storage_path 是 tmp1 下的路径
        meta_before = storage.read_project_meta(project.id)
        assert str(tmp1) in meta_before.get("storage_path", "")

        tmp2 = Path(tempfile.mkdtemp(prefix="novel_sp_test_"))
        settings.STORAGE_ROOT = str(tmp2)
        result = asyncio.run(project_service.import_project(zip_path, new_id=False))
        meta_after = storage.read_project_meta(result.project.id)
        assert str(tmp2) in meta_after["storage_path"], "导入后 storage_path 应指向新机"
        assert str(tmp1) not in meta_after["storage_path"], "不应残留旧机路径"
    finally:
        settings.STORAGE_ROOT = saved
        shutil.rmtree(tmp1, ignore_errors=True)


def test_export_excludes_rag_index() -> None:
    """导出 zip 不含派生检索索引 rag.sqlite3（可从章节/档案文本重建, 不打包）。"""
    import asyncio

    from novelist_core.services import project_service, storage

    tmp, saved = _with_tmp_storage()
    settings = get_settings()
    settings.STORAGE_ROOT = str(tmp)
    try:
        project, _ = _export_import_setup(tmp)
        # 项目下造一个 rag.sqlite3 占位（模拟已索引过的项目）
        (storage.project_root(project.id) / "rag.sqlite3").write_bytes(b"\x00\x01")

        import tempfile
        zip_path = Path(tempfile.mkdtemp()) / "out.zip"
        asyncio.run(project_service.export_project(project.id, out_path=zip_path))
        assert storage.zip_has_rag_index(zip_path) is False, "导出应排除 rag.sqlite3 派生索引"
    finally:
        settings.STORAGE_ROOT = saved
        shutil.rmtree(tmp, ignore_errors=True)


def test_import_rejects_zip_slip() -> None:
    """zip 含 ../ 越界条目 → ValidationError，且不写目标 root 之外。"""
    import asyncio
    import tempfile
    import zipfile

    from novelist_core.exceptions import ValidationError
    from novelist_core.services import project_service, storage

    tmp, saved = _with_tmp_storage()
    settings = get_settings()
    settings.STORAGE_ROOT = str(tmp)
    try:
        evil_zip = Path(tempfile.mkdtemp()) / "evil.zip"
        with zipfile.ZipFile(evil_zip, "w") as zf:
            zf.writestr("manifest.json", '{"format":"novelist-project","version":1,"project_id":"src-evil","name":"x"}')
            zf.writestr("../evil.txt", "pwned")
            zf.writestr("chapters/001-x.md", "---\nchapter: 1\ntitle: x\n---\n\nbody\n")
        try:
            asyncio.run(project_service.import_project(evil_zip, new_id=False))
            assert False, "zip-slip 应抛 ValidationError"
        except ValidationError:
            pass
        # 确认越界文件未落到 root 之外
        assert not (tmp.parent / "evil.txt").exists(), "evil.txt 不应落 root 之外"
    finally:
        settings.STORAGE_ROOT = saved
        shutil.rmtree(tmp, ignore_errors=True)


def test_filesystem_metadata_roundtrip() -> None:
    """文件系统元数据往返：create_project→meta.yaml 落盘→list_projects 含它
    →create_chapter→list_chapters→read_chapter_with_body→archive→list 不含。

    全程只碰文件系统（STORAGE_ROOT 临时指向 tmp 目录），不连 Redis/Ollama/LLM，
    无需 MySQL。storage._settings 与 get_settings() 是同一个单例，改其
    STORAGE_ROOT 后 storage_root_path 属性即时生效，finally 里还原。
    """
    tmp = Path(tempfile.mkdtemp(prefix="novel_fs_test_"))
    settings = get_settings()
    saved_root = settings.STORAGE_ROOT
    settings.STORAGE_ROOT = str(tmp)
    try:
        # ---- create project → meta.yaml 落盘 ----
        project = asyncio.run(project_service.create_project(
            ProjectCreate(name="往返测试小说", genre="科幻",
                          target_words=120000, chapter_target_words=3000),
        ))
        meta_path = storage.project_root(project.id) / "meta.yaml"
        assert meta_path.exists(), "meta.yaml 应已落盘"
        assert meta_path.parent.name == ".novel"

        # ---- list_projects 包含它，且全 active ----
        listed = asyncio.run(project_service.list_projects())
        ids = [p.id for p in listed]
        assert project.id in ids, f"新建项目 {project.id} 不在列表 {ids}"
        assert all(p.status == "active" for p in listed)

        # ---- create chapter → frontmatter 落盘 ----
        ch = asyncio.run(chapter_service.create_chapter(
            project,
            ChapterCreate(chapter_num=1, title="第一章 雨夜",
                          body="这是第一章正文，足够长的测试内容。"),
        ))
        assert ch.chapter_num == 1
        assert ch.id == f"{project.id}#1"
        assert ch.title == "第一章 雨夜"

        # ---- list_chapters ----
        chs = asyncio.run(chapter_service.list_chapters(project.id))
        assert len(chs) == 1 and chs[0].chapter_num == 1

        # ---- read_chapter_with_body（正文从 frontmatter 之后读出）----
        chap, body = asyncio.run(chapter_service.read_chapter_with_body(project, 1))
        assert "第一章正文" in body
        assert chap.title == "第一章 雨夜"

        # ---- archive → active 列表不再含它，但 list_all_projects 仍含 ----
        asyncio.run(project_service.archive_project(project))
        active = asyncio.run(project_service.list_projects())
        assert project.id not in [p.id for p in active], "归档项目不应在 active 列表"
        all_projects = asyncio.run(project_service.list_all_projects())
        archived = [p for p in all_projects if p.id == project.id]
        assert len(archived) == 1 and archived[0].status == "archived"

        # ---- 文件未被物理删除（软归档）----
        assert meta_path.exists(), "软归档不应删除 meta.yaml"
        assert storage.project_root(project.id).exists()
    finally:
        settings.STORAGE_ROOT = saved_root
        shutil.rmtree(tmp, ignore_errors=True)


def _run_all() -> None:
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"  ok  {name}")


if __name__ == "__main__":
    _run_all()
    print("ALL STATIC TESTS PASSED")
