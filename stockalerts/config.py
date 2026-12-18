import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Load KEY=VALUE lines from .env into the environment (without overriding)."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_config(path: str | None = None) -> dict:
    load_dotenv()
    cfg_path = Path(path or os.environ.get("STOCK_ALERTS_CONFIG", ROOT / "config.yaml"))
    with open(cfg_path) as f:
        cfg = yaml.safe_load(f)
    extra = os.environ.get("WATCHLIST")
    if extra:
        cfg["watchlist"] = [t.strip().upper() for t in extra.split(",") if t.strip()]
    return cfg


def env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name, default)
    return value if value not in ("", None) else default
