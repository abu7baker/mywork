# -*- coding: utf-8 -*-
"""
=============================================================================
مشروع: أتمتة جداول منصة جامعة جازان وتوزيع الطلاب أسبوعياً (Jazan Schedule Bot)
المهندس: Software Automation Engineer
الملفات المدخلة:
  - ابوبكر.xlsx (بيانات الطلاب والشعب وكلمات المرور)
  - نموذج عمل اسبوعي.xlsx (هيكل وشيتات التصدير المستهدفة)
الملف المخرج:
  - التحضير_الاسبوعي_النهائي.xlsx (ملف مقسم حسب الأيام بأعمدة مطابقة 100%)
=============================================================================
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import subprocess
import time
import tempfile
import logging
import traceback
import socket
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

# ضمان عمل الـ stdout و الـ stderr مع الحروف العربية بدون أخطاء ترميز على أنظمة ويندوز
if sys.platform.startswith("win"):
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import pandas as pd
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import (
    TimeoutException,
    NoSuchElementException,
    WebDriverException,
    ElementClickInterceptedException,
    StaleElementReferenceException,
)
try:
    from webdriver_manager.chrome import ChromeDriverManager
except ImportError:
    ChromeDriverManager = None


# =============================================================================
# 1. الإعدادات والمسارات (CONFIGURATION & PATHS)
# =============================================================================
BASE_DIR = Path(__file__).resolve().parent
STUDENTS_FILE = BASE_DIR / "ابوبكر.xlsx"
TEMPLATE_FILE = BASE_DIR / "نموذج عمل اسبوعي.xlsx"
OUTPUT_FILE = BASE_DIR / "التحضير_الاسبوعي_النهائي.xlsx"

LOGIN_URL = "https://platform.jazanu.edu.sa/login"
SCHEDULE_URL = "https://platform.jazanu.edu.sa/platform/study_schedule"


def platform_dns_error() -> str:
    """Return a clear diagnostic when the configured resolver cannot find the platform host."""
    host = urlparse(LOGIN_URL).hostname
    try:
        socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        return f"تعذر حل اسم خادم المنصة عبر DNS ({exc})"
    return ""

# هل تريد تشغيل المتصفح في الخلفية بدون واجهة؟ (True = في الخلفية بهدوء وسرعة، False = إظهار نافذة المتصفح)
HEADLESS_MODE = True

# مهلة الانتظار للعناصر بالثواني
DEFAULT_TIMEOUT = 20
PAGE_SETTLE_DELAY = 2

# أولوية وسيلة تسجيل الدخول:
# "البريد الإلكتروني" أو "رقم الهوية"
LOGIN_CREDENTIAL_TYPE = "البريد الإلكتروني"

# مجلد حفظ لقطات الشاشة وملفات الـ HTML عند حدوث خطأ للتصحيح
DEBUG_DIR = BASE_DIR / "debug_logs"
DEBUG_DIR.mkdir(exist_ok=True)


# =============================================================================
# 2. محددات عناصر الويب (SELECTORS DICTIONARY)
# === عدّل الـ XPATH أو ID هنا إذا تغيرت عناصر الصفحة في المنصة ===
# =============================================================================
SELECTORS = {
    # -------------------------------------------------------------------------
    # عناصر صفحة تسجيل الدخول (Login Page)
    # ملاحظة: تم فحص وتأكيد هذه المعرفات من كود الـ HTML الحقيقي للمنصة
    # -------------------------------------------------------------------------
    # [محدد 1]: زر التبديل إلى الدخول بالهوية / البريد الإلكتروني (Radio Button)
    "login_type_id": (By.ID, "login_id"),  # TODO: UPDATE ID/XPATH HERE إن تغير

    # [محدد 2]: حقل إدخال البريد الإلكتروني أو رقم الهوية
    "login_username": (By.ID, "national_id"),  # TODO: UPDATE ID/XPATH HERE إن تغير

    # [محدد 3]: حقل إدخال كلمة المرور
    "login_password": (By.ID, "password"),  # TODO: UPDATE ID/XPATH HERE إن تغير

    # [محدد 4]: زر تسجيل الدخول (Submit)
    "login_submit_btn": (By.XPATH, "//button[@type='submit']"),  # TODO: UPDATE XPATH HERE إن تغير

    # -------------------------------------------------------------------------
    # عناصر ما بعد تسجيل الدخول (Post-Login & Navigation)
    # -------------------------------------------------------------------------
    # [محدد 5]: عنصر يؤكد نجاح تسجيل الدخول (زر خروج، أو اسم الطالب، أو لوحة التحكم)
    "login_success_check": (
        By.XPATH,
        "//a[contains(@href, 'logout') or contains(@href, 'signout') or "
        "contains(., 'تسجيل الخروج') or contains(., 'خروج') or "
        "contains(., 'حسابي') or contains(., 'لوحة التحكم')]"
    ),  # TODO: UPDATE XPATH HERE إن لزم

    # [محدد 6]: رابط أو زر الانتقال إلى صفحة الجدول الدراسي من القائمة الجانبية أو الرئيسية
    # إن كانت الصفحة الرئيسية تفتح مباشرة على الجدول، اترك هذا السطر كما هو وسيتجاوزه السكربت تلقائياً
    "schedule_nav_link": (
        By.XPATH,
        "//a[contains(@href, 'schedule') or contains(@href, 'timetable') or "
        "contains(., 'الجدول الدراسي') or contains(., 'جدولي') or contains(., 'الجدول')]"
    ),  # TODO: UPDATE XPATH HERE إن لزم

    # -------------------------------------------------------------------------
    # عناصر استخراج الجدول الدراسي (Schedule Extraction)
    # -------------------------------------------------------------------------
    # [محدد 7]: صفوف جدول المحاضرات (Table Rows)
    "schedule_rows": (
        By.XPATH,
        "//table[contains(@class, 'table') or contains(@id, 'schedule') or contains(@class, 'schedule')]//tbody/tr | "
        "//table//tbody/tr"
    ),  # TODO: UPDATE XPATH HERE إن لزم لتحديد جدول المحاضرات بدقة

    # [محدد 8]: عمود "اليوم" داخل كل صف في الجدول (مثلاً العمود الأول ./td[1])
    "cell_day": (By.XPATH, "./td[1]"),  # TODO: UPDATE XPATH HERE (رقم عمود اليوم)

    # [محدد 9]: عمود "اسم المادة" داخل كل صف (مثلاً العمود الثاني ./td[2])
    "cell_subject": (By.XPATH, "./td[2]"),  # TODO: UPDATE XPATH HERE (رقم عمود اسم المادة)

    # [محدد 10]: عمود "الوقت" داخل كل صف (مثلاً العمود الثالث ./td[3])
    "cell_time": (By.XPATH, "./td[3]"),  # TODO: UPDATE XPATH HERE (رقم عمود وقت المحاضرة)

    # -------------------------------------------------------------------------
    # زر تسجيل الخروج (Logout)
    # -------------------------------------------------------------------------
    # [محدد 11]: زر تسجيل الخروج لإنهاء جلسة الطالب والانتقال للتالي
    "logout_btn": (
        By.XPATH,
        "//a[contains(@href, 'logout') or contains(., 'تسجيل الخروج') or contains(., 'خروج')]"
    ),  # TODO: UPDATE XPATH HERE إن لزم
}


# =============================================================================
# 3. معايير الأعمدة والأيام (STANDARDS & COLUMN MAPPING)
# =============================================================================
# الأعمدة الـ 10 النهائية بالترتيب الدقيق المطابق لملف "نموذج عمل اسبوعي.xlsx"
FINAL_COLUMNS = [
    "الاسم",
    "رقم الهوية",
    "رقم التلفون",
    "كلمة المرور",
    "التخصص",
    "الايميل",
    "الرقم الاكاديمي",
    "الشعبة",
    "مادة اليوم",
    "الوقت",
]

# ترتيب الأيام لإنشاء الشيتات
STANDARD_DAYS = ["الاحد", "الاثنين", "الثلاثاء", "الاربعاء", "الخميس"]

# توحيد مسميات الأيام لاختلاف الهمزات واللغات
DAY_ALIASES = {
    # الأحد
    "الاحد": "الاحد",
    "الأحد": "الاحد",
    "sunday": "الاحد",
    "sun": "الاحد",
    # الاثنين
    "الاثنين": "الاثنين",
    "الإثنين": "الاثنين",
    "monday": "الاثنين",
    "mon": "الاثنين",
    # الثلاثاء
    "الثلاثاء": "الثلاثاء",
    "tuesday": "الثلاثاء",
    "tue": "الثلاثاء",
    # الأربعاء
    "الاربعاء": "الاربعاء",
    "الأربعاء": "الاربعاء",
    "wednesday": "الاربعاء",
    "wed": "الاربعاء",
    # الخميس
    "الخميس": "الخميس",
    "thursday": "الخميس",
    "thu": "الخميس",
    # الجمعة والسبت
    "الجمعة": "الجمعة",
    "friday": "الجمعة",
    "السبت": "السبت",
    "saturday": "السبت",
}


# =============================================================================
# 4. إعداد سجل التتبع (LOGGING SETUP)
# =============================================================================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(BASE_DIR / "jazan_automation.log", encoding="utf-8")
    ]
)
logger = logging.getLogger("JazanBot")


# =============================================================================
# 5. قراءة ومعالجة بيانات ملف ابوبكر.xlsx
# =============================================================================
def clean_scalar(val: Any) -> str:
    """تنظيف وتنسيق القيم النصية والأرقام لمنع ظهور .0 أو أخطاء التنسيق."""
    if val is None or pd.isna(val):
        return ""
    # تحويل الأرقام العشرية المقروءة خطأ إلى نصوص صحيحة (مثل 123.0 -> 123)
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val)).strip()
        return str(val).strip()
    if isinstance(val, (int,)):
        return str(val).strip()
    s = str(val).strip()
    if s.endswith(".0") and s[:-2].replace("-", "").isdigit():
        return s[:-2]
    return s


def load_students_from_excel(file_path: Path) -> pd.DataFrame:
    """
    قراءة جميع الشيتات في ملف ابوبكر.xlsx، واكتشاف موضع رأس الجدول ديناميكياً
    مع فلترة الصفوف العلوية والبيانات المكررة أو غير المكتملة.
    """
    file_path = Path(file_path)
    if not file_path.exists():
        raise FileNotFoundError(f"لم يتم العثور على ملف الطلاب: {file_path}")

    logger.info(f"بدء قراءة ملف الطلاب: {file_path.name}")
    excel_file = pd.ExcelFile(file_path)
    frames: List[pd.DataFrame] = []

    for sheet_name in excel_file.sheet_names:
        raw_df = pd.read_excel(file_path, sheet_name=sheet_name, header=None, dtype=object)
        
        # البحث عن الصف الذي يحتوي على ترويسة الجدول
        header_row_idx = None
        for r_idx, row_data in raw_df.iterrows():
            row_vals = [clean_scalar(v) for v in row_data.tolist()]
            if "اسم الطالب" in row_vals and "الشعبة" in row_vals:
                header_row_idx = r_idx
                break
        
        if header_row_idx is None:
            logger.warning(f"تخطي الشيت '{sheet_name}': لم يتم العثور على أعمدة 'اسم الطالب' و 'الشعبة'")
            continue

        # استخراج رأس الأعمدة والبيانات
        headers = [clean_scalar(h) for h in raw_df.iloc[header_row_idx].tolist()]
        data_df = raw_df.iloc[header_row_idx + 1:].copy()
        data_df.columns = headers

        # تنظيف محتوى جميع الخلايا
        for c in data_df.columns:
            data_df[c] = data_df[c].apply(clean_scalar)

        # استبعاد الصفوف الفارغة أو صفوف الترويسة المكررة
        if "اسم الطالب" in data_df.columns:
            data_df = data_df[
                data_df["اسم الطالب"].notna() & 
                (data_df["اسم الطالب"] != "") &
                (data_df["اسم الطالب"] != "اسم الطالب")
            ]

        # استبعاد الصفوف التي تخلو من الشعبة
        if "الشعبة" in data_df.columns:
            data_df = data_df[data_df["الشعبة"] != ""]

        if not data_df.empty:
            data_df["_مصدر_الشيت"] = sheet_name
            frames.append(data_df)
            logger.info(f"تم تحميل {len(data_df)} طالب من الشيت: '{sheet_name}'")

    if not frames:
        raise ValueError("فشلت قراءة أي بيانات صالحة من ملف الطلاب ابوبكر.xlsx")

    combined_df = pd.concat(frames, ignore_index=True)

    # إزالة التكرار إن وُجد نفس الطالب بنفس الشعبة عبر الشيتات
    id_cols = [c for c in ["الرقم الجامعي", "رقم الهوية"] if c in combined_df.columns]
    if id_cols:
        combined_df = combined_df.drop_duplicates(subset=id_cols + ["الشعبة"], keep="first")

    logger.info(f"إجمالي عدد الطلاب الفعلي بعد التنظيف وإزالة التكرار: {len(combined_df)}")
    return combined_df


def pick_sample_representatives(students_df: pd.DataFrame) -> pd.DataFrame:
    """
    استخراج طالب واحد فقط كعينة من كل (شعبة + تخصص) يمتلك بيانات دخول صالحة.
    """
    required_cols = ["الشعبة", "التخصص", "كلمة المرور"]
    for c in required_cols:
        if c not in students_df.columns:
            raise KeyError(f"العمود المطلوب '{c}' غير موجود في ملف الطلاب!")

    normalized = students_df.copy()
    for column in ("الشعبة", "التخصص", "كلمة المرور", "البريد الإلكتروني", "رقم الهوية"):
        if column in normalized.columns:
            normalized[column] = normalized[column].map(clean_scalar)
        else:
            normalized[column] = ""

    valid_students = normalized[
        normalized["كلمة المرور"].ne("")
        & normalized["الشعبة"].ne("")
        & (normalized["البريد الإلكتروني"].ne("") | normalized["رقم الهوية"].ne(""))
    ].copy()

    # أخذ أول طالب من كل مجموعة (شعبة + تخصص)
    reps_df = valid_students.drop_duplicates(subset=["الشعبة", "التخصص"], keep="first").copy()
    reps_df = reps_df.reset_index(drop=True)

    logger.info(f"عدد الممثلين المستخرجين (العينات): {len(reps_df)} يمثلون {reps_df['الشعبة'].nunique()} شعبة مختلفة.")
    return reps_df


# =============================================================================
# 6. إدارة متصفح الويب (SELENIUM DRIVER BUILDER)
# =============================================================================
def _ensure_protocol_block_preferences(profile_root: Path, profile_display_name: str = "") -> None:
    """اكتب تفضيلات كروم: حظر بروتوكول Teams + تسمية البروفايل باسم الطالب."""
    import json

    root = Path(profile_root)
    default_dir = root / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    prefs_file = default_dir / "Preferences"
    data: Dict[str, Any] = {}
    if prefs_file.exists():
        try:
            data = json.loads(prefs_file.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    protocol = data.setdefault("protocol_handler", {})
    excluded = protocol.setdefault("excluded_schemes", {})
    for scheme in ("msteams", "ms-teams", "teams", "msteamspro"):
        excluded[scheme] = True
    allowed = protocol.setdefault("allowed_origin_protocol_pairs", {})
    for origin in (
        "https://teams.microsoft.com",
        "https://teams.live.com",
        "https://teams.microsoft.com,*",
        "https://www.microsoft.com",
    ):
        origin_map = allowed.setdefault(origin, {})
        origin_map["msteams"] = False
        origin_map["ms-teams"] = False

    display = clean_scalar(profile_display_name)
    if display:
        profile_block = data.setdefault("profile", {})
        profile_block["name"] = display
        profile_block["profile_name"] = display
        # تقليل شاشات الترحيب بعد تسمية البروفايل
        data.setdefault("browser", {})["has_seen_welcome_page"] = True
        data.setdefault("distribution", {})["import_bookmarks_dialog_shown"] = True
        data["signin"] = {"allowed": False, "allowed_on_next_startup": False}

    try:
        prefs_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass

    local_state = root / "Local State"
    try:
        local_data: Dict[str, Any] = {}
        if local_state.exists():
            local_data = json.loads(local_state.read_text(encoding="utf-8"))
        ph = local_data.setdefault("protocol_handler", {})
        excl = ph.setdefault("excluded_schemes", {})
        for scheme in ("msteams", "ms-teams", "teams", "msteamspro"):
            excl[scheme] = True
        if display:
            info = local_data.setdefault("profile", {}).setdefault("info_cache", {})
            default_info = info.setdefault("Default", {})
            default_info["name"] = display
            default_info["shortcut_name"] = display
            default_info["user_name"] = display
            default_info["gaia_name"] = display
            default_info["is_using_default_name"] = False
            local_data["profile"]["last_used"] = "Default"
        local_state.write_text(json.dumps(local_data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _apply_driver_timeouts(driver: webdriver.Chrome, fast: bool) -> None:
    """Keep the WebDriver transport timeout longer than page-load timeouts."""
    driver.set_page_load_timeout(12 if fast else 35)
    try:
        driver.set_script_timeout(8 if fast else 20)
    except Exception:
        pass
    try:
        # Login may raise page-load timeout to 45s; transport must expire later.
        driver.command_executor.client_config.timeout = 75 if fast else 90
    except Exception as exc:
        logger.warning(
            "تعذر ضبط مهلة اتصال WebDriver؛ قد تنتهي مهلة الاتصال قبل مهلة تحميل الصفحة "
            f"({exc.__class__.__name__}: {exc})"
        )


def _direct_network_env() -> Dict[str, str]:
    """
    بيئة تشغيل لمتصفح الأتمتة فقط: بدون بروكسي.
    لا توقف VPN على الجهاز — Cursor يبقى على VPN، وChrome يتجاوز البروكسي.
    """
    env = {str(k): str(v) for k, v in os.environ.items() if v is not None}
    drop = {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "FTP_PROXY",
        "SOCKS_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "ftp_proxy",
        "socks_proxy",
    }
    drop_upper = {d.upper() for d in drop}
    for key in list(env):
        if key in drop or key.upper() in drop_upper:
            env.pop(key, None)
    env["NO_PROXY"] = "*"
    env["no_proxy"] = "*"
    return env


def _installed_browser_version(browser: str) -> str:
    """Read the installed browser version from its Windows BLBeacon registry key."""
    registry_path = {
        "chrome": r"Software\Google\Chrome\BLBeacon",
        "edge": r"Software\Microsoft\Edge\BLBeacon",
    }.get(browser.lower())
    if not registry_path or not sys.platform.startswith("win"):
        return ""
    try:
        import winreg
    except ImportError:
        return ""

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for key_path in (registry_path, rf"Software\WOW6432Node\{registry_path}"):
            try:
                with winreg.OpenKey(root, key_path) as key:
                    version, _ = winreg.QueryValueEx(key, "version")
                    if re.fullmatch(r"\d+(?:\.\d+){2,3}", str(version)):
                        return str(version)
            except OSError:
                continue
    return ""


def _driver_version(driver_path: Path) -> str:
    try:
        result = subprocess.run(
            [str(driver_path), "--version"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=4,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    match = re.search(r"\b(\d+\.\d+\.\d+\.\d+)\b", result.stdout + " " + result.stderr)
    return match.group(1) if match else ""


def _compatible_cached_driver(browser: str, browser_version: str) -> Optional[Path]:
    """Find a cached WebDriver matching the installed browser build.

    The project-root copy is always treated as a candidate only after validating that
    its own version matches the browser installed on this device. A stale local
    file like project/chromedriver.exe must never win over a newer matching build.
    """
    executable = "chromedriver.exe" if browser == "chrome" else "msedgedriver.exe"
    cache_name = "chromedriver" if browser == "chrome" else "msedgedriver"
    home = Path(os.path.expanduser("~"))
    cache_roots = [
        home / ".cache" / "selenium" / cache_name / "win64",
        home / ".wdm" / "drivers" / cache_name / "win64",
    ]
    candidates: list[Path] = []
    project_driver = BASE_DIR / executable
    if project_driver.exists():
        candidates.append(project_driver)
    for cache_root in cache_roots:
        if cache_root.is_dir():
            candidates.extend(cache_root.rglob(executable))
    path_driver = shutil.which(executable)
    if path_driver:
        candidates.append(Path(path_driver))

    browser_build = tuple(browser_version.split(".")[:3])
    matching: list[tuple[tuple[int, ...], Path]] = []
    seen: set[str] = set()
    for candidate in candidates:
        candidate = candidate.resolve()
        normalized_path = str(candidate).lower()
        if normalized_path in seen or not candidate.is_file():
            continue
        seen.add(normalized_path)
        version = _driver_version(candidate)
        if not version:
            continue
        if tuple(version.split(".")[:3]) == browser_build:
            matching.append((tuple(int(part) for part in version.split(".")), candidate))
            continue
        logger.warning(
            "تجاهل %s إصدار %s: لا يطابق بناء %s المثبت %s. "
            "سيُستخدم فقط ChromeDriver مطابق لهذا الجهاز.",
            candidate.name,
            version,
            browser,
            browser_version,
        )

    if not matching:
        logger.warning(
            "لم يتم العثور على ChromeDriver مطابق لبناء %s على هذا الجهاز. "
            "سيتم رفض الملف المحلي غير المتوافق وعدم استخدام Edge بصمت.",
            browser_version,
        )

    return max(matching, key=lambda item: item[0])[1] if matching else None


def _driver_download_host_available() -> bool:
    """Bound DNS/connectivity delays before asking Selenium to download a driver."""
    global _driver_download_availability
    checked_at = time.monotonic()
    if _driver_download_availability is not None:
        timestamp, available = _driver_download_availability
        if checked_at - timestamp < 60:
            return available

    for host in ("googlechromelabs.github.io", "storage.googleapis.com"):
        try:
            probe = (
                "import socket; "
                f"socket.create_connection(({host!r}, 443), timeout=0.8).close()"
            )
            subprocess.run(
                [sys.executable, "-c", probe],
                capture_output=True,
                timeout=1.5,
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning(
                f"تعذّر الوصول إلى مصدر ChromeDriver {host}: {exc.__class__.__name__}: {exc}"
            )
            _driver_download_availability = (checked_at, False)
            return False
    _driver_download_availability = (checked_at, True)
    return True


_driver_download_availability: Optional[tuple[float, bool]] = None


def init_chrome_driver(
    headless: bool = HEADLESS_MODE,
    fast: bool = False,
    user_data_dir: Optional[str | Path] = None,
    debugger_address: Optional[str] = None,
    block_av: bool = False,
    disable_images: Optional[bool] = None,
    profile_display_name: str = "",
    detach: bool = False,
    allow_edge_fallback: bool = False,
) -> webdriver.Chrome:
    """Initialize Google Chrome; Edge fallback is available only when explicitly requested."""
    chrome_version = _installed_browser_version("chrome")
    driver_binary = (
        _compatible_cached_driver("chrome", chrome_version)
        if chrome_version
        else None
    )
    if chrome_version and driver_binary is None:
        logger.warning(
            f"لا يوجد ChromeDriver محلي يطابق Chrome {chrome_version}؛ "
            "ستتم محاولة إدارته عبر Selenium Manager."
        )

    if debugger_address:
        options = Options()
        options.add_experimental_option("debuggerAddress", debugger_address)
        direct_env = _direct_network_env()
        if not driver_binary and not _driver_download_host_available():
            raise RuntimeError(
                f"لا يوجد ChromeDriver محلي متوافق مع Chrome {chrome_version or 'المثبت'} "
                "والاتصال بمصادر التنزيل غير متاح."
            )
        try:
            service = Service(str(driver_binary), env=direct_env) if driver_binary else Service(env=direct_env)
            driver = webdriver.Chrome(service=service, options=options)
            try:
                driver.set_window_size(1440, 900)
                _apply_driver_timeouts(driver, fast)
            except Exception:
                pass
            return driver
        except Exception as exc:
            raise RuntimeError(f"تعذر الاتصال بمتصفح Chrome المفتوح: {exc}") from exc

    options = Options()
    prefs: Dict[str, Any] = {}
    if disable_images is None:
        disable_images = fast or headless
    if fast:
        options.page_load_strategy = "eager"
    if disable_images:
        options.add_argument("--blink-settings=imagesEnabled=false")
        options.add_argument("--disable-remote-fonts")
        options.add_argument("--disable-component-update")
        options.add_argument("--disable-background-networking")
        options.add_argument("--disable-sync")
        prefs["profile.managed_default_content_settings.images"] = 2
        prefs["profile.default_content_setting_values.media_stream"] = 2
    if block_av:
        # رفض المايك/الكاميرا افتراضياً — لا نطلب صلاحيات ولا نفعّل A/V
        prefs["profile.default_content_setting_values.media_stream_mic"] = 2
        prefs["profile.default_content_setting_values.media_stream_camera"] = 2
        prefs["profile.default_content_setting_values.notifications"] = 2
    # منع نافذة «Open Microsoft Teams?» — إلغاء دائم عبر حظر بروتوكول التطبيق
    prefs["protocol_handler.excluded_schemes"] = {
        "msteams": True,
        "ms-teams": True,
        "teams": True,
        "msteamspro": True,
    }
    prefs["protocol_handler.allowed_origin_protocol_pairs"] = {
        "https://teams.microsoft.com": {"msteams": False, "ms-teams": False},
        "https://teams.live.com": {"msteams": False, "ms-teams": False},
    }
    if prefs:
        options.add_experimental_option("prefs", prefs)
    if headless:
        options.add_argument("--headless=new")
    # ابقِ نافذة كروم مفتوحة بعد انتهاء chromedriver (للانضمام اليدوي)
    if detach:
        options.add_experimental_option("detach", True)
    
    # عزل بروفايل المتصفح: ثابت لكل طالب إن مُرّر، وإلا مجلد مؤقت
    if user_data_dir:
        profile_path = Path(user_data_dir)
        profile_path.mkdir(parents=True, exist_ok=True)
        _ensure_protocol_block_preferences(profile_path, profile_display_name=profile_display_name)
        options.add_argument(f"--user-data-dir={profile_path}")
    else:
        temp_profile = tempfile.mkdtemp(prefix="jazan_selenium_")
        _ensure_protocol_block_preferences(Path(temp_profile), profile_display_name=profile_display_name)
        options.add_argument(f"--user-data-dir={temp_profile}")
    options.add_argument("--profile-directory=Default")
    options.add_argument("--no-first-run")
    options.add_argument("--no-default-browser-check")
    options.add_argument("--start-maximized")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-notifications")
    options.add_argument("--disable-popup-blocking")
    options.add_argument("--mute-audio")
    options.add_argument("--ignore-certificate-errors")
    # Chrome فقط بدون بروكسي — VPN يبقى شغّال لـ Cursor
    options.add_argument("--no-proxy-server")
    options.add_argument("--proxy-server=direct://")
    options.add_argument("--proxy-bypass-list=<-loopback>")
    # تقليل محاولات فتح تطبيقات خارجية عبر الروابط
    options.add_argument("--disable-features=IntentChipThick,WebAppLaunchHandler")
    
    # تجنب اكتشاف روبوت الأتمتة
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)

    direct_env = _direct_network_env()
    logger.info("تشغيل Chrome باتصال مباشر (بدون بروكسي) — VPN لا يُوقف على Cursor")

    # محاولة تشغيل Chrome أولاً باستخدام الملف المحلي
    if driver_binary:
        try:
            logger.info(f"استخدام ملف ChromeDriver المحلي: {driver_binary.name}")
            service = Service(str(driver_binary), env=direct_env)
            driver = webdriver.Chrome(service=service, options=options)
            driver.set_window_size(1440, 900)
            _apply_driver_timeouts(driver, fast)
            return driver
        except Exception as e:
            logger.warning(f"فشل تشغيل ChromeDriver المحلي ({e}).")
            # عند بروفايل ثابت أو منع Edge: لا نفتح متصفحاً ثانياً بعد فشل الأول
            if user_data_dir or not allow_edge_fallback:
                raise RuntimeError(f"تعذر تشغيل Chrome للبروفايل المحدد: {e}") from e
            logger.info("ستتم تجربة إدارة ChromeDriver عبر Selenium Manager.")

    # محاولة التشغيل المباشر عبر SeleniumManager أو WebDriverManager
    try:
        if not driver_binary and not _driver_download_host_available():
            raise RuntimeError(
                f"لا يوجد ChromeDriver محلي متوافق مع Chrome {chrome_version or 'المثبت'} "
                "والاتصال بمصادر التنزيل غير متاح."
            )
        if ChromeDriverManager:
            service = Service(ChromeDriverManager().install(), env=direct_env)
            driver = webdriver.Chrome(service=service, options=options)
        else:
            service = Service(env=direct_env)
            driver = webdriver.Chrome(service=service, options=options)
        driver.set_window_size(1440, 900)
        _apply_driver_timeouts(driver, fast)
        return driver
    except Exception as exc:
        chrome_start_error = exc
        if user_data_dir is not None:
            logger.error(
                "تعذر تشغيل Google Chrome للبروفايل المحدد: %s. "
                "تم رفض التبديل التلقائي إلى Microsoft Edge لأن فتح الاختبار يجب أن يبقى في Google Chrome فقط.",
                chrome_start_error,
            )
            raise RuntimeError(
                f"تعذر تشغيل Google Chrome للبروفايل المحدد: {chrome_start_error}. "
                "تم رفض التبديل إلى Edge لأن فتح الاختبار لابد أن يبقى في Google Chrome. "
                "يرجى تركيب ChromeDriver مطابق لإصدار Chrome المثبت على هذا الجهاز أو تنزيل إصدار ChromeDriver المناسب "
                "من المصدر الرسمي (googlechromelabs.github.io) ثم إعادة المحاولة."
            ) from chrome_start_error
        if allow_edge_fallback:
            logger.warning(
                f"تعذر تشغيل Google Chrome مباشرة ({chrome_start_error}). "
                "جاري التبديل التلقائي إلى Microsoft Edge..."
            )
        else:
            logger.error(f"تعذر تشغيل Google Chrome مباشرة: {chrome_start_error}")

    if not allow_edge_fallback:
        raise RuntimeError(f"تعذر تشغيل Google Chrome: {chrome_start_error}") from chrome_start_error

    # في حال تعذر Chrome، التبديل التلقائي لـ Edge (Chromium) المدمج في ويندوز
    try:
        from selenium.webdriver.edge.options import Options as EdgeOptions
        from selenium.webdriver.edge.service import Service as EdgeService
        edge_options = EdgeOptions()
        if fast:
            edge_options.page_load_strategy = "eager"
            edge_options.add_argument("--blink-settings=imagesEnabled=false")
        if headless:
            edge_options.add_argument("--headless=new")
        edge_options.add_argument("--start-maximized")
        edge_options.add_argument("--disable-gpu")
        edge_options.add_argument("--no-sandbox")
        edge_options.add_argument("--disable-blink-features=AutomationControlled")
        edge_options.add_argument("--no-proxy-server")
        edge_options.add_argument("--proxy-server=direct://")
        
        edge_version = _installed_browser_version("edge")
        edge_cached = (
            _compatible_cached_driver("edge", edge_version)
            if edge_version
            else None
        )
        if edge_cached:
            logger.info(
                f"استخدام WebDriver محلي متوافق مع Microsoft Edge {edge_version}: "
                f"{edge_cached}"
            )
            edge_service = EdgeService(str(edge_cached), env=direct_env)
            driver = webdriver.Edge(service=edge_service, options=edge_options)
        else:
            edge_service = EdgeService(env=direct_env)
            driver = webdriver.Edge(service=edge_service, options=edge_options)
        
        logger.info("تم تشغيل المتصفح بنجاح عبر محرك Microsoft Edge (Chromium).")
        driver.set_window_size(1440, 900)
        _apply_driver_timeouts(driver, fast)
        return driver
    except Exception as edge_err:
        raise RuntimeError(f"تعذر تهيئة أي متصفح (Chrome أو Edge): {edge_err}")


def init_edge_driver(
    headless: bool = HEADLESS_MODE,
    fast: bool = False,
    user_data_dir: Optional[str | Path] = None,
    debugger_address: Optional[str] = None,
    block_av: bool = False,
    disable_images: Optional[bool] = None,
    profile_display_name: str = "",
    detach: bool = False,
) -> webdriver.Edge:
    """Start or attach to Edge with a persistent profile for activity-launch fallback."""
    from selenium.webdriver.edge.options import Options as EdgeOptions
    from selenium.webdriver.edge.service import Service as EdgeService

    edge_version = _installed_browser_version("edge")
    driver_binary = (
        _compatible_cached_driver("edge", edge_version)
        if edge_version
        else None
    )
    if edge_version and driver_binary is None:
        raise RuntimeError(
            f"لا يوجد EdgeDriver محلي متوافق مع Microsoft Edge {edge_version}."
        )

    options = EdgeOptions()
    if debugger_address:
        options.add_experimental_option("debuggerAddress", debugger_address)
    if fast:
        options.page_load_strategy = "eager"
    if disable_images is None:
        disable_images = fast
    if disable_images:
        options.add_argument("--blink-settings=imagesEnabled=false")
    if block_av:
        options.add_experimental_option(
            "prefs",
            {
                "profile.default_content_setting_values.media_stream_mic": 2,
                "profile.default_content_setting_values.media_stream_camera": 2,
                "profile.default_content_setting_values.notifications": 2,
            },
        )
    if headless:
        options.add_argument("--headless=new")
    if user_data_dir:
        profile_path = Path(user_data_dir)
        profile_path.mkdir(parents=True, exist_ok=True)
        _ensure_protocol_block_preferences(profile_path, profile_display_name=profile_display_name)
        options.add_argument(f"--user-data-dir={profile_path}")
    options.add_argument("--profile-directory=Default")
    options.add_argument("--no-first-run")
    options.add_argument("--no-default-browser-check")
    options.add_argument("--start-maximized")
    options.add_argument("--disable-notifications")
    options.add_argument("--disable-popup-blocking")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--no-proxy-server")
    options.add_argument("--proxy-server=direct://")

    direct_env = _direct_network_env()
    service = (
        EdgeService(str(driver_binary), env=direct_env)
        if driver_binary
        else EdgeService(env=direct_env)
    )
    try:
        driver = webdriver.Edge(service=service, options=options)
        driver.set_window_size(1440, 900)
        _apply_driver_timeouts(driver, fast)
        return driver
    except Exception as exc:
        raise RuntimeError(f"تعذر تشغيل Microsoft Edge ببروفايل الطالب: {exc}") from exc


# =============================================================================
# 7. منطق أتمتة الدخول واستخراج الجدول لكل طالب
# =============================================================================
def normalize_arabic_day(raw_text: str) -> str:
    """توحيد اسم اليوم إلى الصيغة المعيارية المتطابقة مع نموذج العمل الأسبوعي."""
    clean = clean_scalar(raw_text).replace("أ", "ا").replace("إ", "ا")
    for key, canonical in DAY_ALIASES.items():
        k_clean = key.replace("أ", "ا").replace("إ", "ا")
        if k_clean in clean or clean in k_clean:
            return canonical
    return clean_scalar(raw_text)


def safe_click(driver: webdriver.Chrome, element) -> None:
    """النقر الآمن على عنصر بالاعتماد على JavaScript إذا واجه التفاعل العادي حجب أو تداخل."""
    try:
        element.click()
    except Exception:
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)
        time.sleep(0.5)
        driver.execute_script("arguments[0].click();", element)


def _login_usernames(student: pd.Series) -> List[str]:
    """ترتيب معرفات الدخول: رقم الهوية أولاً (الأثبت على المنصة) ثم البريد."""
    national_id = clean_scalar(student.get("رقم الهوية", ""))
    email = clean_scalar(student.get("البريد الإلكتروني", ""))
    ordered: List[str] = []
    # الهوية أولاً دائماً — حقل #national_id يبقى disabled حتى يُفعَّل يدوياً عبر JS
    for value in (national_id, email):
        if value and value not in ordered:
            ordered.append(value)
    return ordered


def _activate_id_login_fields(driver: webdriver.Chrome) -> None:
    """تفعيل خيار الدخول بالهوية/البريد وإزالة تعطيل حقل المعرف (الصفحة تُبقي الحقل disabled)."""
    try:
        label = driver.find_element(By.CSS_SELECTOR, "label[for='login_id']")
        driver.execute_script("arguments[0].click();", label)
    except Exception:
        pass
    driver.execute_script(
        """
        const radio = document.getElementById('login_id');
        if (radio) {
            radio.checked = true;
            radio.click();
            radio.dispatchEvent(new Event('input', {bubbles: true}));
            radio.dispatchEvent(new Event('change', {bubbles: true}));
        }
        const field = document.getElementById('national_id');
        if (field) {
            field.removeAttribute('disabled');
            field.disabled = false;
            field.readOnly = false;
            if (field.style) {
                field.style.display = '';
                field.style.visibility = 'visible';
            }
            const wrap = field.closest('.form-group, .mb-3, .input-group, div');
            if (wrap && wrap.style) {
                wrap.style.display = '';
                wrap.style.visibility = 'visible';
            }
        }
        """
    )


def _fill_login_fields(driver: webdriver.Chrome, username: str, password: str) -> None:
    driver.execute_script(
        """
        const user = document.getElementById('national_id');
        const pass = document.getElementById('password');
        if (user) {
            user.removeAttribute('disabled');
            user.disabled = false;
            user.focus();
            user.value = arguments[0];
            user.dispatchEvent(new Event('input', {bubbles: true}));
            user.dispatchEvent(new Event('change', {bubbles: true}));
        }
        if (pass) {
            pass.focus();
            pass.value = arguments[1];
            pass.dispatchEvent(new Event('input', {bubbles: true}));
            pass.dispatchEvent(new Event('change', {bubbles: true}));
        }
        """,
        username,
        password,
    )


def _open_login_page(
    driver: webdriver.Chrome,
    form_timeout: float = 10.0,
) -> None:
    """Open the login page and wait for its form instead of sleeping a fixed interval."""
    wait_timeout = max(4.0, min(10.0, form_timeout))
    for attempt in range(2):
        try:
            driver.get(LOGIN_URL)
        except TimeoutException as exc:
            if browser_unresponsive(exc):
                raise
            try:
                driver.execute_script("window.stop();")
            except Exception as stop_exc:
                if browser_unresponsive(stop_exc):
                    raise
        try:
            form_wait = WebDriverWait(driver, wait_timeout)
            form_wait.until(EC.presence_of_element_located((By.ID, "login_id")))
            form_wait.until(EC.presence_of_element_located((By.ID, "national_id")))
            form_wait.until(EC.presence_of_element_located((By.ID, "password")))
            return
        except TimeoutException:
            logger.warning(f"  نموذج الدخول لم يظهر بعد (محاولة {attempt + 1}/2)، إعادة التحميل...")
            time.sleep(0.5)
    raise TimeoutException("login form not ready")


def login_student_with_status(
    driver: webdriver.Chrome,
    student: pd.Series,
    fast: bool = False,
) -> tuple[bool, str]:
    """
    تسجيل الدخول للطالب وإرجاع سبب مختصر عند تعذّر الدخول.
    """
    wait = WebDriverWait(driver, 12 if fast else DEFAULT_TIMEOUT)
    student_name = student.get("اسم الطالب", "غير معروف")
    usernames = _login_usernames(student)
    password = clean_scalar(student.get("كلمة المرور", ""))

    if not usernames or not password:
        logger.warning(f"  بيانات الدخول غير مكتملة للطالب {student_name}")
        return False, "بيانات الدخول ناقصة في ملف الطلاب"

    previous_page_timeout = None
    failure_reason = "رفضت المنصة بيانات الدخول أو بقيت صفحة الدخول مفتوحة"
    try:
        # صفحة الدخول عند الجامعة بطيئة؛ ارفع مهلة التحميل مؤقتاً أثناء الدخول فقط
        try:
            previous_page_timeout = 12 if fast else 35
            driver.set_page_load_timeout(30 if fast else 45)
        except Exception:
            previous_page_timeout = None

        _open_login_page(driver, form_timeout=8 if fast else 10)
        _activate_id_login_fields(driver)

        for username in usernames:
            _activate_id_login_fields(driver)
            _fill_login_fields(driver, username, password)
            filled = clean_scalar(
                driver.execute_script(
                    "return (document.getElementById('national_id')||{}).value || '';"
                )
            )
            if filled != username:
                _fill_login_fields(driver, username, password)
            submit_btn = wait.until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "button[type='submit']"))
            )
            driver.execute_script("arguments[0].click();", submit_btn)
            try:
                WebDriverWait(driver, 22 if fast else 30).until(
                    lambda d: "/login" not in (d.current_url or "").lower()
                )
                logger.info(f"  تم تسجيل الدخول: {student_name}")
                return True, ""
            except TimeoutException:
                logger.warning(
                    f"  محاولة دخول لم تنجح لـ {student_name} بالمعرّف: {username[:3]}***"
                )
                current = (driver.current_url or "").lower()
                if "/login" not in current:
                    return True, ""
                _open_login_page(driver, form_timeout=8 if fast else 10)

        logger.error(f"  فشل تسجيل الدخول للطالب: {student_name} (TimeoutException)")
        return False, failure_reason
    except Exception as exc:
        if browser_unresponsive(exc) or is_browser_unresponsive_reason(str(exc)):
            logger.error(
                f"  توقف المتصفح أثناء تسجيل الدخول للطالب: {student_name} "
                f"({exc.__class__.__name__})"
            )
            return False, "توقف محرك Chrome أثناء تحميل صفحة الدخول؛ يلزم إعادة تشغيل المتصفح"
        logger.error(
            f"  فشل تسجيل الدخول للطالب: {student_name} "
            f"({exc.__class__.__name__}: {exc})"
        )
        return False, f"تعذّر تحميل نموذج الدخول أو إكماله ({exc.__class__.__name__})"
    finally:
        if previous_page_timeout is not None:
            try:
                driver.set_page_load_timeout(previous_page_timeout)
            except Exception:
                pass


def login_student(driver: webdriver.Chrome, student: pd.Series, fast: bool = False) -> bool:
    """توافق خلفي: تسجيل الدخول وإرجاع حالة النجاح فقط."""
    return login_student_with_status(driver, student, fast=fast)[0]


def navigate_to_schedule(driver: webdriver.Chrome) -> bool:
    """Open the schedule route and wait for its content without blocking on full assets."""
    schedule_path = "/platform/study_schedule"
    previous_page_timeout = driver.timeouts.page_load
    try:
        # Schedule pages can take longer than the short timeout used by fast login.
        driver.set_page_load_timeout(40)
        if schedule_path not in (driver.current_url or "").lower():
            try:
                driver.get(SCHEDULE_URL)
            except TimeoutException as exc:
                if browser_unresponsive(exc):
                    raise
                logger.info("انتهت مهلة تحميل موارد صفحة الجدول؛ إيقاف الموارد وانتظار محتوى الصفحة.")
                driver.execute_script("window.stop();")

        try:
            # زيادة المهلة لـ 25 ثانية لأن بعض الشعب تبطئ في تحميل الجدول
            WebDriverWait(driver, 25, poll_frequency=0.4).until(_schedule_page_ready)
            return True
        except TimeoutException:
            current_url = (driver.current_url or "").lower()
            if schedule_path in current_url and "login" not in current_url:
                logger.warning("وصل المتصفح إلى صفحة الجدول لكن محتواها لم يكتمل خلال المهلة — سنحاول قراءة الـ HTML الجزئي.")
                # انتظر 3 ثوانٍ إضافية لمنح الصفحة فرصة أخيرة للتحميل
                time.sleep(3)
                return True
            return False
    except Exception as e:
        if browser_unresponsive(e):
            raise
        logger.warning(f"  تعذر الانتقال لصفحة الجدول ({e})")
        return False
    finally:
        try:
            driver.set_page_load_timeout(previous_page_timeout)
        except Exception as exc:
            if not browser_unresponsive(exc):
                logger.warning(
                    "تعذر استعادة مهلة تحميل الصفحة بعد فتح الجدول "
                    f"({exc.__class__.__name__}: {exc})"
                )


def _schedule_page_ready(driver: webdriver.Chrome) -> bool:
    """Check for the loaded schedule table or a legitimate empty-schedule response.
    يستخدم page_source + BeautifulSoup كطريقة أولى لأنها أسرع وأكثر موثوقية من قراءة عناصر DOM.
    """
    current_url = (driver.current_url or "").lower()
    if "/platform/study_schedule" not in current_url or "login" in current_url:
        return False

    try:
        # الطريقة الأولى: BeautifulSoup على page_source (أسرع وأكثر موثوقية)
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(driver.page_source, "html.parser")
            for tbl in soup.find_all("table"):
                txt = tbl.get_text(" ", strip=True)
                if "المقرر" in txt and ("المحاضرة" in txt or "اليوم" in txt or "رمز الشعبة" in txt):
                    # تحقق أن الجدول يحتوي صفوف بيانات حقيقية (td elements)
                    if tbl.find("td"):
                        return True
            # الطريقة الثانية: عناصر Selenium احتياطياً
            for table in driver.find_elements(By.TAG_NAME, "table"):
                table_text = table.get_attribute("textContent") or table.text or ""
                if "المقرر" in table_text and ("المحاضرة" in table_text or "اليوم" in table_text or "رمز الشعبة" in table_text):
                    return True
        except Exception:
            pass

        body_text = clean_scalar(driver.find_element(By.TAG_NAME, "body").text).lower()
    except (NoSuchElementException, StaleElementReferenceException):
        return False

    return any(
        marker in body_text
        for marker in (
            "لا توجد محاضرات",
            "لا يوجد جدول",
            "لا توجد بيانات",
            "no lectures",
            "no schedule",
            "no records found",
        )
    )


def parse_schedule_table(driver: webdriver.Chrome, section_id: str, major: str = "") -> List[Dict[str, str]]:
    """Read schedule rows, retrying with backoff if the page hasn't rendered the table yet."""
    last_exc: Exception = RuntimeError("لم يبدأ")
    for attempt in range(3):
        try:
            return _parse_schedule_table_once(driver, section_id, major)
        except StaleElementReferenceException as exc:
            last_exc = exc
            if attempt >= 1:
                break
            logger.warning("استبدلت المنصة عناصر جدول المحاضرات أثناء القراءة؛ ستتم إعادة المحاولة.")
            time.sleep(0.5)
        except RuntimeError as exc:
            last_exc = exc
            if attempt < 2:
                wait_secs = (attempt + 1) * 4  # 4 ثانية، ثم 8 ثوانٍ
                logger.warning(
                    f"  جدول الشعبة {section_id} لم يكتمل بعد (محاولة {attempt + 1}/3)؛ "
                    f"سننتظر {wait_secs}ث ثم نعيد القراءة... [{exc}]"
                )
                time.sleep(wait_secs)
            else:
                break
    raise last_exc


