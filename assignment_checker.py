# -*- coding: utf-8 -*-
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import pandas as pd
from selenium.common.exceptions import (
    StaleElementReferenceException,
    TimeoutException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from student_scan import (
    SCAN_SELECTION_ENDPOINTS,
    SCAN_SELECTION_REPRESENTATIVE,
    section_scan_plan,
    student_record_key,
)
from jazan_bot import (
    clean_scalar,
    dump_debug_files,
    force_close_driver,
    is_browser_unresponsive_reason,
    init_chrome_driver,
    load_students_from_excel,
    login_student,
    login_student_with_status,
    logout_session,
    platform_dns_error,
)


PLATFORM_SERVICES_URL = "https://platform.jazanu.edu.sa/platform"
LMS_LOGIN_URL = "https://platform.jazanu.edu.sa/login-lms"
LMS_ROOT_URL = "https://platform.jazanu.edu.sa/lms/"
LMS_MY_COURSES_URL = "https://platform.jazanu.edu.sa/lms/my/"
LMS_COURSES_PAGE_URL = "https://platform.jazanu.edu.sa/lms/my/courses.php"
LMS_ASSIGNMENTS_URL = "https://platform.jazanu.edu.sa/lms/mod/assign/index.php?id={course_id}"
LMS_GRADE_OVERVIEW_URL = "https://platform.jazanu.edu.sa/lms/grade/report/overview/index.php"
ASSIGNMENT_EMPTY_MARKERS = (
    "لا توجد واجبات",
    "لا يوجد واجبات",
    "لا يوجد أي واجبات في هذا المساق",
    "لا توجد أي واجبات في هذا المساق",
    "لا يوجد أي واجبات في هذا المقرر",
    "لا توجد أنشطة",
    "لا يوجد شيء لعرضه",
    "nothing to display",
    "no assignments",
)


ProgressCallback = Callable[[int, int, Dict[str, Any]], None]


@dataclass
class AssignmentCheckOptions:
    headless: bool = True
    max_students: Optional[int] = 3
    save_screenshots: bool = False
    page_wait_seconds: float = 8.0
    # تاريخ الفحص (YYYY-MM-DD) لاستبعاد الواجبات القديمة
    check_date: Optional[str] = None
    # مواد يوم الفحص لكل شعبة: {"8": ["تطبيقات الحاسب", ...]}
    section_subjects: Optional[Dict[str, List[str]]] = None
    # مواد كل يوم لكل شعبة: {"8": {"الاحد": ["رياضيات", ...]}}
    section_subjects_by_day: Optional[Dict[str, Dict[str, List[str]]]] = None
    target_day: str = "الكل"
    student_selection_mode: str = SCAN_SELECTION_REPRESENTATIVE
    use_fast_engine: bool = True
    max_workers: int = 3


def prepare_students_from_upload(file_path: Path) -> pd.DataFrame:
    """Read and normalize the students Excel file using the existing project parser."""
    df = load_students_from_excel(file_path)
    for col in df.columns:
        df[col] = df[col].apply(clean_scalar)
    return df.fillna("")


def filter_students(students_df: pd.DataFrame, major: str, section: str) -> pd.DataFrame:
    """Return students matching the selected major and section."""
    filtered = students_df.copy()
    if major and major != "الكل":
        filtered = filtered[filtered["التخصص"] == major]
    if section and section != "الكل":
        filtered = filtered[filtered["الشعبة"] == section]
    return filtered.reset_index(drop=True)


def student_display_name(student: pd.Series) -> str:
    return clean_scalar(student.get("اسم الطالب", "")) or "طالب بدون اسم"


def student_academic_id(student: pd.Series) -> str:
    return (
        clean_scalar(student.get("الرقم الجامعي", ""))
        or clean_scalar(student.get("الرقم الاكاديمي", ""))
        or clean_scalar(student.get("رقم الهوية", ""))
    )


def readable_error(exc: Exception) -> str:
    message = getattr(exc, "msg", None) or str(exc)
    message = " ".join(str(message).split())
    if not message or message.strip(" :") in {"Message", ""}:
        message = exc.__class__.__name__
    return _shorten(message, 180)


def _shorten(text: str, limit: int = 220) -> str:
    text = " ".join(clean_scalar(text).split())
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def extract_section_number(text: str) -> Optional[int]:
    """استخراج رقم الشعبة من عنوان المقرر مثل: شعبة - 043 - ... أو شعبة 8."""
    text = clean_scalar(text)
    if not text:
        return None
    patterns = (
        r"شعبة\s*[-–:]?\s*0*(\d{1,3})\b",
        r"\bsec(?:tion)?\s*[-–:]?\s*0*(\d{1,3})\b",
        r"\b0*(\d{1,3})\s*شعبة\b",
    )
    for pat in patterns:
        match = re.search(pat, text, flags=re.I)
        if match:
            try:
                return int(match.group(1))
            except ValueError:
                continue
    return None


def course_matches_section(course_name: str, section: str) -> bool:
    """هل المقرر يخص شعبة الطالب؟ يدعم العنوان الكامل ورموز المقرر المختصرة."""
    section = clean_scalar(section)
    if not section or section == "الكل":
        return True
    try:
        wanted = int(section)
    except ValueError:
        return section in clean_scalar(course_name)

    name = clean_scalar(course_name)
    if not name:
        return False

    found = extract_section_number(name)
    if found is not None:
        return found == wanted

    padded2 = f"{wanted:02d}"
    padded3 = f"{wanted:03d}"
    # رموز المختصر مثل: 00101-260210010108 → آخر رقمين = الشعبة
    if re.search(rf"(?:^|[^0-9])0*{wanted}$", name) or name.endswith(padded2) or name.endswith(padded3):
        return True
    # صيغ نصية شائعة
    return any(
        token in name
        for token in (
            f"شعبة {wanted}",
            f"شعبة-{wanted}",
            f"شعبة - {wanted}",
            f"شعبة - {padded3}",
            f"شعبة - {padded2}",
            f"- {padded3} -",
            f"- {padded2} -",
            f"- {wanted} -",
        )
    )


def filter_courses_for_section(courses: List[Dict[str, str]], section: str) -> List[Dict[str, str]]:
    """أبقِ مقررات شعبة الطالب فقط — بلا إرجاع مقررات شعب أخرى كاحتياط."""
    section = clean_scalar(section)
    if not section or section == "الكل":
        return list(courses)
    matched = [c for c in courses if course_matches_section(c.get("course_name", ""), section)]
    if matched:
        return matched
    try:
        wanted = int(section)
        padded = f"{wanted:02d}"
        return [c for c in courses if clean_scalar(c.get("course_name", "")).endswith(padded)]
    except ValueError:
        return []


def _normalize_subject_key(text: str) -> str:
    text = clean_scalar(text).lower()
    text = (
        text.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ة", "ه")
        .replace("ى", "ي")
    )
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def subject_matches_day_courses(assignment_subject: str, allowed_subjects: List[str]) -> bool:
    """هل مادة الواجب من مواد يوم الفحص لهذه الشعبة؟"""
    if not allowed_subjects:
        return True
    subj = _normalize_subject_key(assignment_subject)
    # أزل الأقواس الإنجليزية الشائعة
    subj = re.sub(r"\([^)]*\)", " ", subj)
    subj = re.sub(r"\s+", " ", subj).strip()
    if not subj:
        return False
    from difflib import SequenceMatcher

    for allowed in allowed_subjects:
        key = _normalize_subject_key(allowed)
        key = re.sub(r"\([^)]*\)", " ", key)
        key = re.sub(r"\s+", " ", key).strip()
        if not key:
            continue
        if key == subj or key in subj or subj in key:
            return True
        # تشابه نصّي كافٍ — يمنع خلط «مدخل الموارد» مع «تقنيات الموارد»
        if SequenceMatcher(None, subj, key).ratio() >= 0.72:
            return True
    return False


def assignment_days_for_subject(
    assignment_subject: str,
    subjects_by_day: Dict[str, List[str]],
) -> List[str]:
    """Map an assignment to confident schedule days, leaving ambiguous matches unassigned."""
    subject_key = _normalize_subject_key(assignment_subject)
    if not subject_key or not subjects_by_day:
        return []

    exact_days: List[str] = []
    fuzzy_matches: List[Tuple[str, str]] = []
    for day, subjects in subjects_by_day.items():
        for subject in subjects:
            allowed_key = _normalize_subject_key(subject)
            if not allowed_key:
                continue
            shorter, longer = sorted((subject_key, allowed_key), key=len)
            if subject_key == allowed_key or (len(shorter) >= 8 and shorter in longer):
                exact_days.append(day)
                break
            if subject_matches_day_courses(assignment_subject, [subject]):
                fuzzy_matches.append((day, allowed_key))

    if exact_days:
        return list(dict.fromkeys(exact_days))

    matched_subjects = {subject for _, subject in fuzzy_matches}
    if len(matched_subjects) == 1:
        matched_subject = next(iter(matched_subjects))
        return list(dict.fromkeys(day for day, subject in fuzzy_matches if subject == matched_subject))
    return []


def filter_assignment_days(
    days: List[str],
    target_day: str = "الكل",
) -> List[str]:
    if not target_day or target_day == "الكل":
        return list(days)
    return [day for day in days if day == target_day]


def parse_moodle_datetime(text: str) -> Optional[datetime]:
    """تحليل تواريخ Moodle العربية/الإنجليزية الشائعة."""
    text = clean_scalar(text)
    if not text or text in {"غير محدد", "-", "–", "لا يوجد"}:
        return None
    text = re.sub(
        r"^(الأحد|الإثنين|الاثنين|الثلاثاء|الأربعاء|الاربعاء|الخميس|الجمعة|السبت|"
        r"Sunday|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday)\s*[،,]?\s*",
        "",
        text,
        flags=re.I,
    ).strip(" ,،")
    months = {
        "يناير": 1,
        "فبراير": 2,
        "مارس": 3,
        "أبريل": 4,
        "ابريل": 4,
        "مايو": 5,
        "يونيو": 6,
        "يوليو": 7,
        "أغسطس": 8,
        "اغسطس": 8,
        "سبتمبر": 9,
        "أكتوبر": 10,
        "اكتوبر": 10,
        "نوفمبر": 11,
        "ديسمبر": 12,
        "january": 1,
        "february": 2,
        "march": 3,
        "april": 4,
        "may": 5,
        "june": 6,
        "july": 7,
        "august": 8,
        "september": 9,
        "october": 10,
        "november": 11,
        "december": 12,
    }
    m = re.search(
        r"(\d{1,2})\s+([^\s,،]+)\s+(\d{4})\s*[,،]?\s*(\d{1,2}):(\d{2})\s*(ص|م|am|pm)?",
        text,
        flags=re.I,
    )
    if m:
        day, mon_name, year, hour, minute, ampm = m.groups()
        mon = months.get(mon_name.lower()) or months.get(mon_name)
        if mon:
            h = int(hour)
            ap = (ampm or "").lower()
            if ap in {"م", "pm"} and h < 12:
                h += 12
            if ap in {"ص", "am"} and h == 12:
                h = 0
            try:
                return datetime(int(year), mon, int(day), h, int(minute))
            except ValueError:
                pass
    for fmt in (
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y",
        "%d-%m-%Y %H:%M",
        "%d-%m-%Y",
    ):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _detect_submission_capability(driver) -> Tuple[str, str]:
    """
    يرجع (قابل_للتسليم, ملاحظة).
    نعم = يظهر زر إضافة/تعديل تسليم.
    لا = مغلق أو منتهٍ أو لا يوجد إجراء.
    """
    notes: List[str] = []
    try:
        body = clean_scalar(driver.find_element(By.TAG_NAME, "body").text).lower()
    except Exception:
        body = ""

    closed_markers = (
        "انتهى موعد التسليم",
        "انتهى موعد",
        "مغلق للتسليم",
        "this assignment is closed",
        "closed for submissions",
        "closed for submission",
        "لا يمكن التسليم",
        "غير مسموح بالتسليم",
        "submissions are not allowed",
    )
    for marker in closed_markers:
        if marker in body:
            notes.append(marker)
            return "لا", " · ".join(notes[:2]) or "مغلق"

    submit_selectors = (
        "a[href*='editsubmission']",
        "button[data-action='editsubmission']",
        "input[name='edit']",
        "button[name='edit']",
        "a.btn[href*='mod/assign']",
    )
    for sel in submit_selectors:
        for el in driver.find_elements(By.CSS_SELECTOR, sel)[:4]:
            label = clean_scalar(el.text or el.get_attribute("value") or el.get_attribute("title") or "")
            href = clean_scalar(el.get_attribute("href") or "")
            low = f"{label} {href}".lower()
            if any(
                x in low
                for x in (
                    "إضافة تسليم",
                    "اضف تسليم",
                    "تعديل التسليم",
                    "editsubmission",
                    "edit submission",
                    "add submission",
                    "submit assignment",
                    "تسليم الواجب",
                )
            ):
                return "نعم", label or "إضافة تسليم"

    # نص الصفحة كاحتياط
    if any(x in body for x in ("إضافة تسليم", "تعديل التسليم", "add submission", "edit submission")):
        return "نعم", "زر التسليم ظاهر في الصفحة"
    return "لا", "لا يظهر إجراء تسليم"


def assignment_still_actionable(detail: Dict[str, str], now: Optional[datetime] = None) -> Tuple[bool, str]:
    """
    هل الواجب ما زال يحتاج تسليماً؟
    يستبعد: القديم قبل تاريخ الفحص، المسلَّم، المغلق، والمنتهي.
    """
    now = now or datetime.now()
    check_day = now.date() if hasattr(now, "date") else now
    status = clean_scalar(detail.get("حالة التسليم", ""))
    status_l = status.lower()
    body_note = clean_scalar(detail.get("ملاحظة القابلية", "")).lower()
    can_submit = clean_scalar(detail.get("قابل للتسليم", ""))
    combined = f"{status_l} {body_note}"

    # مسلَّم فعلياً
    submitted_markers = (
        "تم التسليم",
        "مسلمة",
        "مسلم",
        "مسلَّم",
        "للقييم",
        "للتقييم",
        "submitted for grading",
        "submitted",
        "تم التقييم",
        "graded",
        "مقيَّم",
        "مقيم",
    )
    if status and "لم يتم" not in status and "لا يوجد" not in status and "no submission" not in status_l:
        if any(m.lower() in status_l for m in submitted_markers):
            return False, "مُسلَّم مسبقاً"
    if any(m in status for m in ("مسلمة", "مسلم للتقييم", "مسلمة للتقييم")):
        return False, "مُسلَّم مسبقاً"

    close_dt = parse_moodle_datetime(detail.get("تاريخ الإغلاق", ""))
    due_dt = parse_moodle_datetime(detail.get("تاريخ الاستحقاق", ""))
    opened_dt = parse_moodle_datetime(detail.get("تاريخ نزول الواجب", ""))

    # واجب قديم: تارخ الاستحقاق قبل يوم الفحص
    if due_dt and due_dt.date() < check_day:
        return False, "واجب قديم قبل تاريخ الفحص"
    if close_dt and close_dt.date() < check_day:
        return False, "مغلق قبل تاريخ الفحص"

    if can_submit != "نعم":
        return False, clean_scalar(detail.get("ملاحظة القابلية", "")) or "غير قابل للتسليم الآن"

    closed_markers = (
        "انتهى موعد التسليم",
        "انتهى موعد",
        "مغلق للتسليم",
        "closed for submission",
        "closed for submissions",
        "this assignment is closed",
        "لا يمكن التسليم",
        "غير مسموح بالتسليم",
    )
    if any(m in combined for m in closed_markers):
        return False, "مغلق / منتهٍ"

    if close_dt and now > close_dt:
        return False, "تجاوز موعد الإغلاق"

    # بدون استحقاق: لا تعتمد واجباً نزل قبل أسبوع من الفحص (قديم بلا داعي)
    if not due_dt and opened_dt and opened_dt.date() < (check_day - timedelta(days=7)):
        return False, "نزول قديم بلا استحقاق حالي"

    needs = (
        not status
        or "لم يتم" in status
        or "لا يوجد تسليم" in status
        or "no submission" in status_l
        or "no attempt" in status_l
        or "مسودة" in status
        or "draft" in status_l
    )
    if needs and can_submit == "نعم":
        return True, "يحتاج تسليم"
    if can_submit == "نعم" and "مسلمة" not in status and "مسلم" not in status:
        return True, "يحتاج تسليم"
    return False, f"حالة غير قابلة: {status or 'غير معروفة'}"


def classify_assignment_detail(
    detail: Dict[str, str],
    now: Optional[datetime] = None,
) -> Tuple[str, str]:
    """Return a readable submission state and the underlying check reason."""
    actionable, reason = assignment_still_actionable(detail, now=now)
    status = clean_scalar(detail.get("حالة التسليم", "")).lower()

    if reason == "مُسلَّم مسبقاً":
        return "مُسلّم", reason
    if actionable:
        if "مسودة" in status or "draft" in status:
            return "مسودة تحتاج اعتماد", reason
        return "غير مسلّم - الموعد قائم", reason
    if reason in {
        "واجب قديم قبل تاريخ الفحص",
        "مغلق قبل تاريخ الفحص",
        "مغلق / منتهٍ",
        "تجاوز موعد الإغلاق",
    }:
        return "منتهي دون تسليم", reason
    if reason == "نزول قديم بلا استحقاق حالي":
        return "قديم دون موعد حالي", reason
    if reason == "غير قابل للتسليم الآن":
        return "غير متاح للتسليم", reason
    return "غير محدد", reason


def _transport_failure(exc: Exception) -> bool:
    """هل المتصفح/جلسة WebDriver سقطت فعلياً؟ (وليس مجرد بطء تحميل الصفحة)."""
    # TimeoutException لصفحة بطيئة ≠ سقوط المتصفح
    if isinstance(exc, TimeoutException):
        return False
    name = exc.__class__.__name__.lower()
    text = f"{name} {exc}".lower()
    hard = (
        "invalid session",
        "invalidsessionid",
        "chrome not reachable",
        "disconnected: not connected to devtools",
        "disconnected: unable to connect",
        "session deleted",
        "no such window",
        "target window already closed",
        "browsersession has been closed",
        "connection refused",
        "max retries exceeded",
        "failed to establish a new connection",
        "urllib3.exceptions",
        "remote end closed connection",
        "httpconnectionpool",
    )
    if any(m in text for m in hard):
        return True
    # WebDriverException مع انقطاع الجلسة فقط
    if "webdriverexception" in name and any(
        m in text for m in ("chrome not reachable", "disconnected", "invalid session")
    ):
        return True
    return False


def _driver_alive(driver) -> bool:
    """تحقق سريع أن جلسة المتصفح ما زالت حية."""
    if driver is None:
        return False
    try:
        _ = driver.current_url
        return True
    except Exception:
        return False


def _open_url(driver, url: str) -> None:
    try:
        driver.get(url)
    except TimeoutException:
        try:
            driver.execute_script("window.stop();")
        except Exception:
            pass


def ensure_university_login(driver, student: pd.Series, fast: bool = False) -> bool:
    """Establish the university session at /login before entering the LMS."""
    _open_url(driver, PLATFORM_SERVICES_URL)
    time.sleep(0.35 if fast else 0.8)
    current_url = _safe_current_url(driver).lower()
    if "/login" in current_url:
        return bool(login_student(driver, student, fast=fast))
    return urlparse(current_url).hostname == "platform.jazanu.edu.sa"


def _course_id(href: str) -> str:
    match = re.search(r"[?&]id=(\d+)", href)
    return match.group(1) if match else ""


def _dismiss_lms_blockers(driver) -> None:
    for sel in (
        "[data-action='remind']",
        "button[data-action='hide']",
        ".close[data-dismiss='modal']",
        "button.close",
    ):
        for el in driver.find_elements(By.CSS_SELECTOR, sel)[:2]:
            try:
                driver.execute_script("arguments[0].click();", el)
            except Exception:
                pass


def _in_lms_session(driver) -> bool:
    url = (driver.current_url or "").lower()
    return "/lms" in url and "login" not in url


def _click_first_matching(driver, xpath: str) -> bool:
    for el in driver.find_elements(By.XPATH, xpath):
        try:
            if not el.is_displayed():
                continue
            driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
            time.sleep(0.15)
            driver.execute_script("arguments[0].click();", el)
            return True
        except Exception:
            continue
    return False


def _enter_lms_from_services(driver) -> bool:
    """من صفحة الخدمات الإلكترونية: اضغط المنصة التعليمية أو أي بوابة LMS."""
    clicked = _click_first_matching(
        driver,
        "//a[contains(normalize-space(.), 'المنصة التعليمية') or contains(normalize-space(.), 'المنصه التعليمية')]",
    )
    if not clicked:
        clicked = _click_first_matching(
            driver,
            "//a[contains(@href,'login-lms') or contains(@href,'/lms') or contains(@href,'lms/')]",
        )
    if not clicked:
        # بطاقات/أزرار قد تكون بدون <a> ظاهر كنص فقط
        clicked = _click_first_matching(
            driver,
            "//*[self::button or self::div or self::span]"
            "[contains(normalize-space(.), 'المنصة التعليمية') or contains(normalize-space(.), 'المنصه التعليمية')]",
        )
    time.sleep(1.0)
    if _in_lms_session(driver):
        return True
    # بعض البوابات تفتح تبويباً جديداً
    try:
        handles = driver.window_handles
        if len(handles) > 1:
            driver.switch_to.window(handles[-1])
            time.sleep(0.5)
    except Exception:
        pass
    return _in_lms_session(driver)


def _click_jazanu_sso_on_lms_login(driver) -> bool:
    """إن ظهرت صفحة دخول LMS: اضغط التسجيل عبر منصة جازان لإكمال SSO."""
    url = (driver.current_url or "").lower()
    if "/lms" not in url or "login" not in url:
        return False
    clicked = _click_first_matching(
        driver,
        "//a[contains(normalize-space(.), 'التسجيل عن طريق منصة جازان') or "
        "contains(normalize-space(.), 'منصة جازان') or contains(@href,'login-lms')]"
        " | //button[contains(normalize-space(.), 'التسجيل عن طريق منصة جازان') or "
        "contains(normalize-space(.), 'منصة جازان')]",
    )
    if not clicked:
        clicked = _click_first_matching(
            driver,
            "//a[contains(normalize-space(.), 'OpenID') or contains(@href,'openid')]"
            " | //button[contains(normalize-space(.), 'OpenID')]",
        )
    if clicked:
        time.sleep(1.5)
        try:
            handles = driver.window_handles
            if len(handles) > 1:
                driver.switch_to.window(handles[-1])
        except Exception:
            pass
    return _in_lms_session(driver)


def navigate_to_lms(driver) -> bool:
    """
    المسار المطلوب:
    تسجيل الدخول → الخدمات الالكترونية (/platform) → المنصة التعليمية → لوحة الطالب.
    """
    _open_url(driver, PLATFORM_SERVICES_URL)
    time.sleep(1.0)
    # إن رُفضنا لصفحة الدخول: لا نكمل
    if "login" in (driver.current_url or "").lower() and "/lms" not in (driver.current_url or "").lower():
        return False

    if not _enter_lms_from_services(driver):
        # احتياط: SSO المباشر ثم جذر LMS
        _open_url(driver, LMS_LOGIN_URL)
        time.sleep(1.0)
        if not _in_lms_session(driver):
            _click_jazanu_sso_on_lms_login(driver)
        if not _in_lms_session(driver):
            _open_url(driver, LMS_ROOT_URL)
            time.sleep(0.8)
            if not _in_lms_session(driver):
                _click_jazanu_sso_on_lms_login(driver)

    if not _in_lms_session(driver):
        return False

    _open_url(driver, LMS_MY_COURSES_URL)
    time.sleep(1.0)
    _dismiss_lms_blockers(driver)
    if not _in_lms_session(driver):
        _click_jazanu_sso_on_lms_login(driver)
        if _in_lms_session(driver):
            _open_url(driver, LMS_MY_COURSES_URL)
            time.sleep(1.0)
            _dismiss_lms_blockers(driver)
    return _in_lms_session(driver)


def navigate_to_lms_fast(driver) -> bool:
    """مسار سريع للانضمام: يكفي تأكيد جلسة LMS دون فتح مقرراتي."""
    _open_url(driver, PLATFORM_SERVICES_URL)
    time.sleep(0.45)
    cur = (driver.current_url or "").lower()
    if "login" in cur and "/lms" not in cur:
        return False
    if _in_lms_session(driver):
        return True
    if not _enter_lms_from_services(driver):
        _open_url(driver, LMS_LOGIN_URL)
        time.sleep(0.55)
        if not _in_lms_session(driver):
            _click_jazanu_sso_on_lms_login(driver)
        if not _in_lms_session(driver):
            _open_url(driver, LMS_ROOT_URL)
            time.sleep(0.45)
            if not _in_lms_session(driver):
                _click_jazanu_sso_on_lms_login(driver)
    if _in_lms_session(driver):
        _dismiss_lms_blockers(driver)
        return True
    return False


def _safe_current_url(driver) -> str:
    try:
        return clean_scalar(driver.current_url)
    except Exception:
        try:
            driver.execute_script("window.stop();")
        except Exception:
            pass
        try:
            return clean_scalar(driver.current_url)
        except Exception:
            return ""


def open_assignment_in_lms(driver, assignment_url: str) -> bool:
    """
    افتح صفحة واجب بعد تأسيس جلسة LMS.
    إن ظهرت صفحة دخول Moodle يُضغط SSO ثم يُعاد فتح الرابط.
    """
    assignment_url = clean_scalar(assignment_url)
    if not assignment_url:
        return False

    def on_assign() -> bool:
        cur = _safe_current_url(driver).lower()
        return "mod/assign" in cur and "login" not in cur

    try:
        if not _in_lms_session(driver):
            if not navigate_to_lms(driver):
                if not navigate_to_lms_fast(driver):
                    return False

        _open_url(driver, assignment_url)
        time.sleep(0.5)
        try:
            driver.execute_script("window.stop();")
        except Exception:
            pass
        _dismiss_lms_blockers(driver)
        if on_assign():
            return True

        cur = _safe_current_url(driver).lower()
        if "login" in cur and "/lms" in cur:
            _click_jazanu_sso_on_lms_login(driver)
            time.sleep(0.5)
            if not _in_lms_session(driver):
                navigate_to_lms(driver)
            _open_url(driver, assignment_url)
            time.sleep(0.6)
            try:
                driver.execute_script("window.stop();")
            except Exception:
                pass
            _dismiss_lms_blockers(driver)
            if on_assign():
                return True

        if navigate_to_lms(driver):
            _open_url(driver, assignment_url)
            time.sleep(0.6)
            try:
                driver.execute_script("window.stop();")
            except Exception:
                pass
            _dismiss_lms_blockers(driver)
            return on_assign()
        return False
    except TimeoutException:
        try:
            driver.execute_script("window.stop();")
        except Exception:
            pass
        return on_assign()
    except Exception:
        return on_assign()


def _add_course(bucket: Dict[str, Dict[str, str]], course_id: str, course_name: str, course_url: str = "") -> None:
    course_id = clean_scalar(course_id)
    if not course_id or course_id == "1" or not course_id.isdigit():
        return
    if course_id in bucket:
        if course_name and (not bucket[course_id]["course_name"] or bucket[course_id]["course_name"] == "مقرر بدون اسم"):
            bucket[course_id]["course_name"] = course_name
        return
    bucket[course_id] = {
        "course_name": course_name or f"مقرر {course_id}",
        "course_url": course_url or f"https://platform.jazanu.edu.sa/lms/course/view.php?id={course_id}",
        "course_id": course_id,
    }


def collect_course_links(driver) -> List[Dict[str, str]]:
    """جمع مقررات الطالب من الروابط أو من قائمة تقويم المقررات (الأثبت على المنصة)."""
    links: Dict[str, Dict[str, str]] = {}

    selectors = (
        "a[href*='course/view.php']",
        "a.aalink[href*='course/view.php']",
        ".coursename a[href*='course/view.php']",
        ".course-info-container a[href*='course/view.php']",
        "[data-region='course-content'] a[href*='course/view.php']",
        ".course-listitem a[href*='course/view.php']",
        ".dashboard-card a[href*='course/view.php']",
        "table a[href*='course/view.php']",
        ".course-name a",
    )
    for sel in selectors:
        for anchor in driver.find_elements(By.CSS_SELECTOR, sel):
            href = clean_scalar(anchor.get_attribute("href"))
            course_id = _course_id(href)
            text = _shorten(anchor.text, 120) or _shorten(anchor.get_attribute("title") or "", 120)
            _add_course(links, course_id, text, href)

    # قائمة تقويم Moodle تحتوي معرّفات المقررات حتى لو لم تُحمَّل بطاقات «مقرراتي» عبر AJAX
    for option in driver.find_elements(
        By.CSS_SELECTOR,
        "select.cal_courses_flt option, select[name='course'] option, select[id*='calendar-course-filter'] option",
    ):
        value = clean_scalar(option.get_attribute("value"))
        label = _shorten(option.text, 120)
        if value == "1" or "كل المقررات" in label:
            continue
        _add_course(links, value, label)

    # صفحات الدرجات أحياناً تعرض روابط المقررات مباشرة
    for row_link in driver.find_elements(By.CSS_SELECTOR, "table a[href*='course/view.php'], .course-name a"):
        href = clean_scalar(row_link.get_attribute("href"))
        _add_course(links, _course_id(href), _shorten(row_link.text, 120), href)

    # احتياط قوي: استخراج المعرفات من مصدر الصفحة (AJAX/JSON) إن لم تظهر البطاقات بعد
    if not links:
        try:
            src = driver.page_source or ""
        except Exception:
            src = ""
        for cid in set(re.findall(r"course/view\.php\?id=(\d+)", src)):
            if cid == "1":
                continue
            _add_course(links, cid, f"مقرر {cid}")
        for cid, fullname in re.findall(r'"id"\s*:\s*(\d+)\s*,\s*"fullname"\s*:\s*"([^"]+)"', src):
            if cid == "1":
                continue
            name = fullname.encode("utf-8").decode("unicode_escape", errors="ignore") if "\\" in fullname else fullname
            _add_course(links, cid, _shorten(name, 120))

    return list(links.values())


def _try_open_mycourses_views(driver) -> None:
    """نقر عناصر شائعة لإظهار قائمة المقررات إن كانت مخفية."""
    for sel in (
        "a[href*='my/courses.php']",
        "[data-action='view-courses']",
        "a[data-key='mycourses']",
        "a[href*='view_courses']",
    ):
        for el in driver.find_elements(By.CSS_SELECTOR, sel)[:2]:
            try:
                if el.is_displayed():
                    driver.execute_script("arguments[0].click();", el)
                    time.sleep(0.35)
            except Exception:
                pass
    try:
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight * 0.4);")
    except Exception:
        pass


