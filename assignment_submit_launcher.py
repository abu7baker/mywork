# -*- coding: utf-8 -*-
"""
فتح بروفايل كروم باسم الطالب والوصول لصفحة الواجب ثم ضغط «إضافة تسليم»،
مع إبقاء النافذة مفتوحة لرفع الملف يدوياً.

قاعدة: متصفح واحد فقط لكل طالب — بدون fallback يفتح نافذة ثانية.
"""
from __future__ import annotations

import argparse
import logging
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import pandas as pd
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By

from assignment_checker import (
    ensure_university_login,
    navigate_to_lms,
    navigate_to_lms_fast,
    open_assignment_in_lms,
    student_academic_id,
    student_display_name,
)
from jazan_bot import (
    BASE_DIR,
    clean_scalar,
    force_close_driver,
    init_chrome_driver,
    load_students_from_excel,
    login_student,
    release_driver_keep_browser,
)
from student_profiles import (
    STUDENT_PROFILES_ROOT,
    ensure_student_profile_dir,
    profile_debugger_address,
    profile_is_active,
    profile_path_for_id,
)

# مسار ASCII فقط — مجلد العمل العربي يُسقط Chrome أحياناً مع user-data-dir
PROFILES_ROOT = STUDENT_PROFILES_ROOT
PROFILES_ROOT.mkdir(parents=True, exist_ok=True)
LOCKS_ROOT = PROFILES_ROOT / "_locks"
LOCKS_ROOT.mkdir(exist_ok=True)
ACTIVITY_LAUNCH_LOG = BASE_DIR / "activity_launcher.log"

# منع إعادة التشغيل لنفس الطالب خلال هذه المدة (ثوانٍ)
LAUNCH_COOLDOWN_SEC = 90

ADD_SUBMISSION_TEXTS = (
    "إضافة تسليم",
    "اضف تسليم",
    "أضف تسليم",
    "تعديل التسليم",
    "تحرير التسليم",
    "add submission",
    "edit submission",
    "add a submission",
    "edit my submission",
)


def _open_url(driver, url: str) -> None:
    try:
        driver.get(url)
    except TimeoutException:
        try:
            driver.execute_script("window.stop();")
        except Exception:
            pass


def student_profile_dir(student: pd.Series) -> Path:
    return ensure_student_profile_dir(student)


def _lock_path(academic_id: str) -> Path:
    safe = re.sub(r"[^\w\-]+", "_", clean_scalar(academic_id), flags=re.UNICODE) or "unknown"
    return LOCKS_ROOT / f"{safe}.lock"


def acquire_launch_lock(academic_id: str, cooldown: float = LAUNCH_COOLDOWN_SEC) -> bool:
    """قفل ملف يمنع فتح متصفح ثانٍ لنفس الطالب. True = مسموح بالتشغيل."""
    path = _lock_path(academic_id)
    now = time.time()
    try:
        if path.exists():
            age = now - path.stat().st_mtime
            if age < cooldown:
                return False
            path.unlink(missing_ok=True)
        path.write_text(str(now), encoding="utf-8")
        return True
    except Exception:
        return True


def release_launch_lock(academic_id: str) -> None:
    try:
        _lock_path(academic_id).unlink(missing_ok=True)
    except Exception:
        pass


def _assert_profile_available(profile: Path) -> None:
    if profile_is_active(profile):
        raise RuntimeError("بروفايل الطالب مفتوح بالفعل؛ لن يتم فتح نسخة Chrome أخرى.")


