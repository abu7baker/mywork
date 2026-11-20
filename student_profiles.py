# -*- coding: utf-8 -*-
"""Canonical persistent Chrome profile paths shared by student workflows."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.request import urlopen


STUDENT_PROFILES_ROOT = Path(__file__).resolve().parent / "chrome_profiles_teams"
PROFILE_LOCK_NAMES = ("SingletonLock", "SingletonCookie", "SingletonSocket")


def profile_path_for_id(student_id: Any) -> Path:
    academic_id = str(student_id or "").strip()
    safe_id = re.sub(r"[^\w\-]+", "_", academic_id, flags=re.UNICODE) or "unknown"
    return STUDENT_PROFILES_ROOT / safe_id


def edge_profile_path_for_id(student_id: Any) -> Path:
    """Return a separate persistent profile path for the Edge fallback browser."""
    return STUDENT_PROFILES_ROOT / "_edge" / profile_path_for_id(student_id).name


def student_profile_path(student: Any) -> Path:
    """Return the shared path for a student, keyed by academic ID when available."""
    academic_id = str(
        student.get("الرقم الجامعي", "")
        or student.get("الرقم الاكاديمي", "")
        or student.get("رقم الهوية", "")
        or ""
    ).strip()
    return profile_path_for_id(academic_id)


def ensure_student_profile_dir(student: Any) -> Path:
    profile = student_profile_path(student)
    profile.mkdir(parents=True, exist_ok=True)
    return profile


def student_edge_profile_path(student: Any) -> Path:
    academic_id = str(
        student.get("الرقم الجامعي", "")
        or student.get("الرقم الاكاديمي", "")
        or student.get("رقم الهوية", "")
        or ""
    ).strip()
    return edge_profile_path_for_id(academic_id)


def profile_is_active(profile: Path) -> bool:
    """Return True when Chrome lock markers indicate this profile is currently open."""
    profile = Path(profile)
    for root in (profile, profile / "Default"):
        if any((root / name).exists() for name in PROFILE_LOCK_NAMES):
            return True
    return False


def profile_debugger_address(profile: Path) -> str | None:
    """Return a verified loopback DevTools address for an active Chrome profile."""
    port_file = Path(profile) / "DevToolsActivePort"
    try:
        port = int(port_file.read_text(encoding="utf-8").splitlines()[0].strip())
        if not 1 <= port <= 65535:
            return None
        with urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.5) as response:
            if response.status == 200:
                return f"127.0.0.1:{port}"
    except (OSError, ValueError, IndexError):
        return None
    return None