def wait_for_courses(driver, timeout: float = 22.0) -> List[Dict[str, str]]:
    deadline = time.monotonic() + max(0.0, timeout)

    def courses_ready(current_driver):
        try:
            _dismiss_lms_blockers(current_driver)
            return collect_course_links(current_driver) or False
        except StaleElementReferenceException:
            return False

    def wait_on_current_page(budget: float) -> List[Dict[str, str]]:
        if budget <= 0:
            return []
        try:
            return WebDriverWait(
                driver,
                budget,
                poll_frequency=0.25,
            ).until(courses_ready)
        except TimeoutException:
            return []

    _try_open_mycourses_views(driver)
    initial_budget = min(max(0.0, timeout * 0.55), max(0.0, deadline - time.monotonic()))
    courses = wait_on_current_page(initial_budget)
    if courses:
        return courses

    fallback_urls = (
        LMS_COURSES_PAGE_URL,
        LMS_MY_COURSES_URL,
        LMS_GRADE_OVERVIEW_URL,
    )
    visited_urls = {(driver.current_url or "").rstrip("/").lower()}
    for index, url in enumerate(fallback_urls):
        if time.monotonic() >= deadline:
            break
        normalized_url = url.rstrip("/").lower()
        if normalized_url in visited_urls:
            continue
        visited_urls.add(normalized_url)
        _open_url(driver, url)
        _dismiss_lms_blockers(driver)
        _try_open_mycourses_views(driver)

        remaining = max(0.0, deadline - time.monotonic())
        remaining_fallbacks = len(fallback_urls) - index
        courses = wait_on_current_page(remaining / max(1, remaining_fallbacks))
        if courses:
            return courses
    return []