def _click_add_submission(driver, timeout: float = 4.0) -> bool:
    """اضغط زر إضافة/تعديل التسليم — محددات سريعة أولاً ثم نص قصير."""
    selectors = (
        "a[href*='editsubmission']",
        "button[data-action='editsubmission']",
        "form[action*='editsubmission'] button",
        "form[action*='editsubmission'] input[type='submit']",
        ".singlebutton a[href*='editsubmission']",
        ".singlebutton form button",
        ".singlebutton form input[type='submit']",
    )
    for sel in selectors:
        try:
            for el in driver.find_elements(By.CSS_SELECTOR, sel)[:3]:
                if el.is_displayed():
                    driver.execute_script(
                        "arguments[0].scrollIntoView({block:'center'}); arguments[0].click();",
                        el,
                    )
                    return True
        except Exception:
            continue

    deadline = time.time() + timeout
    lowered = tuple(t.lower() for t in ADD_SUBMISSION_TEXTS)
    while time.time() < deadline:
        try:
            candidates = driver.find_elements(
                By.CSS_SELECTOR,
                "a.btn, button, input[type='submit'], input[type='button'], .singlebutton a",
            )
            for el in candidates[:40]:
                try:
                    raw = " ".join(
                        [
                            clean_scalar(el.text),
                            clean_scalar(el.get_attribute("value")),
                            clean_scalar(el.get_attribute("aria-label")),
                            clean_scalar(el.get_attribute("title")),
                            clean_scalar(el.get_attribute("href")),
                        ]
                    ).lower()
                    if not raw or len(raw) > 160:
                        continue
                    if any(t in raw for t in lowered):
                        if el.is_displayed():
                            driver.execute_script(
                                "arguments[0].scrollIntoView({block:'center'}); arguments[0].click();",
                                el,
                            )
                            return True
                except Exception:
                    continue
        except Exception:
            pass
        time.sleep(0.25)
    return False


def _launch_chrome_once(profile: Path, student_name: str = ""):
    _assert_profile_available(profile)
    try:
        from jazan_bot import _ensure_protocol_block_preferences

        _ensure_protocol_block_preferences(profile, profile_display_name=student_name)
    except Exception:
        pass
    driver = init_chrome_driver(
        headless=False,
        fast=True,
        user_data_dir=profile,
        disable_images=False,
        profile_display_name=student_name,
        detach=True,
        allow_edge_fallback=False,
    )
    try:
        # مهلة أقصر + eager يقلّل انقطاع renderer على صفحات LMS الثقيلة
        driver.set_page_load_timeout(22)
        driver.set_script_timeout(15)
    except Exception:
        pass
    return driver


def _create_submit_chrome(profile: Path, student_name: str = ""):
    """Open one Chrome process with the student's shared persistent profile."""
    logging.getLogger("urllib3.connectionpool").setLevel(logging.ERROR)
    profile.mkdir(parents=True, exist_ok=True)
    last_exc: Exception | None = None

    for attempt in range(2):
        try:
            return _launch_chrome_once(profile, student_name=student_name)
        except Exception as exc:
            last_exc = exc
            msg = str(exc).lower()
            if "لا يوجد chromedriver محلي" in msg:
                raise RuntimeError(
                    f"تعذر تشغيل Chrome: {exc}"
                ) from exc
            if "already in use" in msg:
                raise RuntimeError("بروفايل الطالب مفتوح بالفعل؛ لن يتم فتح نسخة Chrome أخرى.") from exc
            time.sleep(0.6)

    raise RuntimeError(f"تعذر تشغيل Chrome ببروفايل الطالب المشترك: {last_exc}") from last_exc


def _create_activity_chrome(profile: Path, student_name: str = "") -> tuple[Any, bool]:
    """Reuse the active student Chrome profile or start Chrome with that profile."""
    profile = Path(profile)
    profile.mkdir(parents=True, exist_ok=True)
    if profile_is_active(profile):
        debugger_address = profile_debugger_address(profile)
        if debugger_address:
            try:
                driver = init_chrome_driver(
                    headless=False,
                    fast=True,
                    debugger_address=debugger_address,
                    allow_edge_fallback=False,
                )
                return driver, True
            except Exception as exc:
                logging.getLogger("activity_launcher").warning(
                    f"تعذر الاتصال بـ debugger address ({debugger_address}): {exc} — سيتم تشغيل نسخة جديدة."
                )
    return _create_submit_chrome(profile, student_name=student_name), False


def _open_activity_tab(driver, reuse_active_window: bool) -> None:
    if not reuse_active_window:
        return
    try:
        driver.switch_to.new_window("tab")
        driver.execute_cdp_cmd("Page.bringToFront", {})
        driver.maximize_window()
    except Exception as exc:
        raise RuntimeError(f"تعذر فتح تبويب جديد في نافذة الطالب الحالية: {exc}") from exc


def _finish_keep_open(driver) -> None:
    release_driver_keep_browser(driver)


