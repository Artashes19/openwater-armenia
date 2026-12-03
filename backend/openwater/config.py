"""Runtime configuration.

Every site-specific value (database URL, data root, model endpoint, rate limit)
comes from the environment so nothing user-specific is baked into application code.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]

load_dotenv(REPO_ROOT / ".env")

# Metric CRS for Armenia (UTM zone 38N). All distance/area maths project into
# this before measuring, so results are in metres and reproducible.
METRIC_CRS = "EPSG:32638"
GEOGRAPHIC_CRS = "EPSG:4326"

# Bounding box of Armenia, used as the fallback region.
ARMENIA_BBOX = (43.4, 38.8, 46.7, 41.4)  # west, south, east, north


class Settings:
    """Process configuration, read once at import time."""

    def __init__(self) -> None:
        self.repo_root = REPO_ROOT

        # Small demo-ready snapshots that ship with the repository.
        self.seed_dir = REPO_ROOT / "data" / "seed"

        # Primary PostgreSQL + PostGIS database URL (falls back to seed_dir if unset).
        self.database_url = os.environ.get("DATABASE_URL", "").strip()

        # Large downloads, intermediates and cluster outputs (WEKA).
        self.data_root = Path(
            os.environ.get("OPENWATER_DATA_ROOT", str(REPO_ROOT / "data"))
        ).expanduser()

        # Provider-neutral LLM_* vars with backwards-compatible DEEPSEEK_* fallback.
        self.deepseek_api_key = (
            os.environ.get("LLM_API_KEY")
            or os.environ.get("DEEPSEEK_API_KEY", "")
        ).strip()
        self.deepseek_base_url = (
            os.environ.get("LLM_BASE_URL")
            or os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
        ).rstrip("/")
        self.deepseek_model = (
            os.environ.get("LLM_MODEL")
            or os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
        ).strip()

        order = (
            os.environ.get("LLM_PROVIDER_ORDER")
            or os.environ.get("DEEPSEEK_PROVIDER_ORDER", "")
        ).strip()
        self.deepseek_provider_order = [p.strip() for p in order.split(",") if p.strip()]

        self.agent_max_tool_rounds = int(os.environ.get("OPENWATER_MAX_TOOL_ROUNDS", "9"))
        self.agent_answer_repair_rounds = int(
            os.environ.get("OPENWATER_ANSWER_REPAIR_ROUNDS", "2")
        )
        self.agent_timeout_seconds = float(os.environ.get("OPENWATER_AGENT_TIMEOUT", "120"))
        self.ask_rate_limit_per_min = int(
            os.environ.get("OPENWATER_ASK_RATE_LIMIT_PER_MIN", "20")
        )

    @property
    def raw_dir(self) -> Path:
        return self.data_root / "raw"

    @property
    def work_dir(self) -> Path:
        return self.data_root / "work"

    @property
    def outputs_dir(self) -> Path:
        return self.data_root / "outputs"

    @property
    def agent_configured(self) -> bool:
        return bool(self.deepseek_api_key)

    @property
    def postgis_enabled(self) -> bool:
        return bool(self.database_url)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