def _parse_schedule_table_once(driver: webdriver.Chrome, section_id: str, major: str = "") -> List[Dict[str, str]]:
    """استخراج صفوف الجدول الدراسي من الـ HTML مع معالجة الخلايا المدمجة (rowspan)."""
    # 1. الاستخراج فائق السرعة والموثوقية عبر BeautifulSoup على كود الصفحة مباشرة (يتجاوز مشاكل تمرير الجدول وقص الأعمدة)
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(driver.page_source, "html.parser")
        tables = soup.find_all("table")
        for tbl in tables:
            header_text = tbl.get_text(" ", strip=True)
            if "المقرر" not in header_text or ("المحاضرة" not in header_text and "اليوم" not in header_text and "رمز الشعبة" not in header_text):
                continue

            results = []
            last_seen_day = ""
            rows = tbl.find_all("tr")
            for row in rows:
                cells = [c.get_text(" ", strip=True) for c in row.find_all("td")]
                if not cells:
                    continue
                num_cells = len(cells)
                if num_cells >= 9:
                    subj_val = cells[1]
                    section_code = cells[3]
                    instructor = cells[4]
                    day_val = cells[5]
                    last_seen_day = day_val
                    start_time = cells[6]
                    end_time = cells[7]
                elif num_cells == 8:
                    subj_val = cells[1]
                    section_code = cells[3]
                    instructor = cells[4]
                    day_val = last_seen_day
                    start_time = cells[5]
                    end_time = cells[6]
                else:
                    continue

                if not end_time:
                    start_key = start_time.upper()
                    if "04:00" in start_key or start_key.startswith("4:00"):
                        end_time = "07:00 PM"
                    elif "07:00" in start_key or start_key.startswith("7:00"):
                        end_time = "10:00 PM"
                time_val = f"{start_time} - {end_time}".strip(" -")

                if not subj_val:
                    continue

                item = {
                    "الشعبة": section_id,
                    "اليوم": normalize_arabic_day(day_val),
                    "مادة اليوم": subj_val,
                    "الوقت": time_val,
                    "المحاضر": instructor,
                    "رمز الشعبة": section_code,
                }
                if major:
                    item["التخصص"] = major
                results.append(item)

            if results:
                return results
    except Exception as bs4_err:
        logger.warning(f"تعذر استخراج الجدول بـ BeautifulSoup ({bs4_err})؛ سيتم الرجوع للتحليل عبر عناصر المتصفح.")

    # 2. خطة بديلة عبر عناصر المتصفح باستخدام textContent لتفادي قص الأعمدة الأفقية
    tables = driver.find_elements(By.TAG_NAME, "table")
    results = []
    schedule_table_found = False
    last_seen_day = ""

    for tbl in tables:
        header_text = tbl.get_attribute("textContent") or tbl.text or ""
        if "المقرر" not in header_text or ("المحاضرة" not in header_text and "اليوم" not in header_text and "رمز الشعبة" not in header_text):
            continue
        schedule_table_found = True

        rows = tbl.find_elements(By.XPATH, ".//tbody/tr | .//tr[td]")
        for row in rows:
            cells = row.find_elements(By.TAG_NAME, "td")
            if not cells:
                continue

            num_cells = len(cells)
            cell_texts = [(c.get_attribute("textContent") or c.text or "").strip() for c in cells]
            subj_val = ""
            day_val = ""
            time_val = ""
            instructor = ""
            section_code = ""

            if num_cells >= 9:
                subj_val = cell_texts[1]
                section_code = cell_texts[3]
                instructor = cell_texts[4]
                day_val = cell_texts[5]
                last_seen_day = day_val
                start_time = cell_texts[6]
                end_time = cell_texts[7]
            elif num_cells == 8:
                subj_val = cell_texts[1]
                section_code = cell_texts[3]
                instructor = cell_texts[4]
                day_val = last_seen_day
                start_time = cell_texts[5]
                end_time = cell_texts[6]
            else:
                continue

            if not end_time:
                start_key = start_time.upper()
                if "04:00" in start_key or start_key.startswith("4:00"):
                    end_time = "07:00 PM"
                elif "07:00" in start_key or start_key.startswith("7:00"):
                    end_time = "10:00 PM"
            time_val = f"{start_time} - {end_time}".strip(" -")

            if not subj_val:
                continue

            item = {
                "الشعبة": section_id,
                "اليوم": normalize_arabic_day(day_val),
                "مادة اليوم": subj_val,
                "الوقت": time_val,
                "المحاضر": instructor,
                "رمز الشعبة": section_code,
            }
            if major:
                item["التخصص"] = major
            results.append(item)

        if results:
            break

    if not schedule_table_found and not results:
        raise RuntimeError("لم يظهر جدول المحاضرات المتوقع في صفحة المنصة")
    if not results:
        try:
            page_text = clean_scalar(driver.find_element(By.TAG_NAME, "body").text).lower()
        except Exception:
            page_text = ""
        empty_markers = (
            "لا توجد محاضرات",
            "لا يوجد جدول",
            "لا توجد بيانات",
            "no lectures",
            "no schedule",
            "no records found",
        )
        if not any(marker in page_text for marker in empty_markers):
            raise RuntimeError("ظهر جدول المنصة لكن لم تُقرأ منه صفوف؛ احتُفظ بالجدول السابق")
    return results