def _valid_attachment_url(attachment_url: str) -> bool:
    parsed = urlparse(clean_scalar(attachment_url))
    return (
        parsed.scheme == "https"
        and parsed.hostname == "platform.jazanu.edu.sa"
        and any(
            path in parsed.path.lower()
            for path in ("pluginfile.php", "/mod/resource/view.php", "/mod/folder/view.php")
        )
    )


def _activity_url_is_valid(activity_url: str, url_argument: str) -> bool:
    activity_url = clean_scalar(activity_url)
    if not activity_url:
        return False
    if not activity_url.startswith("http"):
        if url_argument == "--quiz-url":
            activity_url = urljoin("https://platform.jazanu.edu.sa/lms/mod/quiz/", activity_url)
        elif url_argument == "--assignment-url":
            activity_url = urljoin("https://platform.jazanu.edu.sa/lms/mod/assign/", activity_url)
        else:
            activity_url = urljoin("https://platform.jazanu.edu.sa/lms/", activity_url)
    parsed = urlparse(activity_url)
    expected_path = {
        "--assignment-url": "/mod/assign/view.php",
        "--quiz-url": "/mod/quiz/view.php",
        "--attachment-url": None,
    }.get(url_argument)
    if expected_path is None:
        return url_argument == "--attachment-url" and _valid_attachment_url(activity_url)
    return (
        parsed.scheme == "https"
        and parsed.hostname == "platform.jazanu.edu.sa"
        and expected_path in parsed.path.lower()
    )


def find_student_by_ids(students_df: pd.DataFrame, academic_id: str = "", national_id: str = "") -> Optional[pd.Series]:
    academic_id = clean_scalar(academic_id)
    national_id = clean_scalar(national_id)
    if academic_id:
        for column in ("الرقم الجامعي", "الرقم الاكاديمي"):
            if column in students_df.columns:
                hit = students_df[students_df[column].map(clean_scalar) == academic_id]
                if not hit.empty:
                    return hit.iloc[0]
    if national_id and "رقم الهوية" in students_df.columns:
        hit = students_df[students_df["رقم الهوية"].map(clean_scalar) == national_id]
        if not hit.empty:
            return hit.iloc[0]
    return None


def _on_assignment_page(driver) -> bool:
    cur = clean_scalar(driver.current_url).lower()
    return "mod/assign" in cur and "login" not in cur


def _needs_login(driver) -> bool:
    cur = clean_scalar(driver.current_url).lower()
    return "login" in cur or "sso" in cur


