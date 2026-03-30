from __future__ import annotations

import os

import uvicorn


def _env_flag(name: str, default: bool = False) -> bool:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    return raw_value.strip().lower() in {"1", "true", "yes", "on"}


def main() -> None:
    host = os.getenv("ANALYSIS_PLATFORM_HOST", "127.0.0.1")
    port = int(os.getenv("ANALYSIS_PLATFORM_PORT", "8000"))
    reload_enabled = _env_flag("ANALYSIS_PLATFORM_RELOAD", default=False)
    uvicorn.run(
        "analysis_platform.app.main:app",
        host=host,
        port=port,
        reload=reload_enabled,
    )


if __name__ == "__main__":
    main()