def browser_unresponsive(exc: BaseException) -> bool:
    """سقوط حقيقي للجلسة — لا يشمل مهلة تحميل الصفحة العادية."""
    from selenium.common.exceptions import TimeoutException

    text = f"{exc.__class__.__name__} {exc}".lower()
    renderer_timeout = any(
        marker in text
        for marker in (
            "timed out receiving message from renderer",
            "renderer process",
            "renderer is not responding",
        )
    )
    if isinstance(exc, TimeoutException):
        return renderer_timeout
    markers = (
        "invalid session",
        "chrome not reachable",
        "disconnected: not connected to devtools",
        "session deleted",
        "no such window",
        "target window already closed",
        "connection refused",
        "max retries exceeded",
        "failed to establish a new connection",
        "remote end closed connection",
        "connection aborted",
        "connectionreseterror",
        "connection reset by peer",
        "protocolerror",
        "read timed out",
        "readtimeouterror",
        "httpconnectionpool",
        "timed out receiving message from renderer",
        "renderer process",
        "renderer is not responding",
    )
    return any(marker in text for marker in markers)


def is_browser_unresponsive_reason(reason: str) -> bool:
    """Distinguish a renderer failure from rejected credentials in login results."""
    text = clean_scalar(reason).lower()
    return any(
        marker in text
        for marker in (
            "توقف محرك chrome",
            "timed out receiving message from renderer",
            "renderer process",
            "renderer is not responding",
            "read timed out",
            "readtimeouterror",
            "httpconnectionpool",
        )
    )