def open_course_assignments(driver, course_id: str) -> bool:
    """فتح صفحة واجبات المقرر مباشرة. ترجع True إذا وصلت لصفحة الواجبات."""
    _open_url(driver, LMS_ASSIGNMENTS_URL.format(course_id=course_id))
    url = (driver.current_url or "").lower()
    return "mod/assign" in url or "assign/index" in url


def wait_for_assignment_list(driver, timeout: float = 8.0) -> bool:
    """Wait for assignment content or an explicit empty-state marker."""
    def content_ready(current_driver) -> bool:
        try:
            if current_driver.find_elements(
                By.CSS_SELECTOR,
                "table.generaltable, table.mod_index, a[href*='assign/view.php']",
            ):
                return True
            body_text = clean_scalar(
                current_driver.find_element(By.TAG_NAME, "body").text
            ).lower()
            return any(marker in body_text for marker in ASSIGNMENT_EMPTY_MARKERS)
        except StaleElementReferenceException:
            return False

    try:
        WebDriverWait(
            driver,
            max(0.1, timeout),
            poll_frequency=0.15,
        ).until(content_ready)
        return True
    except TimeoutException:
        return False


def _table_header_map(table) -> Dict[str, int]:
    headers = []
    for th in table.find_elements(By.CSS_SELECTOR, "thead th, tr th"):
        headers.append(clean_scalar(th.text).lower())
    mapping: Dict[str, int] = {}
    for idx, header in enumerate(headers):
        if any(k in header for k in ("واجب", "نشاط", "assignment", "name")) and "قسم" not in header:
            mapping.setdefault("name", idx)
        elif any(k in header for k in ("استحقاق", "due")):
            mapping.setdefault("due", idx)
        elif any(k in header for k in ("تسليم", "submission")):
            mapping.setdefault("submission", idx)
        elif any(k in header for k in ("درجة", "grade")):
            mapping.setdefault("grade", idx)
        elif any(k in header for k in ("قسم", "section")):
            mapping.setdefault("section", idx)
    return mapping


