"""The symbol list: SYMBOLS env var (comma-separated) if set, else pipeline/symbols.txt."""
import os
from pathlib import Path

SYMBOLS_FILE = Path(__file__).with_name("symbols.txt")


def get_symbols() -> list[str]:
    raw = os.getenv("SYMBOLS", "")
    from_env = [s.strip() for s in raw.split(",") if s.strip()]
    if from_env:
        return from_env
    lines = (line.split("#", 1)[0].strip() for line in SYMBOLS_FILE.read_text().splitlines())
    return [line for line in lines if line]