def _quiet_selenium_http() -> None:
    """إخفاء تحذيرات Retry/ConnectionReset عند إغلاق جلسة ميّتة."""
    import logging

    for name in (
        "urllib3",
        "urllib3.connectionpool",
        "selenium",
        "selenium.webdriver.remote.remote_connection",
        "WDM",
    ):
        logging.getLogger(name).setLevel(logging.ERROR)


def force_close_driver(driver: Optional[webdriver.Chrome]) -> None:
    """إغلاق المتصفح حتى لو توقف عن الرد، بدون انتظار مهلة جديدة."""
    if driver is None:
        return
    _quiet_selenium_http()
    try:
        executor = getattr(driver, "command_executor", None)
        client_config = getattr(executor, "client_config", None)
        if client_config is not None:
            client_config.timeout = 3
    except Exception:
        pass
    # quit أولاً — إن قُتل chromedriver قبلها تظهر ConnectionReset/10061 مزعجة
    try:
        driver.quit()
        return
    except Exception:
        pass
    try:
        service = getattr(driver, "service", None)
        process = getattr(service, "process", None)
        if process is not None and process.poll() is None:
            process.kill()
    except Exception:
        pass


def release_driver_keep_browser(driver: Optional[webdriver.Chrome]) -> None:
    """
    أوقف chromedriver فقط واترك نافذة كروم مفتوحة
    (يتطلب تشغيل المتصفح بـ detach=True).
    """
    if driver is None:
        return
    _quiet_selenium_http()
    try:
        service = getattr(driver, "service", None)
        if service is not None:
            try:
                service.stop()
            except Exception:
                process = getattr(service, "process", None)
                if process is not None and process.poll() is None:
                    try:
                        process.kill()
                    except Exception:
                        pass
    except Exception:
        pass
    # لا تستدعِ driver.quit() — ذلك يغلق نافذة الطالب