def parse_assignments_page(driver) -> Dict[str, Any]:
    """قراءة الواجبات من جدول صفحة المقرر مع تاريخ الاستحقاق وحالة التسليم."""
    page_text = clean_scalar(driver.find_element(By.TAG_NAME, "body").text)
    low_text = page_text.lower()
    assignment_rows: List[Dict[str, str]] = []
    seen = set()

    for table in driver.find_elements(By.CSS_SELECTOR, "table.generaltable, table.mod_index, table"):
        header_map = _table_header_map(table)
        if "name" not in header_map and not table.find_elements(By.CSS_SELECTOR, "a[href*='assign/view.php']"):
            continue
        for tr in table.find_elements(By.CSS_SELECTOR, "tbody tr, tr"):
            cells = tr.find_elements(By.TAG_NAME, "td")
            if not cells:
                continue
            link = None
            for anchor in tr.find_elements(By.CSS_SELECTOR, "a[href*='assign/view.php']"):
                link = anchor
                break
            name = _shorten(link.text if link is not None else "", 180)
            href = clean_scalar(link.get_attribute("href")) if link is not None else ""
            if not name and "name" in header_map and header_map["name"] < len(cells):
                name = _shorten(cells[header_map["name"]].text, 180)
            if not name or name in seen or name in {"الواجبات", "واجبات"}:
                continue
            seen.add(name)
            due = ""
            submission = ""
            grade = ""
            section = ""
            if "due" in header_map and header_map["due"] < len(cells):
                due = clean_scalar(cells[header_map["due"]].text)
            if "submission" in header_map and header_map["submission"] < len(cells):
                submission = clean_scalar(cells[header_map["submission"]].text)
            if "grade" in header_map and header_map["grade"] < len(cells):
                grade = clean_scalar(cells[header_map["grade"]].text)
            if "section" in header_map and header_map["section"] < len(cells):
                section = clean_scalar(cells[header_map["section"]].text)
            if due in {"-", "–"}:
                due = "غير محدد"
            assignment_rows.append(
                {
                    "اسم الواجب": name,
                    "رابط الواجب": href,
                    "تاريخ الاستحقاق": due,
                    "حالة التسليم": submission,
                    "الدرجة": grade,
                    "قسم المقرر": section,
                }
            )

    if not assignment_rows:
        for anchor in driver.find_elements(By.CSS_SELECTOR, "a[href*='assign/view.php']"):
            text = _shorten(anchor.text, 180)
            href = clean_scalar(anchor.get_attribute("href"))
            if not text or text in seen or text in {"الواجبات", "واجبات"}:
                continue
            seen.add(text)
            assignment_rows.append(
                {
                    "اسم الواجب": text,
                    "رابط الواجب": href,
                    "تاريخ الاستحقاق": "",
                    "حالة التسليم": "",
                    "الدرجة": "",
                    "قسم المقرر": "",
                }
            )

    opened = (
        "mod/assign" in (driver.current_url or "").lower()
        or bool(assignment_rows)
        or any(
            marker in page_text or marker in low_text
            for marker in ASSIGNMENT_EMPTY_MARKERS
        )
        or "نشاط الواجب" in page_text
        or "assignment" in low_text
    )
    return {
        "opened": opened,
        "assignments": assignment_rows,
        "empty": any(
            marker in page_text or marker in low_text
            for marker in ASSIGNMENT_EMPTY_MARKERS
        ),
    }


