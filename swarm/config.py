"""Settings from the environment, with a git-ignored .env as a fallback."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"


def load_env(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip("\"'")
        if value:
            os.environ.setdefault(key.strip(), value)


def db_path() -> str:
    return os.environ.get("SWARM_DB", str(ROOT / "data" / "swarm.db"))


def number(name: str) -> float | None:
    raw = os.environ.get(name, "").strip()
    return float(raw) if raw else None
