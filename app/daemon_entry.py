"""Silent Windows daemon entrypoint for pythonw.exe (safe stdout/stderr handling)."""

from __future__ import annotations

import sys
from pathlib import Path

import uvicorn


def main() -> None:
    base_dir = Path(__file__).resolve().parent.parent
    logs_dir = base_dir / "data" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    # pythonw.exe sets sys.stdout and sys.stderr to None on Windows, which crashes uvicorn logging
    if sys.stdout is None:
        sys.stdout = (logs_dir / "service_out.log").open("a", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = (logs_dir / "service_err.log").open("a", encoding="utf-8", buffering=1)

    uvicorn.run("app.main:app", host="127.0.0.1", port=8765, log_level="info")


if __name__ == "__main__":
    main()
