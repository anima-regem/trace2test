"""Environment-driven configuration with sane localhost defaults."""

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def env(key: str, default: str = "") -> str:
    return os.environ.get(key, default)


# SigNoz
SIGNOZ_URL = env("SIGNOZ_URL", "http://localhost:8080")
SIGNOZ_MCP_URL = env("SIGNOZ_MCP_URL", "http://localhost:8000/mcp")
SIGNOZ_EMAIL = env("SIGNOZ_EMAIL", "admin@trace2test.local")
SIGNOZ_PASSWORD = env("SIGNOZ_PASSWORD", "Trace2Test!demo1")

# Telemetry
OTLP_ENDPOINT = env("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4318")

# Services
AGENT_URL = env("AGENT_URL", "http://localhost:8100")
PAYMENTS_URL = env("PAYMENTS_URL", "http://localhost:8101")
CRM_URL = env("CRM_URL", "http://localhost:8102")
AGENT_REPLAY_URL = env("AGENT_REPLAY_URL", "http://localhost:8110")
CONTROL_PLANE_URL = env("CONTROL_PLANE_URL", "http://localhost:8787")
SIMULATOR_URL = env("SIMULATOR_URL", "http://localhost:8788")

# Paths
CASES_DIR = Path(env("T2T_CASES_DIR", str(REPO_ROOT / "cases")))
FIXTURES_DIR = Path(env("T2T_FIXTURES_DIR", str(REPO_ROOT / "fixtures")))
PROMPTS_DIR = Path(env("T2T_PROMPTS_DIR", str(REPO_ROOT / "prompts")))
DATA_DIR = Path(env("T2T_DATA_DIR", str(REPO_ROOT / "data")))
DB_PATH = Path(env("T2T_DB_PATH", str(DATA_DIR / "trace2test.db")))

# OpenAI
OPENAI_MODEL = env("OPENAI_MODEL", "gpt-4o-mini")