def logout_session(driver: webdriver.Chrome) -> bool:
    """تسجيل الخروج. تُرجع False إذا توقف المتصفح عن الرد."""
    try:
        logout_by, logout_val = SELECTORS["logout_btn"]
        logout_elements = driver.find_elements(logout_by, logout_val)
        if logout_elements and logout_elements[0].is_displayed():
            safe_click(driver, logout_elements[0])
            time.sleep(0.4)
        driver.delete_all_cookies()
        driver.get("about:blank")
        return True
    except Exception as exc:
        logger.warning(f"تعذر إنهاء الجلسة بأمان: {exc}")
        return not browser_unresponsive(exc)


def scrape_all_representative_schedules(
    reps_df: pd.DataFrame,
    headless: bool = HEADLESS_MODE,
    progress_callback: Optional[Callable[[int, int, Dict[str, Any]], None]] = None,
) -> List[Dict[str, str]]:
    """
    الدخول في حلقة تكرار (Loop) للمرور على كل طالب في عينة الشعب واستخراج الجداول.
    الشعب التي نجح دخولها تُحدّث في الكاش، والشعب التي فشل دخولها تُبقي جدولها السابق.
    """
    total_reps = len(reps_df)
    logger.info(f"=== بدء سحب الجداول لـ {total_reps} عينة شعبة ===")

    all_schedules: List[Dict[str, str]] = []
    refreshed_pairs: set[Tuple[str, str]] = set()
    driver: Optional[webdriver.Chrome] = None

    try:
        try:
            driver = init_chrome_driver(
                headless=headless,
                fast=True,
                allow_edge_fallback=True,
            )
        except Exception as exc:
            logger.error(f"تعذر تشغيل Chrome لسحب الجداول: {exc.__class__.__name__}: {exc}")
            if progress_callback:
                for current_num, (_, student) in enumerate(reps_df.iterrows(), start=1):
                    progress_callback(
                        current_num,
                        total_reps,
                        {
                            "الشعبة": clean_scalar(student.get("الشعبة", "")),
                            "الطالب": student.get("اسم الطالب", "غير معروف"),
                            "التخصص": student.get("التخصص", ""),
                            "عدد المحاضرات": 0,
                            "الحالة": f"تعذر تشغيل Chrome: {exc.__class__.__name__}: {exc}",
                        },
                    )
            return []

        for current_num, (_, student) in enumerate(reps_df.iterrows(), start=1):
            section_id = clean_scalar(student.get("الشعبة", ""))
            student_name = student.get("اسم الطالب", "غير معروف")
            major = student.get("التخصص", "")
            lecture_count = 0
            status = "لم يبدأ"

            logger.info(f"[{current_num}/{total_reps}] فحص الشعبة '{section_id}' | الطالب: {student_name} ({major})")

            retrying_renderer = False
            stage = "تسجيل الدخول"
            while True:
                try:
                    if driver is None:
                        driver = init_chrome_driver(
                            headless=headless,
                            fast=True,
                            allow_edge_fallback=True,
                        )

                    logged_in, login_reason = login_student_with_status(
                        driver,
                        student,
                        fast=True,
                    )
                    if not logged_in and is_browser_unresponsive_reason(login_reason):
                        raise WebDriverException(login_reason)
                    if not logged_in:
                        status = f"فشل تسجيل الدخول: {login_reason}"
                        if driver is not None:
                            dump_debug_files(driver, f"login_failed_sec_{section_id}")
                        break

                    stage = "فتح صفحة الجدول"
                    if not navigate_to_schedule(driver):
                        raise RuntimeError("لم تُفتح صفحة الجدول الدراسي بعد تسجيل الدخول")
                    stage = "قراءة جدول المحاضرات"
                    section_schedule = parse_schedule_table(driver, section_id, major)
                    refreshed_pairs.add((section_id, clean_scalar(major)))

                    if section_schedule:
                        lecture_count = len(section_schedule)
                        status = "تم استخراج الجدول"
                        logger.info(f"  [+] تم استخراج {lecture_count} محاضرة للشعبة {section_id}")
                        all_schedules.extend(section_schedule)
                    else:
                        status = "لا توجد محاضرات"
                        logger.warning(f"  ! لم يتم العثور على محاضرات مسجلة للشعبة {section_id}")
                        dump_debug_files(driver, f"empty_schedule_sec_{section_id}")
                    break

                except Exception as exc:
                    if browser_unresponsive(exc) or is_browser_unresponsive_reason(str(exc)):
                        force_close_driver(driver)
                        driver = None
                        if not retrying_renderer:
                            retrying_renderer = True
                            logger.warning(
                                "Chrome لم يستجب أثناء %s للشعبة %s (%s: %s)؛ "
                                "ستتم إعادة تشغيله وإعادة فحص الشعبة نفسها مرة واحدة.",
                                stage,
                                section_id,
                                exc.__class__.__name__,
                                clean_scalar(exc),
                            )
                            try:
                                driver = init_chrome_driver(
                                    headless=headless,
                                    fast=True,
                                    allow_edge_fallback=True,
                                )
                                continue
                            except Exception as restart_exc:
                                status = (
                                    "توقف Chrome؛ تعذرت إعادة تشغيله لإعادة فحص الشعبة: "
                                    f"{restart_exc.__class__.__name__}: {clean_scalar(restart_exc)}"
                                )
                        else:
                            status = (
                                f"توقف Chrome مجددًا أثناء {stage} بعد إعادة تشغيله؛ "
                                "لم تنجح إعادة فحص الشعبة مرة واحدة."
                            )
                        logger.error("تعذر إكمال سحب الشعبة %s: %s", section_id, status)
                        break

                    status = f"خطأ أثناء السحب: {exc.__class__.__name__}: {clean_scalar(exc)}"
                    logger.error(f"  حدث خطأ أثناء معالجة الشعبة {section_id}: {exc}")
                    dump_debug_files(driver, f"error_sec_{section_id}")
                    break
            if progress_callback:
                progress_callback(
                    current_num,
                    total_reps,
                    {
                        "الشعبة": section_id,
                        "الطالب": student_name,
                        "التخصص": major,
                        "عدد المحاضرات": lecture_count,
                        "الحالة": status,
                    },
                )
            if driver is not None:
                if not logout_session(driver):
                    force_close_driver(driver)
                    driver = None
            time.sleep(0.5)

    finally:
        if driver is not None:
            try:
                force_close_driver(driver)
                logger.info("تم إغلاق متصفح Chrome بنجاح.")
            except Exception:
                pass

    try:
        import pickle
        cache_path = BASE_DIR / "schedules_cache.pkl"
        existing: List[Dict[str, str]] = []
        if cache_path.exists():
            try:
                with open(cache_path, "rb") as cache_file:
                    loaded = pickle.load(cache_file)
                if isinstance(loaded, list):
                    existing = loaded
            except Exception:
                existing = []
        merged_cache = [
            row for row in existing
            if (clean_scalar(row.get("الشعبة", "")), clean_scalar(row.get("التخصص", ""))) not in refreshed_pairs
        ]
        merged_cache.extend(all_schedules)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_cache = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=cache_path.parent,
                prefix=f"{cache_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as cache_file:
                temporary_cache = Path(cache_file.name)
                pickle.dump(merged_cache, cache_file)
            os.replace(temporary_cache, cache_path)
        finally:
            if temporary_cache is not None:
                temporary_cache.unlink(missing_ok=True)
        logger.info(f"تم حفظ كاش الجداول ({len(merged_cache)} سجل) في: {cache_path.name}")
    except Exception as cache_err:
        logger.warning(f"تعذر حفظ الكاش: {cache_err}")

    return all_schedules


