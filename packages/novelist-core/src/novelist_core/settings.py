"""
应用配置——通过 pydantic-settings 从 .env 加载。

所有运行时配置集中在 Settings 类，通过 get_settings() 单例访问。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    """全部环境变量集中处。字段名全大写匹配 .env 中的键。"""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # ---- 应用 ----
    APP_ENV: str = "development"
    APP_DEBUG: bool = True
    APP_PORT: int = 8000
    APP_CORS_ORIGINS: str = "http://localhost:3000,http://localhost:5173"

    # ---- Redis（Agent checkpointer；需 Redis 8+ / Redis Stack + DB 0） ----
    REDIS_URL: str = "redis://127.0.0.1:6379/0"

    # ---- 存储 ----
    STORAGE_ROOT: str = "./storage"

    # ---- Agent / LLM ----
    OPENAI_API_KEY: str = ""
    OPENAI_BASE_URL: str = "https://api.deepseek.com"
    AGENT_MODEL_NAME: str = "deepseek-chat"
    # 轻量模型(大纲生成 / 一致性审查等非写作任务用)。留空 → 回退 AGENT_MODEL_NAME,
    # 行为与单模型一致;填入便宜快模型(如 deepseek-chat / glm-flash / haiku)即可省钱。
    AGENT_MODEL_LIGHT: str = ""

    # ---- RAG ----
    # 检索走 sqlite FTS5 + jieba 中文分词(BM25 关键词排序), 纯本地、零服务,
    # 无需 embedding 端点 / Ollama。索引随章节写入自动落进 .novel/rag.sqlite3。

    # ---- 派生属性 ----

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.APP_CORS_ORIGINS.split(",") if o.strip()]

    @property
    def storage_root_path(self) -> Path:
        p = Path(self.STORAGE_ROOT)
        if not p.is_absolute():
            p = (PROJECT_ROOT / p).resolve()
        return p

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """单例访问入口。FastAPI 的 Depends 友好。"""
    return Settings()