def _extract_course_fullname(driver, fallback: str = "") -> str:
    for anchor in driver.find_elements(By.CSS_SELECTOR, "ol.breadcrumb a[href*='course/view.php']"):
        title = clean_scalar(anchor.get_attribute("title"))
        text = clean_scalar(anchor.text)
        if title:
            # مثال: شعبة - 043 - مدخل إلى إدارة الموارد البشرية - دبلوم ...
            parts = [p.strip() for p in re.split(r"\s*-\s*", title) if p.strip()]
            for part in parts:
                if part.startswith("شعبة") or part.isdigit() or "دبلوم" in part:
                    continue
                if len(part) >= 4:
                    return part
            return title
        if text and not text.startswith("001") and len(text) > 4:
            return text
    return fallback


def _parse_activity_dates(driver) -> Dict[str, str]:
    opened = ""
    due = ""
    closes = ""
    for el in driver.find_elements(By.CSS_SELECTOR, ".activity-dates, [data-region='activity-dates']"):
        text = clean_scalar(el.text)
        for line in text.splitlines():
            line = clean_scalar(line)
            low = line.lower()
            if line.startswith("فتحت") or "opened" in low:
                opened = re.sub(r"^(فتحت|Opened)\s*:?\s*", "", line, flags=re.I).strip(" :")
            elif "استحقاق" in line or "due" in low:
                due = re.sub(r"^(تاريخ الاستحقاق|Due)\s*:?\s*", "", line, flags=re.I).strip(" :")
            elif line.startswith("تغلق") or "closes" in low or "إغلاق" in line:
                closes = re.sub(r"^(تغلق|Closes|موعد الإغلاق)\s*:?\s*", "", line, flags=re.I).strip(" :")
    return {"تاريخ نزول الواجب": opened, "تاريخ الاستحقاق": due, "تاريخ الإغلاق": closes}


def _assignment_attachment_links(driver) -> List[str]:
    links: List[str] = []
    seen = set()
    scopes = driver.find_elements(By.CSS_SELECTOR, "#intro, .activity-description, .generalbox, .box.generalbox")
    roots = scopes or [driver.find_element(By.TAG_NAME, "body")]
    for root in roots:
        for anchor in root.find_elements(By.CSS_SELECTOR, "a[href]"):
            href = clean_scalar(anchor.get_attribute("href"))
            text = clean_scalar(anchor.text)
            if not href or href in seen:
                continue
            if any(x in href for x in ("pluginfile.php", "forcedownload=1", "/mod/resource/view.php", "/mod/folder/view.php")):
                seen.add(href)
                label = text or "مرفق"
                links.append(f"{label} | {href}")
    return links


def _assignment_description(driver) -> str:
    for sel in ("#intro .no-overflow", "#intro", ".activity-description"):
        for el in driver.find_elements(By.CSS_SELECTOR, sel):
            text = clean_scalar(el.text)
            if text:
                return _shorten(text, 800)
    return ""


def enrich_assignment_details(driver, course: Dict[str, str], assignment: Dict[str, str]) -> Dict[str, str]:
    """فتح صفحة الواجب واستخراج تاريخ النزول، الوصف، الروابط، واسم المادة."""
    href = clean_scalar(assignment.get("رابط الواجب", ""))
    detail = {
        "رمز المقرر": course.get("course_name", ""),
        "اسم المادة": course.get("course_name", ""),
        "معرّف المقرر": course.get("course_id", ""),
        "اسم الواجب": assignment.get("اسم الواجب", ""),
        "قسم المقرر": assignment.get("قسم المقرر", ""),
        "تاريخ نزول الواجب": "",
        "تاريخ الاستحقاق": assignment.get("تاريخ الاستحقاق", "") or "غير محدد",
        "تاريخ الإغلاق": "",
        "حالة التسليم": assignment.get("حالة التسليم", ""),
        "الدرجة": assignment.get("الدرجة", ""),
        "قابل للتسليم": "",
        "ملاحظة القابلية": "",
        "سبب الاستبعاد": "",
        "رابط الواجب": href,
        "رابط التحميل": "",
        "وصف الواجب": "",
    }
    if not href:
        detail["رابط التحميل"] = ""
        detail["قابل للتسليم"] = "لا"
        detail["ملاحظة القابلية"] = "لا يوجد رابط واجب"
        return detail

    _open_url(driver, href)
    _dismiss_lms_blockers(driver)

    detail["اسم المادة"] = _extract_course_fullname(driver, course.get("course_name", ""))
    dates = _parse_activity_dates(driver)
    if dates.get("تاريخ نزول الواجب"):
        detail["تاريخ نزول الواجب"] = dates["تاريخ نزول الواجب"]
    if dates.get("تاريخ الاستحقاق"):
        detail["تاريخ الاستحقاق"] = dates["تاريخ الاستحقاق"]
    if dates.get("تاريخ الإغلاق"):
        detail["تاريخ الإغلاق"] = dates["تاريخ الإغلاق"]

    # حالة التسليم من جدول الملخص إن وُجد
    for row in driver.find_elements(By.CSS_SELECTOR, ".submissionstatustable tr, .submissionsummarytable tr"):
        th = clean_scalar(row.find_element(By.TAG_NAME, "th").text) if row.find_elements(By.TAG_NAME, "th") else ""
        td = clean_scalar(row.find_element(By.TAG_NAME, "td").text) if row.find_elements(By.TAG_NAME, "td") else ""
        if "حالة التسليم" in th and td:
            detail["حالة التسليم"] = td
        elif "حالة التقييم" in th and td and not detail.get("الدرجة"):
            detail["الدرجة"] = td

    can_submit, note = _detect_submission_capability(driver)
    detail["قابل للتسليم"] = can_submit
    detail["ملاحظة القابلية"] = note

    detail["وصف الواجب"] = _assignment_description(driver)
    attachments = _assignment_attachment_links(driver)
    if attachments:
        detail["رابط التحميل"] = "\n".join(attachments)
    if not detail["رابط الواجب"]:
        detail["رابط الواجب"] = href
    return detail