def dump_debug_files(driver: Optional[webdriver.Chrome], prefix: str, save_image: bool = True) -> None:
    """حفظ صفحة الويب للمساعدة في التشخيص. الصورة اختيارية لأنها قد تجمّد المتصفح."""
    if driver is None:
        return
    try:
        ts = int(time.time())
        html_file = DEBUG_DIR / f"{prefix}_{ts}.html"
        html_file.write_text(driver.page_source, encoding="utf-8")
        if save_image:
            png_file = DEBUG_DIR / f"{prefix}_{ts}.png"
            driver.save_screenshot(str(png_file))
        logger.info(f"  تم حفظ ملفات التشخيص في: {html_file.name}")
    except Exception:
        pass


# =============================================================================
# 8. دمج الجداول مع بيانات كل الطلاب وتصدير الإكسل النهائي
# =============================================================================
def merge_and_prepare_dataset(students_df: pd.DataFrame, schedules: List[Dict[str, str]]) -> pd.DataFrame:
    """
    دمج الجداول المستخرجة مع بيانات جميع الطلاب في ملف ابوبكر بناءً على رقم الشعبة،
    ومطابقة مسميات الأعمدة بدقة مع نموذج العمل الأسبوعي.
    """
    logger.info("بدء دمج الجداول الدراسية مع قاعدة بيانات الطلاب...")

    # تحويل قائمة الجداول إلى DataFrame
    if not schedules:
        logger.warning("تنبيه: قائمة الجداول المستخرجة فارغة. سيتم تجهيز الطلاب بدون مواد وأوقات.")
        sched_df = pd.DataFrame(columns=["الشعبة", "اليوم", "مادة اليوم", "الوقت"])
    else:
        sched_df = pd.DataFrame(schedules)

    # توحيد صيغة عمود الشعبة في كلا الجدولين
    students_clean = students_df.copy()
    students_clean["الشعبة"] = students_clean["الشعبة"].apply(clean_scalar)
    if not sched_df.empty:
        sched_df["الشعبة"] = sched_df["الشعبة"].apply(clean_scalar)

    # دمج الطلاب مع جدول الشعبة والتخصص
    if not sched_df.empty:
        if "التخصص" in sched_df.columns and "التخصص" in students_clean.columns:
            students_clean["التخصص"] = students_clean["التخصص"].apply(clean_scalar)
            sched_df["التخصص"] = sched_df["التخصص"].apply(clean_scalar)
            merged_df = pd.merge(students_clean, sched_df, on=["الشعبة", "التخصص"], how="left")
        else:
            merged_df = pd.merge(students_clean, sched_df, on="الشعبة", how="left")
    else:
        merged_df = students_clean.copy()
        merged_df["اليوم"] = ""
        merged_df["مادة اليوم"] = ""
        merged_df["الوقت"] = ""

    # مطابقة مسميات الأعمدة مع المطلوب في "نموذج عمل اسبوعي.xlsx"
    # الخريطة:
    # اسم الطالب -> الاسم
    # رقم الهوية -> رقم الهوية
    # رقم الجوال -> رقم التلفون
    # كلمة المرور -> كلمة المرور
    # التخصص -> التخصص
    # البريد الإلكتروني -> الايميل
    # الرقم الجامعي -> الرقم الاكاديمي
    # الشعبة -> الشعبة
    # مادة اليوم -> مادة اليوم
    # الوقت -> الوقت
    column_mapping = {
        "اسم الطالب": "الاسم",
        "رقم الجوال": "رقم التلفون",
        "البريد الإلكتروني": "الايميل",
        "الرقم الجامعي": "الرقم الاكاديمي",
    }
    merged_df = merged_df.rename(columns=column_mapping)

    # التأكد من وجود جميع الأعمدة المطلوبة
    for col in FINAL_COLUMNS + ["اليوم"]:
        if col not in merged_df.columns:
            merged_df[col] = ""

    logger.info(f"اكتمل الدمج: إجمالي السجلات الناتجة = {len(merged_df)}")
    return merged_df