def launch_student_to_assignment_submit(
    student: pd.Series,
    assignment_url: str,
    keep_open: bool = True,
) -> Dict[str, Any]:
    """
    مسار سريع: بروفايل واحد → دخول سريع → رابط الواجب مباشرة → إضافة تسليم.
    """
    result: Dict[str, Any] = {
        "ok": False,
        "student": student_display_name(student),
        "academic_id": student_academic_id(student),
        "profile": "",
        "stage": "init",
        "url": "",
        "message": "",
        "add_submission_clicked": False,
    }
    assignment_url = clean_scalar(assignment_url)
    if not assignment_url:
        result["message"] = "لا يوجد رابط للواجب"
        return result

    driver = None
    try:
        profile = student_profile_dir(student)
        result["profile"] = str(profile)
        student_name = student_display_name(student)
        result["stage"] = "profile"

        try:
            driver, reused_active_window = _create_activity_chrome(profile, student_name=student_name)
        except Exception as exc:
            if profile_is_active(profile):
                result["stage"] = "profile_busy"
                result["message"] = "بروفايل الطالب مفتوح لكن تعذر الاتصال بنافذته؛ لم يتم فتح نسخة أخرى."
                return result
            msg = str(exc).lower()
            if "مفتوح بالفعل" in msg or "user data directory is already in use" in msg or "already in use" in msg:
                result["stage"] = "profile_busy"
                result["message"] = "بروفايل الطالب مفتوح بالفعل؛ لم يتم فتح نسخة أخرى."
                return result
            if "تعذر الاتصال بنافذته" in str(exc) or "تعذر فتح تبويب" in str(exc):
                result["stage"] = "profile_busy"
                result["message"] = str(exc)
                return result
            result["stage"] = "error"
            result["message"] = f"تعذر فتح المتصفح: {exc.__class__.__name__}: {exc}"
            return result

        try:
            _open_activity_tab(driver, reused_active_window)
        except Exception as exc:
            result["stage"] = "profile_busy"
            result["message"] = str(exc)
            _finish_keep_open(driver)
            return result

        result["stage"] = "university_login"
        university_ready = ensure_university_login(driver, student, fast=True)
        if not university_ready:
            university_ready = ensure_university_login(driver, student, fast=False)
        opened = university_ready and open_assignment_in_lms(driver, assignment_url)
        if not opened:
            result["stage"] = "assignment"
            if university_ready:
                opened = (
                    ensure_university_login(driver, student, fast=True)
                    and open_assignment_in_lms(driver, assignment_url)
                )

        if not opened:
            result["stage"] = "error"
            result["message"] = (
                "تعذر تسجيل الدخول إلى جامعة جازان أو فتح صفحة الواجب"
                if not university_ready
                else "تعذر فتح صفحة الواجب بعد تسجيل الدخول إلى جامعة جازان"
            )
            try:
                result["url"] = clean_scalar(driver.current_url)
            except Exception:
                pass
            if keep_open:
                _finish_keep_open(driver)
            else:
                force_close_driver(driver)
            return result

        result["stage"] = "add_submission"
        clicked = _click_add_submission(driver, timeout=3.5)
        result["add_submission_clicked"] = bool(clicked)
        result["url"] = clean_scalar(driver.current_url)
        if clicked:
            result["ok"] = True
            result["message"] = "تم فتح نموذج إضافة التسليم — ارفع الملف يدوياً ثم احفظ."
        else:
            result["ok"] = True
            result["message"] = "فُتحت صفحة الواجب. اضغط «إضافة تسليم» يدوياً إن لزم."
        result["stage"] = "ready"
        if keep_open:
            _finish_keep_open(driver)
        else:
            force_close_driver(driver)
        return result
    except Exception as exc:
        result["stage"] = "error"
        result["message"] = f"{exc.__class__.__name__}: {exc}"
        if driver is not None:
            try:
                result["url"] = clean_scalar(driver.current_url)
            except Exception:
                pass
            if keep_open:
                _finish_keep_open(driver)
            else:
                force_close_driver(driver)
        return result


def launch_student_to_quiz(
    student: pd.Series,
    quiz_url: str,
    keep_open: bool = True,
) -> Dict[str, Any]:
    """Open the quiz information page in the student's shared profile without starting an attempt."""
    result: Dict[str, Any] = {
        "ok": False,
        "student": student_display_name(student),
        "academic_id": student_academic_id(student),
        "profile": "",
        "stage": "init",
        "url": "",
        "message": "",
    }
    quiz_url = clean_scalar(quiz_url)
    if not quiz_url.startswith("http"):
        quiz_url = urljoin("https://platform.jazanu.edu.sa/lms/mod/quiz/", quiz_url)
    parsed_quiz_url = urlparse(quiz_url)
    if (
        parsed_quiz_url.scheme != "https"
        or parsed_quiz_url.hostname != "platform.jazanu.edu.sa"
        or "mod/quiz/view.php" not in parsed_quiz_url.path.lower()
    ):
        result["message"] = f"رابط الاختبار غير صالح: {quiz_url}"
        return result

    driver = None
    try:
        profile = student_profile_dir(student)
        result["profile"] = str(profile)
        result["stage"] = "profile"
        reused_active_window = False
        try:
            driver, reused_active_window = _create_activity_chrome(profile, student_name=result["student"])
        except Exception as exc:
            result["stage"] = (
                "profile_busy"
                if "مفتوح بالفعل" in str(exc) or "تعذر الاتصال بنافذته" in str(exc)
                else "error"
            )
            result["message"] = str(exc)
            return result

        try:
            _open_activity_tab(driver, reused_active_window)
        except Exception as exc:
            result["stage"] = "profile_busy" if reused_active_window else "error"
            result["message"] = f"تعذر توجيه نافذة الطالب إلى الاختبار: {exc}"
            return result

        result["stage"] = "university_login"
        university_ready = ensure_university_login(driver, student, fast=True)
        if not university_ready:
            university_ready = ensure_university_login(driver, student, fast=False)
        result["stage"] = "lms_session"
        lms_ready = university_ready and bool(
            navigate_to_lms_fast(driver) or navigate_to_lms(driver)
        )
        if not lms_ready:
            result["stage"] = "error"
            result["message"] = (
                "تعذر تسجيل الدخول إلى جامعة جازان"
                if not university_ready
                else "تم التحقق من جلسة الجامعة لكن تعذر فتح المنصة التعليمية"
            )
            return result

        result["stage"] = "quiz"
        _open_url(driver, quiz_url)
        
        # الانتظار الذكي حتى تحميل صفحة الاختبار
        quiz_loaded = False
        for _ in range(20):
            time.sleep(0.5)
            curr = clean_scalar(driver.current_url).lower()
            if "mod/quiz/view.php" in curr:
                quiz_loaded = True
                break
            if "login" in curr:
                navigate_to_lms_fast(driver) or navigate_to_lms(driver)
                _open_url(driver, quiz_url)

        current_url = clean_scalar(driver.current_url)
        if not quiz_loaded and "mod/quiz/view.php" not in current_url.lower():
            result["stage"] = "error"
            result["message"] = "لم تصل المنصة إلى صفحة الاختبار؛ لم تبدأ أي محاولة"
            result["url"] = current_url
            return result

        result["ok"] = True
        result["stage"] = "ready"
        result["url"] = current_url
        result["message"] = "فُتحت صفحة الاختبار بنجاح في متصفح الطالب؛ لم تبدأ أي محاولة"
        return result
    except Exception as exc:
        result["stage"] = "error"
        result["message"] = f"{exc.__class__.__name__}: {exc}"
        if driver is not None:
            try:
                result["url"] = clean_scalar(driver.current_url)
            except Exception:
                pass
        return result
    finally:
        if driver is not None:
            if keep_open:
                _finish_keep_open(driver)
            else:
                force_close_driver(driver)


