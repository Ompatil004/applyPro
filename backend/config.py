from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("AUTOAPPLY_DATA_DIR", str(ROOT_DIR / "data")))
RESUMES_DIR = DATA_DIR / "resumes"
TAILORED_DIR = DATA_DIR / "tailored_resumes"
SCREENSHOTS_DIR = DATA_DIR / "screenshots"
BROWSER_PROFILE_DIR = DATA_DIR / "browser_profile"
DB_PATH = DATA_DIR / "autoapply.db"
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
FRONTEND_DIST_DIR = ROOT_DIR / "frontend" / "dist"


def is_cloud_mode() -> bool:
    """Return True when deployed to a cloud/container environment without a desktop display."""
    flag = os.environ.get("AUTOAPPLY_CLOUD_MODE", "").strip().lower()
    if flag in {"1", "true", "yes"}:
        return True
    if flag in {"0", "false", "no"}:
        return False
    return sys.platform != "win32" and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY")


def ensure_directories() -> None:
    """Create all runtime storage directories if they do not exist."""
    for directory in (
        DATA_DIR,
        RESUMES_DIR,
        TAILORED_DIR,
        SCREENSHOTS_DIR,
        BROWSER_PROFILE_DIR,
    ):
        directory.mkdir(parents=True, exist_ok=True)