def export_to_weekly_template_excel(merged_df: pd.DataFrame, output_path: Path) -> None:
    """
    تصدير البيانات المدمجة إلى ملف إكسل احترافي مقسم حسب الأيام (الاحد، الاثنين...)
    مع تطبيق نفس ترتيب الأعمدة، وتفعيل الاتجاه من اليمين لليسار (RTL)، وتنسيق الخلايا.
    """
    output_path = Path(output_path)
    logger.info(f"بدء تصدير ملف الإكسل النهائي إلى: {output_path.name}")

    # تحديد الأيام المطلوب إنشاء شيتات لها
    days_in_data = [d for d in merged_df["اليوم"].dropna().unique() if clean_scalar(d)]
    all_target_days: List[str] = []
    
    # أولاً الأيام الأساسية بالترتيب المعياري
    for d in STANDARD_DAYS:
        all_target_days.append(d)
        
    # إضافة أي يوم إضافي ظهر في الجدول (مثل السبت أو الجمعة إن وجد)
    for d in days_in_data:
        if d not in all_target_days:
            all_target_days.append(d)

    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        for day in all_target_days:
            # تصفية الطلاب الذين لديهم محاضرات في هذا اليوم
            day_records = merged_df[merged_df["اليوم"] == day].copy()

            # إعادة ترتيب واختيار الـ 10 أعمدة المحددة فقط
            day_records = day_records.reindex(columns=FINAL_COLUMNS)

            # كتابة الشيت
            sheet_name = day[:31]  # أقصى طول لاسم الشيت في إكسل 31 حرف
            day_records.to_excel(writer, sheet_name=sheet_name, index=False)
            logger.info(f"  [+] كتابة شيت '{sheet_name}' (عدد الطلاب: {len(day_records)})")

        # إضافة شيت خاص بالطلاب الذين لم يُعثر على جدول لشعبهم إن وُجدوا
        unscheduled = merged_df[merged_df["اليوم"].isna() | (merged_df["اليوم"] == "")].copy()
        if not unscheduled.empty:
            unscheduled_unique = unscheduled.drop_duplicates(subset=["الرقم الاكاديمي", "الشعبة"])
            unscheduled_unique = unscheduled_unique.reindex(columns=FINAL_COLUMNS)
            unscheduled_unique.to_excel(writer, sheet_name="بدون_جدول", index=False)
            logger.info(f"  [+] كتابة شيت 'بدون_جدول' (عدد السجلات: {len(unscheduled_unique)})")

    # تطبيق التنسيق الجمالي وضبط اتجاه الشيتات إلى اليمين لليسار (RTL)
    format_excel_workbook(output_path)
    logger.info(f"=== تم حفظ وتنسيق الملف النهائي بنجاح: {output_path} ===")