def _join_unique(values: List[str], sep: str = "\n") -> str:
    seen = set()
    ordered: List[str] = []
    for value in values:
        text = clean_scalar(value)
        if not text or text in seen:
            continue
        seen.add(text)
        ordered.append(text)
    return sep.join(ordered)


def _check_student_assignments_once(
    driver,
    student: pd.Series,
    options: AssignmentCheckOptions,
) -> Dict[str, Any]:
    """Login as one student and inspect LMS assignments with rich details."""
    result: Dict[str, Any] = {
        "اسم الطالب": student_display_name(student),
        "الرقم الجامعي": student_academic_id(student),
        "رقم الهوية": clean_scalar(student.get("رقم الهوية", "")),
        "التخصص": clean_scalar(student.get("التخصص", "")),
        "الشعبة": clean_scalar(student.get("الشعبة", "")),
        "حالة الدخول": "لم يبدأ",
        "حالة الفحص": "لم يبدأ",
        "يوجد واجبات": "",
        "عدد الواجبات": 0,
        "اسم المادة": "",
        "اسم الواجب": "",
        "تاريخ نزول الواجب": "",
        "تاريخ الاستحقاق": "",
        "رابط الواجب": "",
        "رابط التحميل": "",
        "حالة التسليم": "",
        "وصف الواجب": "",
        "التفاصيل": "",
        "صورة الإثبات": "",
        "_assignment_rows": [],
    }

    try:
        # دخول أوثق أولاً — المسار السريع أحياناً يترك جلسة ناقصة فلا تظهر المقررات
        logged_in, login_reason = login_student_with_status(driver, student, fast=False)
        if not logged_in and "staleelementreferenceexception" in login_reason.lower():
            raise StaleElementReferenceException(login_reason)
        if not logged_in and is_browser_unresponsive_reason(login_reason):
            result["حالة الدخول"] = "تعذر الاتصال بالمتصفح"
            result["حالة الفحص"] = (
                "توقف المتصفح أثناء تسجيل الدخول؛ ستُعاد المحاولة بعد تشغيله مجددًا."
            )
            return result
        if not logged_in:
            logged_in, login_reason = login_student_with_status(driver, student, fast=True)
            if not logged_in and "staleelementreferenceexception" in login_reason.lower():
                raise StaleElementReferenceException(login_reason)
        if not logged_in:
            if is_browser_unresponsive_reason(login_reason):
                result["حالة الدخول"] = "تعذر الاتصال بالمتصفح"
                result["حالة الفحص"] = (
                    "توقف المتصفح أثناء تسجيل الدخول؛ ستُعاد المحاولة بعد تشغيله مجددًا."
                )
            else:
                result["حالة الدخول"] = "فشل تسجيل الدخول"
                result["حالة الفحص"] = login_reason or "لم يتم الفحص"
            return result

        result["حالة الدخول"] = "تم الدخول"
        try:
            lms_ok = bool(navigate_to_lms(driver))
        except Exception:
            lms_ok = False
        if not lms_ok:
            try:
                lms_ok = bool(navigate_to_lms_fast(driver))
            except Exception:
                lms_ok = False

        if not lms_ok:
            result["حالة الفحص"] = "تعذر فتح المنصة التعليمية"
            return result

        courses = wait_for_courses(driver, timeout=12.0)
        if not courses:
            result["حالة الفحص"] = "لم يتم العثور على مقررات"
            return result

        section = clean_scalar(student.get("الشعبة", ""))
        section_courses = filter_courses_for_section(courses, section)
        if not section_courses:
            result["يوجد واجبات"] = "لا"
            result["حالة الفحص"] = (
                f"لا توجد مقررات لشعبة {section or '؟'} "
                f"(وُجد {len(courses)} مقرر لشعب أخرى)"
            )
            return result

        check_now = datetime.now()
        raw_check = clean_scalar(getattr(options, "check_date", "") or "")
        if raw_check:
            try:
                check_now = datetime.strptime(raw_check[:10], "%Y-%m-%d")
            except ValueError:
                pass

        allowed_subjects: List[str] = []
        subjects_map = getattr(options, "section_subjects", None) or {}
        day_subjects_map = getattr(options, "section_subjects_by_day", None) or {}
        if isinstance(subjects_map, dict) and section:
            allowed_subjects = list(subjects_map.get(section, []) or [])
            if not allowed_subjects:
                try:
                    allowed_subjects = list(subjects_map.get(str(int(section)), []) or [])
                except ValueError:
                    pass
        subjects_by_day: Dict[str, List[str]] = {}
        if isinstance(day_subjects_map, dict) and section:
            subjects_by_day = day_subjects_map.get(section, {}) or {}
            if not subjects_by_day:
                try:
                    subjects_by_day = day_subjects_map.get(str(int(section)), {}) or {}
                except ValueError:
                    pass

        detailed_rows: List[Dict[str, str]] = []
        skipped_rows: List[Dict[str, str]] = []
        actionable_rows: List[Dict[str, str]] = []
        opened_pages = 0
        for course in section_courses:
            # تأكيد إضافي: رمز المقرر ينتهي برقم الشعبة
            if section and not course_matches_section(course.get("course_name", ""), section):
                continue
            assignment_page_opened = open_course_assignments(driver, course["course_id"])
            if assignment_page_opened:
                opened_pages += 1
                if not wait_for_assignment_list(
                    driver,
                    timeout=max(
                        0.2,
                        float(getattr(options, "page_wait_seconds", 8.0) or 8.0),
                    ),
                ):
                    raise TimeoutException("لم تظهر قائمة الواجبات بعد فتح صفحة المقرر")
            parsed = parse_assignments_page(driver)
            if parsed.get("opened"):
                opened_pages = max(opened_pages, 1)
            for assignment in parsed.get("assignments", []):
                detail = enrich_assignment_details(driver, course, assignment)
                subject = detail.get("اسم المادة", "") or detail.get("رمز المقرر", "")
                if subjects_by_day:
                    matched_days = assignment_days_for_subject(subject, subjects_by_day)
                    days = matched_days or ["غير محدد اليوم"]
                elif allowed_subjects and not subject_matches_day_courses(subject, allowed_subjects):
                    detail["سبب الاستبعاد"] = "ليست من مواد النطاق المحدد لهذه الشعبة"
                    skipped_rows.append(detail)
                    continue
                else:
                    days = ["غير محدد اليوم"]
                if options.target_day and options.target_day != "الكل":
                    days = filter_assignment_days(days, options.target_day)
                    if not days:
                        continue

                state, reason = classify_assignment_detail(detail, now=check_now)
                for day in days:
                    day_detail = dict(detail)
                    day_detail["اليوم"] = day
                    day_detail["حالة الفحص"] = state
                    if day == "غير محدد اليوم" and subjects_by_day:
                        day_detail["سبب الاستبعاد"] = "تعذّر ربط مادة الواجب بيوم محدد من الجدول"
                    else:
                        day_detail["سبب الاستبعاد"] = "" if state.startswith("غير مسلّم") or state.startswith("مسودة") else reason
                    detailed_rows.append(day_detail)
                    if state.startswith("غير مسلّم") or state.startswith("مسودة"):
                        actionable_rows.append(day_detail)
                    elif day_detail["سبب الاستبعاد"]:
                        skipped_rows.append(day_detail)

        if not opened_pages:
            result["حالة الفحص"] = "تعذر فتح صفحة الواجبات"
            return result

        result["_assignment_rows"] = detailed_rows
        result["_actionable_assignment_rows"] = actionable_rows
        result["_skipped_assignment_rows"] = skipped_rows
        result["يوجد واجبات"] = "نعم" if actionable_rows else "لا"
        result["عدد الواجبات"] = len(actionable_rows)
        result["عدد الواجبات المفحوصة"] = len(detailed_rows)
        result["عدد الواجبات المسلّمة"] = sum(row["حالة الفحص"] == "مُسلّم" for row in detailed_rows)
        result["عدد الواجبات المنتهية دون تسليم"] = sum(
            row["حالة الفحص"] == "منتهي دون تسليم" for row in detailed_rows
        )
        if detailed_rows:
            result["اسم المادة"] = _join_unique([r.get("اسم المادة", "") for r in detailed_rows])
            result["اسم الواجب"] = _join_unique([r.get("اسم الواجب", "") for r in detailed_rows])
            result["تاريخ نزول الواجب"] = _join_unique([r.get("تاريخ نزول الواجب", "") for r in detailed_rows])
            result["تاريخ الاستحقاق"] = _join_unique([r.get("تاريخ الاستحقاق", "") for r in detailed_rows])
            result["رابط الواجب"] = _join_unique([r.get("رابط الواجب", "") for r in detailed_rows])
            result["رابط التحميل"] = _join_unique([r.get("رابط التحميل", "") for r in detailed_rows])
            result["حالة التسليم"] = _join_unique([r.get("حالة التسليم", "") for r in detailed_rows])
            result["وصف الواجب"] = _join_unique([r.get("وصف الواجب", "") for r in detailed_rows], sep="\n---\n")
            result["التفاصيل"] = "\n\n".join(
                (
                    f"المادة: {r.get('اسم المادة', '')}\n"
                    f"الواجب: {r.get('اسم الواجب', '')}\n"
                    f"نزل في: {r.get('تاريخ نزول الواجب', '') or 'غير ظاهر'}\n"
                    f"الاستحقاق: {r.get('تاريخ الاستحقاق', '') or 'غير محدد'}\n"
                    f"رابط الواجب: {r.get('رابط الواجب', '')}\n"
                    f"رابط التحميل: {r.get('رابط التحميل', '')}\n"
                    f"حالة التسليم: {r.get('حالة التسليم', '')}\n"
                    f"الوصف: {r.get('وصف الواجب', '')}"
                )
                for r in detailed_rows[:20]
            )
            result["حالة الفحص"] = (
                f"شعبة {section}: {len(actionable_rows)} يحتاج تسليم، "
                f"{result['عدد الواجبات المسلّمة']} مُسلّم، "
                f"{result['عدد الواجبات المنتهية دون تسليم']} منتهي دون تسليم"
            )
        else:
            if skipped_rows:
                reasons = _join_unique([r.get("سبب الاستبعاد", "") for r in skipped_rows], sep=" · ")
                result["حالة الفحص"] = (
                    f"لا يوجد واجب يحتاج تسليم لشعبة {section}: {reasons}"
                )
            else:
                if options.target_day and options.target_day != "الكل":
                    result["حالة الفحص"] = f"لا توجد واجبات مطابقة ليوم {options.target_day} لشعبة {section}"
                else:
                    result["حالة الفحص"] = f"تم فتح مقررات شعبة {section} ولا توجد واجبات"
        return result

    except StaleElementReferenceException as exc:
        result["يوجد واجبات"] = ""
        result["حالة الفحص"] = (
            "تغيّرت عناصر الصفحة أثناء الفحص؛ ستتم إعادة المحاولة مرة واحدة."
        )
        result["_retry_stale_element"] = True
        result["_stale_element_error"] = readable_error(exc)
        return result
    except Exception as exc:
        if _transport_failure(exc):
            result["حالة الدخول"] = "تعذر الاتصال بالمتصفح"
            result["حالة الفحص"] = "المتصفح توقف، وسيُعاد تشغيله للطالب التالي"
            return result
        if result["حالة الدخول"] == "لم يبدأ":
            result["حالة الدخول"] = "فشل تسجيل الدخول"
        result["يوجد واجبات"] = ""
        result["حالة الفحص"] = f"لم يكتمل الفحص: {readable_error(exc)}"
        try:
            dump_debug_files(
                driver,
                f"assignment_error_{result['الشعبة']}_{result['الرقم الجامعي']}",
                save_image=False,
            )
        except Exception:
            pass
        return result