def launch_student_to_attachment(
    student: pd.Series,
    attachment_url: str,
    keep_open: bool = True,
) -> Dict[str, Any]:
    """Open an authenticated Moodle attachment in the student's shared Chrome profile."""
    result: Dict[str, Any] = {
        "ok": False,
        "student": student_display_name(student),
        "academic_id": student_academic_id(student),
        "profile": "",
        "stage": "init",
        "url": "",
        "message": "",
    }
    attachment_url = clean_scalar(attachment_url)
    parsed = urlparse(attachment_url)
    if not _valid_attachment_url(attachment_url):
        result["message"] = "رابط المرفق غير صالح أو ليس من منصة الجامعة"
        return result

    if "pluginfile.php" in parsed.path.lower():
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        query["forcedownload"] = "1"
        attachment_url = urlunparse(parsed._replace(query=urlencode(query)))

    driver = None
    try:
        profile = student_profile_dir(student)
        result["profile"] = str(profile)
        result["stage"] = "profile"
        driver, reused_active_window = _create_activity_chrome(
            profile,
            student_name=result["student"],
        )
        _open_activity_tab(driver, reused_active_window)

        result["stage"] = "university_login"
        university_ready = ensure_university_login(driver, student, fast=True)
        if not university_ready:
            university_ready = ensure_university_login(driver, student, fast=False)
        result["stage"] = "lms_session"
        lms_ready = university_ready and bool(
            navigate_to_lms_fast(driver) or navigate_to_lms(driver)
        )
        if not lms_ready:
            result["stage"] = "error"
            result["message"] = (
                "تعذر تسجيل الدخول إلى جامعة جازان"
                if not university_ready
                else "تم التحقق من جلسة الجامعة لكن تعذر فتح المنصة التعليمية"
            )
            return result

        result["stage"] = "attachment"
        _open_url(driver, attachment_url)
        time.sleep(0.8)
        current_url = clean_scalar(driver.current_url)
        current = urlparse(current_url)
        result["url"] = current_url
        if current.hostname != "platform.jazanu.edu.sa" or "login" in current.path.lower():
            result["stage"] = "error"
            result["message"] = "أعادت المنصة التوجيه إلى تسجيل الدخول بدل فتح المرفق"
            return result

        result["ok"] = True
        result["stage"] = "ready"
        result["message"] = "فُتح رابط المرفق في بروفايل الطالب المسجّل؛ احفظه من Chrome إذا لم يبدأ التنزيل تلقائيًا."
        return result
    except Exception as exc:
        result["stage"] = "error"
        result["message"] = f"{exc.__class__.__name__}: {exc}"
        if driver is not None:
            try:
                result["url"] = clean_scalar(driver.current_url)
            except Exception:
                pass
        return result
    finally:
        if driver is not None:
            if keep_open:
                _finish_keep_open(driver)
            else:
                force_close_driver(driver)