HEADER_COLORS = [
    "1D4ED8",
    "047857",
    "6D28D9",
    "0284C7",
    "C2410C",
    "0D9488",
    "334155",
    "4338CA",
    "0369A1",
    "BE123C",
    "B45309",
    "0F766E",
]
RIGHT_TEXT_COLUMNS = {
    "الاسم",
    "اسم الطالب",
    "التخصص",
    "مادة اليوم",
    "المحاضر",
    "التفاصيل",
    "حالة الفحص",
    "حالة الدخول",
    "البريد الإلكتروني",
    "الايميل",
    "وقت المحاضرة",
    "الفترة",
    "البرنامج",
}
TEXT_NUMBER_COLUMNS = {
    "رقم الهوية",
    "رقم التلفون",
    "رقم الجوال",
    "كلمة المرور",
    "الرقم الاكاديمي",
    "الرقم الجامعي",
    "الرقم الأكاديمي",
    "الشعبة",
    "رمز الشعبة",
}


def _visual_width(value: Any) -> float:
    text = "" if value is None else str(value)
    arabic = sum(1 for char in text if ord(char) > 127)
    return len(text) + arabic * 0.7


def style_worksheet(ws) -> None:
    """تنسيق ورقة إكسل من اليمين لليسار بعناوين ملونة، على أسلوب ملف ابوبكر."""
    if ws.max_column < 1 or ws.max_row < 1:
        return

    ws.sheet_view.rightToLeft = True
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.tabColor = "1D4E38"
    ws.page_setup.horizontalCentered = True
    ws.sheet_view.zoomScale = 110

    header_font = Font(name="Calibri", size=12, bold=True, color="FFFFFF")
    row_font = Font(name="Calibri", size=11, color="1F2937")
    alt_fill = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
    white_fill = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")
    thin = Side(style="thin", color="E5E7EB")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    right = Alignment(horizontal="right", vertical="center", indent=1, wrap_text=True)

    ws.row_dimensions[1].height = 32
    headers: Dict[int, str] = {}
    for col_idx, cell in enumerate(ws[1], start=1):
        title = str(cell.value or "").strip()
        headers[col_idx] = title
        color = HEADER_COLORS[(col_idx - 1) % len(HEADER_COLORS)]
        cell.fill = PatternFill(start_color=color, end_color=color, fill_type="solid")
        cell.font = header_font
        cell.alignment = center
        cell.border = border

    for row_idx in range(2, ws.max_row + 1):
        ws.row_dimensions[row_idx].height = 24
        fill = alt_fill if row_idx % 2 == 0 else white_fill
        for col_idx in range(1, ws.max_column + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            title = headers.get(col_idx, "")
            cell.font = row_font
            cell.fill = fill
            cell.border = border
            cell.alignment = right if title in RIGHT_TEXT_COLUMNS else center
            if title in TEXT_NUMBER_COLUMNS:
                cell.number_format = "@"
                if cell.value is not None:
                    cell.value = clean_scalar(cell.value)

    for col_idx in range(1, ws.max_column + 1):
        letter = get_column_letter(col_idx)
        longest = max(_visual_width(ws.cell(row=row_idx, column=col_idx).value) for row_idx in range(1, ws.max_row + 1))
        ws.column_dimensions[letter].width = min(max(longest + 4, 14), 42)

    ws.auto_filter.ref = ws.dimensions
    ws.print_title_rows = "1:1"
    ws.page_margins.left = 0.4
    ws.page_margins.right = 0.4
    ws.page_margins.top = 0.6
    ws.page_margins.bottom = 0.5


def format_excel_workbook(file_path: Path) -> None:
    """تنسيق ملف الإكسل النهائي بشكل فاخر ومرتب ومن اليمين لليسار مطابقاً لفكرة إكسل الحسابات (ابوبكر.xlsx)."""
    wb = openpyxl.load_workbook(file_path)
    for sheet_name in wb.sheetnames:
        style_worksheet(wb[sheet_name])
    wb.save(file_path)


# =============================================================================
# 9. نقطة الانطلاق الرئيسية (MAIN RUNNER)
# =============================================================================
def main() -> int:
    import pickle
    print("\n" + "=" * 65)
    print("      بوت أتمتة جداول منصة جامعة جازان (Jazan University Bot)     ")
    print("=" * 65 + "\n")

    # 1. قراءة بيانات الطلاب
    students_df = load_students_from_excel(STUDENTS_FILE)

    # 2. استخراج عينة ممثلي الشعب (طالب واحد لكل شعبة + تخصص)
    reps_df = pick_sample_representatives(students_df)

    # 3. سحب الجداول: إن وُجد كاش سابق نُكمل منه، وإلا نشغّل Selenium
    cache_path = BASE_DIR / "schedules_cache.pkl"
    if cache_path.exists():
        with open(cache_path, "rb") as f:
            schedules = pickle.load(f)
        logger.info(f"تم تحميل {len(schedules)} سجل جدول من الكاش السابق — تخطي مرحلة السحب.")
    else:
        schedules = scrape_all_representative_schedules(reps_df)

    # 4. دمج الجداول المستخرجة مع كافة الطلاب وتصدير الإكسل النهائي
    merged_dataset = merge_and_prepare_dataset(students_df, schedules)

    # محاولة الحفظ — في حال كان الملف مفتوحاً في Excel نُعيد التسمية تلقائياً
    out_path = OUTPUT_FILE
    for attempt in range(1, 5):
        try:
            export_to_weekly_template_excel(merged_dataset, out_path)
            break
        except PermissionError:
            import datetime
            ts = datetime.datetime.now().strftime("%H%M%S")
            out_path = BASE_DIR / f"التحضير_الاسبوعي_النهائي_{ts}.xlsx"
            logger.warning(f"الملف الأصلي مفتوح في Excel. سيُحفظ بدلاً منه: {out_path.name}")

    print("\n" + "=" * 65)
    print(f" اكتملت العملية بنجاح! تم حفظ الملف النهائي في:")
    print(f" {out_path}")
    print("=" * 65 + "\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        logger.info("تم إيقاف السكربت يدوياً بواسطة المستخدم.")
        sys.exit(130)
    except Exception as e:
        logger.critical(f"خطأ غير متوقع أوقف البرنامج: {e}")
        traceback.print_exc()
        sys.exit(1)