def check_student_assignments(
    driver,
    student: pd.Series,
    options: AssignmentCheckOptions,
) -> Dict[str, Any]:
    """Retry a student's scan once when the LMS replaces elements during inspection."""
    result = _check_student_assignments_once(driver, student, options)
    if not result.pop("_retry_stale_element", False):
        result.pop("_stale_element_error", None)
        return result

    time.sleep(0.5)
    result = _check_student_assignments_once(driver, student, options)
    if result.pop("_retry_stale_element", False):
        stale_error = result.pop("_stale_element_error", "")
        result["حالة الفحص"] = (
            "لم يكتمل الفحص بعد إعادة المحاولة؛ استمرت المنصة في تحديث عناصر الصفحة"
            + (f": {stale_error}" if stale_error else ".")
        )
    else:
        result.pop("_stale_element_error", None)
    return result


def flatten_assignment_details(results: List[Dict[str, Any]]) -> pd.DataFrame:
    """صف لكل واجب مع بيانات الطالب والشعبة."""
    rows: List[Dict[str, str]] = []
    for result in results:
        base = {
            "الشعبة": result.get("الشعبة", ""),
            "اسم الطالب": result.get("اسم الطالب", ""),
            "الرقم الجامعي": result.get("الرقم الجامعي", ""),
            "التخصص": result.get("التخصص", ""),
        }
        details = result.get("_assignment_rows") or []
        if not details:
            continue
        for detail in details:
            rows.append({**base, **{k: v for k, v in detail.items()}})
    columns = [
        "اليوم",
        "الشعبة",
        "اسم الطالب",
        "الرقم الجامعي",
        "التخصص",
        "اسم المادة",
        "رمز المقرر",
        "اسم الواجب",
        "تاريخ نزول الواجب",
        "تاريخ الاستحقاق",
        "تاريخ الإغلاق",
        "حالة التسليم",
        "حالة الفحص",
        "مصدر الحالة",
        "سبب الاستبعاد",
        "قابل للتسليم",
        "الدرجة",
        "رابط الواجب",
        "رابط التحميل",
        "وصف الواجب",
        "قسم المقرر",
        "معرّف المقرر",
    ]
    if not rows:
        return pd.DataFrame(columns=columns)
    df = pd.DataFrame(rows)
    for col in columns:
        if col not in df.columns:
            df[col] = ""
    return df[columns]


def summarize_assignment_details(details_df: pd.DataFrame) -> pd.DataFrame:
    columns = [
        "اليوم",
        "الشعبة",
        "اسم الطالب",
        "الرقم الجامعي",
        "الواجبات المفحوصة",
        "تحتاج تسليم",
        "مُسلّمة",
        "منتهية دون تسليم",
        "تحتاج مراجعة",
        "حالة الطالب",
    ]
    if details_df is None or details_df.empty:
        return pd.DataFrame(columns=columns)

    rows = []
    group_columns = ["اليوم", "الشعبة"]
    group_columns.extend(
        column
        for column in ("اسم الطالب", "الرقم الجامعي")
        if column in details_df.columns
    )
    for group_key, group in details_df.groupby(group_columns, dropna=False, sort=False):
        day, section = group_key[:2]
        states = group.get("حالة الفحص", pd.Series(index=group.index, dtype=str)).map(clean_scalar)
        actionable = states.str.startswith(("غير مسلّم", "مسودة"))
        submitted = states == "مُسلّم"
        expired = states == "منتهي دون تسليم"
        review = ~(actionable | submitted | expired)
        if actionable.any():
            section_state = "يحتاج متابعة"
        elif review.any():
            section_state = "تحتاج مراجعة"
        elif expired.any():
            section_state = "انتهى دون تسليم"
        elif submitted.any():
            section_state = "مُسلّمة"
        else:
            section_state = "لا توجد واجبات"
        rows.append(
            {
                "اليوم": clean_scalar(day),
                "الشعبة": clean_scalar(section),
                "اسم الطالب": clean_scalar(group.iloc[0].get("اسم الطالب", "")),
                "الرقم الجامعي": clean_scalar(group.iloc[0].get("الرقم الجامعي", "")),
                "الواجبات المفحوصة": len(group),
                "تحتاج تسليم": int(actionable.sum()),
                "مُسلّمة": int(submitted.sum()),
                "منتهية دون تسليم": int(expired.sum()),
                "تحتاج مراجعة": int(review.sum()),
                "حالة الطالب": section_state,
            }
        )
    return pd.DataFrame(rows, columns=columns)


def _assignment_needs_followup(result: Dict[str, Any]) -> bool:
    return bool(result.get("_actionable_assignment_rows"))


def _student_result_key(record: Dict[str, Any] | pd.Series) -> tuple[str, str]:
    return student_record_key(record)


