import os
from functools import lru_cache

from dotenv import load_dotenv


load_dotenv()


class Settings:
    def __init__(self) -> None:
        self.app_name = os.getenv("APP_NAME", "AI Stock Lab")
        self.host = os.getenv("APP_HOST", "127.0.0.1")
        self.port = int(os.getenv("APP_PORT", "8000"))
        self.database_url = os.getenv("DATABASE_URL", "sqlite:///./data/app.db")
        self.deepseek_api_key = os.getenv("DEEPSEEK_API_KEY", "")
        self.deepseek_base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
        self.deepseek_model = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-pro")
        self.request_timeout_seconds = int(os.getenv("REQUEST_TIMEOUT_SECONDS", "90"))
        # 全进程「送 AI + 落库」线程池上限（单条分析与所有批量任务共用）。
        self.max_concurrent_analysis = max(1, int(os.getenv("MAX_CONCURRENT_ANALYSIS", "5")))
        # 可同时跑的 `_run_batch` 个数（与上面独立，避免多批量时 AI 并发乘积膨胀）。
        self.max_concurrent_batch_workers = max(1, int(os.getenv("MAX_CONCURRENT_BATCH_WORKERS", "2")))
        # 批量分析上限：默认不限制；仅测试/CI 在 .env 设 MAX_BATCH_ANALYZE_STOCKS（说明见 .env.example）
        raw_cap = os.getenv("MAX_BATCH_ANALYZE_STOCKS")
        if raw_cap is None or str(raw_cap).strip() == "":
            self.max_batch_analyze_stocks = None
        else:
            n = int(str(raw_cap).strip())
            self.max_batch_analyze_stocks = None if n <= 0 else n


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