def _spawn_activity_process(academic_id: str, activity_url: str, url_argument: str) -> str:
    academic_id = clean_scalar(academic_id)
    activity_url = clean_scalar(activity_url)
    if (
        not academic_id
        or not activity_url
        or not _activity_url_is_valid(activity_url, url_argument)
    ):
        return "invalid"
    profile = profile_path_for_id(academic_id)
    existing_profile = profile_is_active(profile)

    lock_cooldown = 2.0 if existing_profile else LAUNCH_COOLDOWN_SEC
    if not acquire_launch_lock(academic_id, cooldown=lock_cooldown):
        return "busy"

    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--academic-id",
        academic_id,
        url_argument,
        activity_url,
    ]
    kwargs: Dict[str, Any] = {"cwd": str(BASE_DIR)}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(
            subprocess, "DETACHED_PROCESS", 0x00000008
        )
    try:
        with ACTIVITY_LAUNCH_LOG.open("ab") as launch_log:
            launch_log.write(
                f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] بدء تشغيل {url_argument}.\n".encode(
                    "utf-8"
                )
            )
            launch_log.flush()
            subprocess.Popen(
                cmd,
                stdout=launch_log,
                stderr=subprocess.STDOUT,
                **kwargs,
            )
        return "launched"
    except Exception:
        release_launch_lock(academic_id)
        raise


def spawn_submit_process(academic_id: str, assignment_url: str) -> str:
    """
    تشغيل فتح التسليم في عملية منفصلة (النافذة تبقى مفتوحة).
    يُرجع: 'launched' | 'busy' | 'invalid'
    """
    logging.getLogger("urllib3.connectionpool").setLevel(logging.ERROR)
    return _spawn_activity_process(academic_id, assignment_url, "--assignment-url")


def spawn_quiz_process(academic_id: str, quiz_url: str) -> str:
    """Open the quiz page in the student's shared profile without starting an attempt."""
    logging.getLogger("urllib3.connectionpool").setLevel(logging.ERROR)
    return _spawn_activity_process(academic_id, quiz_url, "--quiz-url")


def spawn_attachment_process(academic_id: str, attachment_url: str) -> str:
    """Open an authenticated Moodle attachment in the student's shared profile."""
    logging.getLogger("urllib3.connectionpool").setLevel(logging.ERROR)
    if not _valid_attachment_url(attachment_url):
        return "invalid"
    return _spawn_activity_process(academic_id, attachment_url, "--attachment-url")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Assignment submit profile launcher")
    parser.add_argument("--academic-id", required=True)
    parser.add_argument("--assignment-url", default="")
    parser.add_argument("--quiz-url", default="")
    parser.add_argument("--attachment-url", default="")
    args = parser.parse_args(argv)
    activity_urls = [args.assignment_url, args.quiz_url, args.attachment_url]
    if sum(bool(url) for url in activity_urls) != 1:
        parser.error("provide exactly one of --assignment-url, --quiz-url, or --attachment-url")

    try:
        students = load_students_from_excel(BASE_DIR / "ابوبكر.xlsx")
        student = find_student_by_ids(students, academic_id=args.academic_id)
        if student is None:
            print("FAIL lookup: student ID was not found in the configured workbook.")
            return 2
        if args.quiz_url:
            result = launch_student_to_quiz(student, args.quiz_url, keep_open=True)
        elif args.attachment_url:
            result = launch_student_to_attachment(student, args.attachment_url, keep_open=True)
        else:
            result = launch_student_to_assignment_submit(student, args.assignment_url, keep_open=True)
        print(result.get("ok"), result.get("stage"), result.get("message"), result.get("url"))
        return 0 if result.get("ok") else 1
    finally:
        release_launch_lock(args.academic_id)


if __name__ == "__main__":
    if sys.platform.startswith("win"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    logging.getLogger("urllib3.connectionpool").setLevel(logging.ERROR)
    raise SystemExit(main())