def _inferred_assignment_result(
    student: pd.Series,
    source: Dict[str, Any],
    needs_followup: bool,
) -> Dict[str, Any]:
    source_name = student_display_name(pd.Series(source))
    result = {
        key: value
        for key, value in source.items()
        if not key.startswith("_")
    }
    result.update(
        {
            "اسم الطالب": student_display_name(student),
            "الرقم الجامعي": student_academic_id(student),
            "رقم الهوية": clean_scalar(student.get("رقم الهوية", "")),
            "التخصص": clean_scalar(student.get("التخصص", "")),
            "الشعبة": clean_scalar(student.get("الشعبة", "")),
            "حالة الدخول": "لم يُفحص",
            "حالة الفحص": (
                f"مستنتج: {'يحتاج متابعة' if needs_followup else 'لا تظهر حاجة متابعة'} "
                f"وفق فحص {source_name}؛ لم يُفحص هذا الحساب"
            ),
            "يوجد واجبات": "نعم" if needs_followup else "لا",
        }
    )

    for key in (
        "_assignment_rows",
        "_actionable_assignment_rows",
        "_skipped_assignment_rows",
    ):
        result[key] = []
        for detail in source.get(key, []) or []:
            inferred_detail = dict(detail)
            inferred_detail.update(
                {
                    "اسم الطالب": result["اسم الطالب"],
                    "الرقم الجامعي": result["الرقم الجامعي"],
                    "الشعبة": result["الشعبة"],
                    "مصدر الحالة": f"مستنتجة من فحص {source_name}",
                }
            )
            result[key].append(inferred_detail)
    return result


def run_assignment_checks(
    students_df: pd.DataFrame,
    options: AssignmentCheckOptions,
    progress_callback: Optional[ProgressCallback] = None,
) -> pd.DataFrame:
    """Run assignment checks for the selected students and return a report DataFrame."""
    target_df = students_df.copy().reset_index(drop=True)
    if options.max_students:
        target_df = target_df.head(options.max_students)

    results: List[Dict[str, Any]] = []
    driver = None
    total = len(target_df)
    dns_error = platform_dns_error()
    if dns_error:
        for index, (_, student) in enumerate(target_df.iterrows(), start=1):
            results.append(
                {
                    "اسم الطالب": student_display_name(student),
                    "الرقم الجامعي": student_academic_id(student),
                    "رقم الهوية": clean_scalar(student.get("رقم الهوية", "")),
                    "التخصص": clean_scalar(student.get("التخصص", "")),
                    "الشعبة": clean_scalar(student.get("الشعبة", "")),
                    "حالة الدخول": "تعذر حل DNS",
                    "حالة الفحص": f"أُوقف قبل تسجيل الدخول: {dns_error}",
                    "يوجد واجبات": "",
                    "عدد الواجبات": 0,
                    "عدد الواجبات المفحوصة": 0,
                    "عدد الواجبات المسلّمة": 0,
                    "عدد الواجبات المنتهية دون تسليم": 0,
                }
            )
            if progress_callback:
                progress_callback(index, total, results[-1])
        summary_df = pd.DataFrame(results)
        summary_df.attrs["assignment_details"] = flatten_assignment_details([])
        return summary_df

    if getattr(options, "use_fast_engine", True):
        try:
            from fast_lms_engine import run_fast_checks
            from student_scan import select_students_for_scan

            candidates_df = select_students_for_scan(target_df, options.student_selection_mode)
            sum_df, assign_df, _ = run_fast_checks(
                candidates_df,
                max_workers=getattr(options, "max_workers", 3),
                check_assignments=True,
                check_quizzes=False,
                target_day=options.target_day,
                section_subjects_by_day=options.section_subjects_by_day,
                progress_callback=progress_callback,
            )
            sum_df.attrs["assignment_details"] = assign_df
            return sum_df
        except Exception as fast_err:
            logger.warning(f"تعذر تشغيل المحرك السريع، التحويل للمتصفح الاحتياطي: {fast_err}")

    try:
        driver = init_chrome_driver(
            headless=options.headless,
            fast=True,
            allow_edge_fallback=False,
        )
        try:
            driver.set_page_load_timeout(45)
        except Exception:
            pass
        completed = 0
        for _, section_students, scan_candidates in section_scan_plan(
            target_df,
            options.student_selection_mode,
        ):
            actual_results: list[Dict[str, Any]] = []
            scanned_keys: set[tuple[str, str]] = set()
            for _, student in scan_candidates.iterrows():
                scan_started = time.perf_counter()
                if not _driver_alive(driver):
                    force_close_driver(driver)
                    driver = init_chrome_driver(
                        headless=options.headless,
                        fast=True,
                        allow_edge_fallback=False,
                    )
                    try:
                        driver.set_page_load_timeout(45)
                    except Exception:
                        pass
                result = check_student_assignments(driver, student, options)
                if result.get("حالة الدخول") == "تعذر الاتصال بالمتصفح" or not _driver_alive(driver):
                    force_close_driver(driver)
                    try:
                        driver = init_chrome_driver(
                            headless=options.headless,
                            fast=True,
                            allow_edge_fallback=False,
                        )
                        try:
                            driver.set_page_load_timeout(45)
                        except Exception:
                            pass
                        result = check_student_assignments(driver, student, options)
                    except Exception as retry_exc:
                        result = {
                            "اسم الطالب": student_display_name(student),
                            "الرقم الجامعي": student_academic_id(student),
                            "رقم الهوية": clean_scalar(student.get("رقم الهوية", "")),
                            "التخصص": clean_scalar(student.get("التخصص", "")),
                            "الشعبة": clean_scalar(student.get("الشعبة", "")),
                            "حالة الدخول": "تعذّر تشغيل المتصفح",
                            "حالة الفحص": f"فشلت إعادة تشغيل المتصفح: {readable_error(retry_exc)}",
                            "يوجد واجبات": "",
                            "عدد الواجبات": 0,
                            "عدد الواجبات المفحوصة": 0,
                            "عدد الواجبات المسلّمة": 0,
                            "عدد الواجبات المنتهية دون تسليم": 0,
                            "_assignment_rows": [],
                        }
                    if result.get("حالة الدخول") == "تعذر الاتصال بالمتصفح":
                        result["حالة الفحص"] = (
                            "أُعيد تشغيل المتصفح وأُعيد الفحص مرة واحدة، "
                            "لكن المتصفح توقف عن الاستجابة مجددًا."
                        )

                result["زمن الفحص (ثانية)"] = round(time.perf_counter() - scan_started, 1)
                results.append(result)
                actual_results.append(result)
                scanned_keys.add(_student_result_key(result))
                completed += 1
                if progress_callback:
                    progress_callback(completed, total, result)

                browser_died = result.get("حالة الدخول") == "تعذر الاتصال بالمتصفح" or not _driver_alive(driver)
                if not browser_died:
                    try:
                        browser_died = not logout_session(driver)
                    except Exception as logout_exc:
                        browser_died = _transport_failure(logout_exc) or not _driver_alive(driver)
                if browser_died:
                    force_close_driver(driver)
                    driver = (
                        init_chrome_driver(
                            headless=options.headless,
                            fast=True,
                            allow_edge_fallback=False,
                        )
                        if completed < total
                        else None
                    )
                    if driver is not None:
                        try:
                            driver.set_page_load_timeout(45)
                        except Exception:
                            pass
                else:
                    time.sleep(0.25)

                if (
                    options.student_selection_mode == SCAN_SELECTION_ENDPOINTS
                    and result.get("حالة الدخول") == "تم الدخول"
                    and _assignment_needs_followup(result)
                ):
                    for _, unscanned in section_students.iterrows():
                        if _student_result_key(unscanned) in scanned_keys:
                            continue
                        inferred = _inferred_assignment_result(unscanned, result, True)
                        results.append(inferred)
                        scanned_keys.add(_student_result_key(unscanned))
                        completed += 1
                        if progress_callback:
                            progress_callback(completed, total, inferred)
                    break

            if options.student_selection_mode == SCAN_SELECTION_ENDPOINTS and len(actual_results) == 2:
                endpoints_verified = all(
                    item.get("حالة الدخول") == "تم الدخول"
                    and not clean_scalar(item.get("حالة الفحص", "")).startswith(
                        ("لم يكتمل", "تعذر", "تعذّر", "فشل")
                    )
                    for item in actual_results
                )
                if endpoints_verified:
                    clean_source = actual_results[-1]
                    for _, unscanned in section_students.iterrows():
                        if _student_result_key(unscanned) in scanned_keys:
                            continue
                        inferred = _inferred_assignment_result(
                            unscanned,
                            clean_source,
                            _assignment_needs_followup(clean_source),
                        )
                        results.append(inferred)
                        scanned_keys.add(_student_result_key(unscanned))
                        completed += 1
                        if progress_callback:
                            progress_callback(completed, total, inferred)
    finally:
        force_close_driver(driver)

    summary_rows = []
    for result in results:
        row = {k: v for k, v in result.items() if not k.startswith("_")}
        summary_rows.append(row)
    summary_df = pd.DataFrame(summary_rows)
    details_df = flatten_assignment_details(results)
    summary_df.attrs["assignment_details"] = details_df
    return summary_df
