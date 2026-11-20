# -*- coding: utf-8 -*-
"""Read-only Moodle quiz status checks for one representative per section."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urljoin

import pandas as pd
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

from student_scan import (
    SCAN_SELECTION_ENDPOINTS,
    SCAN_SELECTION_REPRESENTATIVE,
    section_scan_plan,
    student_record_key,
)
from assignment_checker import (
    LMS_ROOT_URL,
    filter_courses_for_section,
    navigate_to_lms,
    navigate_to_lms_fast,
    parse_moodle_datetime,
    student_academic_id,
    student_display_name,
    wait_for_courses,
)
from jazan_bot import (
    browser_unresponsive,
    clean_scalar,
    force_close_driver,
    is_browser_unresponsive_reason,
    init_chrome_driver,
    login_student_with_status,
    logout_session,
    platform_dns_error,
)


ProgressCallback = Callable[[int, int, Dict[str, Any]], None]
ARABIC_WEEKDAYS = {
    0: "الاثنين",
    1: "الثلاثاء",
    2: "الاربعاء",
    3: "الخميس",
    4: "الجمعة",
    5: "السبت",
    6: "الاحد",
}
ARABIC_WEEKDAY_LABELS = {
    0: "الاثنين",
    1: "الثلاثاء",
    2: "الأربعاء",
    3: "الخميس",
    4: "الجمعة",
    5: "السبت",
    6: "الأحد",
}
ARABIC_MONTHS = {
    1: "يناير",
    2: "فبراير",
    3: "مارس",
    4: "أبريل",
    5: "مايو",
    6: "يونيو",
    7: "يوليو",
    8: "أغسطس",
    9: "سبتمبر",
    10: "أكتوبر",
    11: "نوفمبر",
    12: "ديسمبر",
}


@dataclass
class QuizCheckOptions:
    headless: bool = True
    max_students: Optional[int] = None
    page_wait_seconds: float = 0.4
    target_day: str = "الكل"
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    require_available_attempt: bool = False
    closing_date: Optional[date] = None
    student_selection_mode: str = SCAN_SELECTION_REPRESENTATIVE
    use_fast_engine: bool = True
    max_workers: int = 3


def parse_quiz_datetime(text: str) -> Optional[datetime]:
    text = clean_scalar(text)
    text = re.sub(
        r"^(الأحد|الإثنين|الاثنين|الثلاثاء|الأربعاء|الاربعاء|الخميس|الجمعة|السبت|"
        r"Sunday|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday)\s*,?\s*",
        "",
        text,
        flags=re.I,
    )
    for fmt in (
        "%B %d, %Y, %I:%M %p",
        "%B %d, %Y %I:%M %p",
        "%b %d, %Y, %I:%M %p",
        "%b %d, %Y %I:%M %p",
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return parse_moodle_datetime(text)


def format_quiz_datetime(value: Optional[datetime]) -> str:
    if value is None:
        return "غير متوفر"
    hour = value.hour % 12 or 12
    period = "AM" if value.hour < 12 else "PM"
    return (
        f"{ARABIC_WEEKDAY_LABELS[value.weekday()]}، "
        f"{value.day} {ARABIC_MONTHS[value.month]} {value.year}، "
        f"{hour}:{value.minute:02d} {period}"
    )


def _labeled_quiz_dates(text: str) -> tuple[Optional[datetime], Optional[datetime]]:
    opens_at = None
    closes_at = None
    for line in (text or "").splitlines():
        line_clean = line.strip()
        lowered = line_clean.lower()
        if any(marker in lowered for marker in ("open", "مفتوح", "يفتح", "يبدأ", "بداية الاختبار")):
            parts = re.split(r"[:：]", line_clean, 1)
            part = parts[1] if len(parts) > 1 else line_clean
            part = re.split(r"(?:يُ?غلق|إغلاق|متطلبات|قم بحل|لديك|المحاولات)", part)[0].strip()
            opens_at = parse_quiz_datetime(part)
        if any(
            marker in lowered
            for marker in ("close", "إغلاق", "يغلق", "يُغلق", "ينتهي", "نهاية الاختبار")
        ):
            parts = re.split(r"[:：]", line_clean, 1)
            part = parts[1] if len(parts) > 1 else line_clean
            part = re.split(r"(?:مفتوح|متطلبات|قم بحل|لديك|المحاولات)", part)[0].strip()
            closes_at = parse_quiz_datetime(part)
    return opens_at, closes_at


def classify_quiz_text(
    text: str,
    opens_at: Optional[datetime] = None,
    closes_at: Optional[datetime] = None,
    now: Optional[datetime] = None,
) -> Dict[str, str]:
    """Classify visible quiz availability and attempt state without starting an attempt."""
    now = now or datetime.now()
    normalized = " ".join(clean_scalar(text).lower().split())
    normalized_lines = {
        " ".join(clean_scalar(line).lower().split())
        for line in (text or "").splitlines()
    }
    start_attempt_action = bool(
        normalized_lines
        & {
            "attempt quiz now",
            "attempt quiz",
            "محاولة الاختبار",
            "ابدأ الاختبار",
            "أداء الاختبار الآن",
            "قم بأداء الاختبار الآن",
            "أداء الاختبار",
            "قم بأداء الاختبار",
            "محاولة الاختبار الآن",
            "بدء الاختبار",
            "بدء المحاولة",
        }
    ) or any(
        marker in normalized
        for marker in (
            "أداء الاختبار",
            "قم بأداء الاختبار",
            "محاولة الاختبار",
            "ابدأ الاختبار",
            "بدء الاختبار",
            "بدء المحاولة",
            "attempt quiz",
            "start attempt",
        )
    )
    reattempt_action = bool(
        normalized_lines
        & {
            "إعادة أداء الاختبار",
            "إعادة أداء الاختبار الآن",
            "إعادة محاولة الاختبار",
            "إعادة المحاولة",
            "إعادة الاختبار",
            "re-attempt quiz",
            "reattempt quiz",
        }
    ) or any(
        marker in normalized
        for marker in (
            "إعادة أداء الاختبار",
            "إعادة محاولة الاختبار",
            "إعادة الاختبار",
            "re-attempt quiz",
            "reattempt quiz",
        )
    )
    continue_attempt_action = bool(
        normalized_lines
        & {
            "continue the last attempt",
            "continue attempt",
            "استكمال المحاولة",
            "متابعة المحاولة",
            "الاستمرار في آخر محاولة",
            "استئناف المحاولة",
        }
    ) or any(
        marker in normalized
        for marker in (
            "الاستمرار في آخر محاولة",
            "استئناف المحاولة",
            "متابعة المحاولة",
            "continue the last attempt",
        )
    )
    remaining_attempts = None
    for pattern in (
        r"(?:you have\s+)?(\d+)\s+attempts?\s+remaining",
        r"attempts?\s+remaining\s*[:：]\s*(\d+)",
        r"(?:لديك\s*)?(\d+)\s*محاول(?:ة|ات)\s*متبقية",
        r"المحاولات المتبقية\s*[:：]?\s*(\d+)",
    ):
        match = re.search(pattern, normalized)
        if match:
            remaining_attempts = int(match.group(1))
            break
    no_attempt = any(
        marker in normalized
        for marker in (
            "no attempts have been made",
            "no attempts have been started",
            "لم تبدأ أي محاولة",
            "لم يتم إجراء أي محاولة",
            "لم تقم بأي محاولة",
        )
    )
    in_progress = any(marker in normalized for marker in ("in progress", "قيد التنفيذ", "محاولة جارية"))
    completed = any(
        marker in normalized
        for marker in (
            "finished", "اكتملت المحاولة", "تم الإرسال", "مُسلّم", "تم التسليم",
            "الدرجة النهائية لهذا الاختبار هي", "علامتك في هذا الاختبار:", "علامتك في هذا الاختبار",
            "ملخص محاولاتك السابقة", "summary of your previous attempts", "درجتك في هذا الاختبار:", "درجتك في هذا الاختبار"
        )
    ) or reattempt_action
    attempts_exhausted = remaining_attempts == 0 or any(
        marker in normalized for marker in ("no attempts remaining", "لا توجد محاولات متبقية")
    )
    if attempts_exhausted:
        attempt_state = "محاولات مستنفدة"
    elif completed:
        attempt_state = "محاولة مكتملة"
    elif in_progress:
        attempt_state = "محاولة غير مكتملة"
    elif no_attempt or (start_attempt_action and not reattempt_action):
        attempt_state = "لم تبدأ محاولة"
    elif remaining_attempts is not None and remaining_attempts > 0:
        attempt_state = "لديها محاولة متبقية"
    else:
        attempt_state = "حالة المحاولة غير ظاهرة"

    if opens_at and now < opens_at:
        availability = "قادم"
    elif closes_at and now >= closes_at:
        availability = "مغلق"
    elif any(marker in normalized for marker in ("quiz is closed", "الاختبار مغلق", "تم إغلاق الاختبار", "هذا الاختبار غير متاح حالياً", "هذا الاختبار غير متاح", "غير مسموح بأي محاولات أخرى")):
        availability = "مغلق"
    elif opens_at or closes_at or any(
        marker in normalized for marker in ("attempt quiz now", "ابدأ الاختبار", "متاح الآن")
    ):
        availability = "متاح"
    else:
        availability = "غير محدد"

    if availability == "مغلق":
        period_label = "منتهي"
    elif availability == "متاح":
        period_label = "متاح الآن"
    elif availability == "قادم":
        period_label = "لم يبدأ"
    else:
        period_label = availability

    attempt_labels = {
        "لم تبدأ محاولة": "لم تبدأ المحاولة",
        "محاولة غير مكتملة": "محاولة غير مكتملة",
        "محاولة مكتملة": "اكتملت المحاولة",
        "لديها محاولة متبقية": "لديها محاولة متبقية",
        "محاولات مستنفدة": "استُنفدت المحاولات",
        "حالة المحاولة غير ظاهرة": "حالة المحاولة غير ظاهرة",
    }
    attempt_is_available = (
        availability == "متاح"
        and not completed
        and not reattempt_action
        and attempt_state not in {"محاولة مكتملة", "محاولات مستنفدة", "حالة المحاولة غير ظاهرة", "لديها محاولة متبقية"}
        and (
            (start_attempt_action and not reattempt_action)
            or continue_attempt_action
        )
    )
    student_state = f"{period_label} · {attempt_labels[attempt_state]}"
    return {
        "حالة الاختبار": availability,
        "حالة المحاولة": attempt_state,
        "حالة الطالب": student_state,
        "إمكانية المحاولة": "نعم" if attempt_is_available else "لا",
    }


def quiz_attempt_is_eligible(row: Dict[str, Any]) -> bool:
    return (
        clean_scalar(row.get("إمكانية المحاولة", "")) == "نعم"
        and clean_scalar(row.get("حالة الاختبار", "")) == "متاح"
        and clean_scalar(row.get("حالة المحاولة", ""))
        in {"لم تبدأ محاولة", "لم تبدأ المحاولة", "محاولة غير مكتملة"}
    )


def filter_quiz_details_by_scope(
    details_df: pd.DataFrame,
    scope: str,
    closing_date: Optional[date] = None,
) -> pd.DataFrame:
    if details_df is None or details_df.empty:
        return pd.DataFrame() if details_df is None else details_df.copy()
    if scope == "كل الحالات":
        return details_df.copy()
    if scope not in {
        "المتاحة الآن ولديها محاولة",
        "تنتهي في تاريخ محدد ولديها محاولة",
    }:
        raise ValueError(f"نطاق نتائج الاختبارات غير معروف: {scope}")

    required_columns = {"حالة الاختبار", "حالة المحاولة", "إمكانية المحاولة"}
    if not required_columns.issubset(details_df.columns):
        return details_df.iloc[0:0].copy()
    eligible = details_df.apply(
        lambda row: quiz_attempt_is_eligible(row.to_dict()),
        axis=1,
    )
    if scope == "تنتهي في تاريخ محدد ولديها محاولة":
        if closing_date is None or "وقت الإغلاق" not in details_df.columns:
            return details_df.iloc[0:0].copy()
        closes_on_date = details_df["وقت الإغلاق"].map(
            lambda value: (parsed.date() if (parsed := parse_quiz_datetime(clean_scalar(value))) else None)
            == closing_date
        )
        eligible &= closes_on_date
    return details_df[eligible].copy()


def filter_quiz_details_by_closing_window(
    details_df: pd.DataFrame,
    window: str,
    now: Optional[datetime] = None,
) -> pd.DataFrame:
    if window not in {"today", "24h"}:
        raise ValueError(f"نافذة إغلاق الاختبارات غير معروفة: {window}")
    if details_df is None or details_df.empty:
        return pd.DataFrame() if details_df is None else details_df.copy()
    required_columns = {"وقت الإغلاق", "إمكانية المحاولة", "حالة الاختبار", "حالة المحاولة"}
    if not required_columns.issubset(details_df.columns):
        return details_df.iloc[0:0].copy()

    current_time = now or datetime.now()
    closing_limit = (
        datetime.combine(current_time.date(), datetime.max.time())
        if window == "today"
        else current_time + timedelta(hours=24)
    )
    eligible_attempts = details_df.apply(
        lambda row: quiz_attempt_is_eligible(row.to_dict()),
        axis=1,
    )
    closing_times = details_df["وقت الإغلاق"].map(
        lambda value: parse_quiz_datetime(clean_scalar(value))
    )
    closes_in_window = closing_times.map(
        lambda value: value is not None and current_time <= value <= closing_limit
    )
    return details_df[eligible_attempts & closes_in_window].copy()


def filter_quiz_rows_for_scan(
    rows: List[Dict[str, str]],
    options: QuizCheckOptions,
) -> List[Dict[str, str]]:
    if options.closing_date is not None:
        rows = [
            row
            for row in rows
            if quiz_attempt_is_eligible(row)
            and (parsed := parse_quiz_datetime(clean_scalar(row.get("وقت الإغلاق", ""))))
            and parsed.date() == options.closing_date
        ]
    else:
        rows = filter_quiz_rows_by_day(rows, options.target_day)
        rows = filter_quiz_rows_by_date_range(
            rows,
            options.start_date,
            options.end_date,
        )
        if options.require_available_attempt:
            rows = [row for row in rows if quiz_attempt_is_eligible(row)]
    return rows


def quiz_day(opens_at: Optional[datetime], closes_at: Optional[datetime]) -> str:
    exam_date = opens_at or closes_at
    return ARABIC_WEEKDAYS.get(exam_date.weekday(), "غير محدد اليوم") if exam_date else "غير محدد اليوم"


def collect_quiz_links(driver) -> List[Dict[str, str]]:
    found: Dict[str, Dict[str, str]] = {}
    for anchor in driver.find_elements(By.CSS_SELECTOR, "a[href*='mod/quiz/view.php']"):
        href = clean_scalar(anchor.get_attribute("href"))
        if not href:
            continue
        if not href.startswith("http"):
            href = urljoin("https://platform.jazanu.edu.sa/lms/mod/quiz/", href)
        name = clean_scalar(anchor.text) or clean_scalar(anchor.get_attribute("title")) or "اختبار بدون اسم"
        found.setdefault(href, {"اسم الاختبار": name, "رابط الاختبار": href})
    return list(found.values())


def _quiz_error_message(exc: Exception) -> str:
    if isinstance(exc, TimeoutException):
        if browser_unresponsive(exc):
            return "توقف Chrome عن الاستجابة أثناء تحميل صفحة المنصة."
        return "انتهت مهلة تحميل صفحة من المنصة."
    if browser_unresponsive(exc):
        return "انقطع اتصال WebDriver بالمتصفح المحلي أثناء فحص الاختبارات."
    return f"تعذّر إكمال الفحص بسبب خطأ من نوع {exc.__class__.__name__}."


def filter_quiz_rows_by_day(
    rows: List[Dict[str, str]],
    target_day: str = "الكل",
) -> List[Dict[str, str]]:
    if not target_day or target_day == "الكل":
        return list(rows)
    return [row for row in rows if clean_scalar(row.get("اليوم", "")) == target_day]


def filter_quiz_rows_by_date_range(
    rows: List[Dict[str, str]],
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> List[Dict[str, str]]:
    if start_date is None and end_date is None:
        return list(rows)

    filtered = []
    for row in rows:
        raw_date = clean_scalar(row.get("وقت الفتح", "")) or clean_scalar(row.get("وقت الإغلاق", ""))
        parsed = parse_quiz_datetime(raw_date)
        if parsed is None:
            continue
        if start_date is not None and parsed.date() < start_date:
            continue
        if end_date is not None and parsed.date() > end_date:
            continue
        filtered.append(row)
    return filtered


def wait_for_quiz_links(driver, timeout: float = 0.4) -> List[Dict[str, str]]:
    """Return quiz links as soon as the course page exposes them."""
    def links_ready(current_driver):
        try:
            return collect_quiz_links(current_driver) or False
        except StaleElementReferenceException:
            return False

    try:
        return WebDriverWait(
            driver,
            max(0.1, timeout),
            poll_frequency=0.15,
        ).until(links_ready)
    except TimeoutException:
        return collect_quiz_links(driver)


def inspect_quiz_page(driver, quiz: Dict[str, str], course_name: str) -> Dict[str, str]:
    href = clean_scalar(quiz.get("رابط الاختبار", ""))
    row = {
        "اسم المادة": course_name,
        "اسم الاختبار": clean_scalar(quiz.get("اسم الاختبار", "")),
        "رابط الاختبار": href,
        "وقت الفتح": "",
        "وقت الإغلاق": "",
        "مفتوح": "غير متوفر",
        "يُغلق": "غير متوفر",
        "اليوم": "غير محدد اليوم",
        "حالة الاختبار": "غير محدد",
        "حالة المحاولة": "حالة المحاولة غير ظاهرة",
        "حالة الطالب": "غير محدد · حالة المحاولة غير ظاهرة",
        "إمكانية المحاولة": "لا",
        "الدرجة": "",
        "ملاحظة الفحص": "",
    }
    try:
        driver.get(href)
        body = clean_scalar(driver.find_element(By.TAG_NAME, "body").text)
        opens_at, closes_at = _labeled_quiz_dates(body)
        states = classify_quiz_text(body, opens_at=opens_at, closes_at=closes_at)
        row.update(states)
        row["وقت الفتح"] = opens_at.strftime("%Y-%m-%d %H:%M") if opens_at else ""
        row["وقت الإغلاق"] = closes_at.strftime("%Y-%m-%d %H:%M") if closes_at else ""
        row["مفتوح"] = format_quiz_datetime(opens_at)
        row["يُغلق"] = format_quiz_datetime(closes_at)
        row["اليوم"] = quiz_day(opens_at, closes_at)
        for line in body.splitlines():
            lowered = line.lower()
            if ("grade" in lowered or "الدرجة" in line) and ":" in line:
                row["الدرجة"] = clean_scalar(line.split(":", 1)[1])
                break
        if "mod/quiz/view.php" not in clean_scalar(driver.current_url).lower():
            row["ملاحظة الفحص"] = "لم تبقَ المنصة على صفحة الاختبار؛ لم يتم بدء محاولة."
            row["حالة الاختبار"] = "تعذّر التحقق"
    except TimeoutException as exc:
        if browser_unresponsive(exc):
            raise
        row["حالة الاختبار"] = "تعذّر التحقق"
        row["ملاحظة الفحص"] = _quiz_error_message(exc)
    except Exception as exc:
        row["حالة الاختبار"] = "تعذّر التحقق"
        row["ملاحظة الفحص"] = _quiz_error_message(exc)
    return row


def check_student_quizzes(driver, student: pd.Series, options: QuizCheckOptions) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "اسم الطالب": student_display_name(student),
        "الرقم الجامعي": student_academic_id(student),
        "الشعبة": clean_scalar(student.get("الشعبة", "")),
        "حالة الدخول": "لم يبدأ",
        "حالة الفحص": "لم يبدأ",
        "عدد الاختبارات": 0,
        "_quiz_rows": [],
    }
    try:
        logged_in, login_reason = login_student_with_status(driver, student, fast=False)
        if not logged_in and is_browser_unresponsive_reason(login_reason):
            result.update(
                {
                    "حالة الدخول": "تعذر الاتصال بالمتصفح",
                    "حالة الفحص": (
                        "توقف المتصفح أثناء تسجيل الدخول؛ ستُعاد المحاولة بعد تشغيله مجددًا."
                    ),
                }
            )
            return result
        if not logged_in:
            logged_in, login_reason = login_student_with_status(driver, student, fast=True)
        if not logged_in:
            result.update(
                {
                    "حالة الدخول": (
                        "تعذر الاتصال بالمتصفح"
                        if is_browser_unresponsive_reason(login_reason)
                        else "فشل تسجيل الدخول"
                    ),
                    "حالة الفحص": (
                        "توقف المتصفح أثناء تسجيل الدخول؛ ستُعاد المحاولة بعد تشغيله مجددًا."
                        if is_browser_unresponsive_reason(login_reason)
                        else login_reason or "لم يتم الفحص"
                    ),
                }
            )
            return result
        result["حالة الدخول"] = "تم الدخول"

        lms_ready = navigate_to_lms(driver) or navigate_to_lms_fast(driver)
        if not lms_ready:
            result["حالة الفحص"] = "تعذّر فتح المنصة التعليمية"
            return result

        courses = wait_for_courses(driver, timeout=12.0)
        section = clean_scalar(student.get("الشعبة", ""))
        section_courses = filter_courses_for_section(courses, section)
        if not section_courses:
            result["حالة الفحص"] = f"لم يتم العثور على مقررات للشعبة {section or '؟'}"
            return result

        quiz_rows: List[Dict[str, str]] = []
        seen_quizzes: set[str] = set()
        opened_courses = 0
        for course in section_courses:
            course_id = clean_scalar(course.get("course_id", ""))
            course_url = clean_scalar(course.get("course_url", ""))
            if not course_url and course_id:
                course_url = urljoin(LMS_ROOT_URL, f"course/view.php?id={course_id}")
            if not course_url:
                continue
            driver.get(course_url)
            opened_courses += 1
            course_name = clean_scalar(course.get("course_name", "")) or f"مقرر {course_id}"
            for quiz in wait_for_quiz_links(
                driver,
                timeout=max(0.2, options.page_wait_seconds),
            ):
                quiz_url = urljoin(driver.current_url, quiz["رابط الاختبار"])
                if quiz_url in seen_quizzes:
                    continue
                seen_quizzes.add(quiz_url)
                quiz_rows.append(
                    inspect_quiz_page(
                        driver,
                        {**quiz, "رابط الاختبار": quiz_url},
                        course_name,
                    )
                )

        visible_quiz_rows = filter_quiz_rows_for_scan(quiz_rows, options)
        result["_quiz_rows"] = visible_quiz_rows
        result["عدد الاختبارات"] = len(visible_quiz_rows)
        if visible_quiz_rows:
            result["حالة الفحص"] = f"تم فحص {len(visible_quiz_rows)} اختبار في {opened_courses} مقرر"
        elif opened_courses:
            if quiz_rows and options.closing_date is not None:
                result["حالة الفحص"] = (
                    f"لم تظهر اختبارات مفتوحة غير مكتملة تنتهي بتاريخ {options.closing_date}"
                )
            elif quiz_rows and options.require_available_attempt:
                result["حالة الفحص"] = (
                    "لم تظهر اختبارات مفتوحة تحمل زر بدء/استكمال المحاولة"
                )
            elif quiz_rows and (options.start_date is not None or options.end_date is not None):
                result["حالة الفحص"] = (
                    "لم يظهر اختبار داخل النطاق الزمني؛ توجد اختبارات بلا تاريخ أو خارج النطاق"
                )
            elif quiz_rows and options.target_day and options.target_day != "الكل":
                result["حالة الفحص"] = f"لم تظهر اختبارات في يوم {options.target_day}"
            elif options.target_day and options.target_day != "الكل":
                result["حالة الفحص"] = f"لا توجد اختبارات في يوم {options.target_day} ضمن مقررات الشعبة"
            else:
                result["حالة الفحص"] = "لا توجد اختبارات ظاهرة في مقررات الشعبة"
        else:
            result["حالة الفحص"] = "تعذّر فتح مقررات الشعبة"
        return result
    except Exception as exc:
        if browser_unresponsive(exc):
            result["حالة الدخول"] = "تعذر الاتصال بالمتصفح"
        result["حالة الفحص"] = _quiz_error_message(exc)
        return result


def flatten_quiz_details(results: List[Dict[str, Any]]) -> pd.DataFrame:
    columns = [
        "اليوم",
        "الشعبة",
        "اسم المادة",
        "اسم الاختبار",
        "حالة الاختبار",
        "حالة المحاولة",
        "حالة الطالب",
        "إمكانية المحاولة",
        "وقت الفتح",
        "وقت الإغلاق",
        "مفتوح",
        "يُغلق",
        "الدرجة",
        "اسم الطالب",
        "الرقم الجامعي",
        "رابط الاختبار",
        "ملاحظة الفحص",
        "مصدر الحالة",
    ]
    rows = []
    for result in results:
        base = {
            "الشعبة": result.get("الشعبة", ""),
            "اسم الطالب": result.get("اسم الطالب", ""),
            "الرقم الجامعي": result.get("الرقم الجامعي", ""),
        }
        rows.extend({**base, **quiz} for quiz in result.get("_quiz_rows", []))
    return pd.DataFrame(rows, columns=columns)


def summarize_quiz_details(details_df: pd.DataFrame) -> pd.DataFrame:
    columns = [
        "اليوم",
        "الشعبة",
        "اسم الطالب",
        "الرقم الجامعي",
        "الاختبارات",
        "متاحة",
        "قادمة",
        "مغلقة",
        "تعذّر التحقق",
        "محاولات مكتملة",
        "محاولات غير مكتملة",
        "منتهية ولم تبدأ",
        "منتهية ومحاولة مكتملة",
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
        availability = group["حالة الاختبار"].map(clean_scalar)
        attempts = group["حالة المحاولة"].map(clean_scalar)
        available = int((availability == "متاح").sum())
        upcoming = int((availability == "قادم").sum())
        closed = int((availability == "مغلق").sum())
        failed = int((availability == "تعذّر التحقق").sum())
        finished_attempts = int((attempts == "محاولة مكتملة").sum())
        active_attempts = int((attempts == "محاولة غير مكتملة").sum())
        closed_without_attempt = int(
            ((availability == "مغلق") & (attempts == "لم تبدأ محاولة")).sum()
        )
        closed_with_finished_attempt = int(
            ((availability == "مغلق") & (attempts == "محاولة مكتملة")).sum()
        )
        if failed == len(group):
            section_state = "تعذّر التحقق"
        elif available:
            section_state = "يوجد اختبار متاح"
        elif upcoming:
            section_state = "يوجد اختبار قادم"
        elif closed:
            section_state = "الاختبارات مغلقة"
        else:
            section_state = "حالة الاختبار غير محددة"
        rows.append(
            {
                "اليوم": clean_scalar(day),
                "الشعبة": clean_scalar(section),
                "اسم الطالب": clean_scalar(group.iloc[0].get("اسم الطالب", "")),
                "الرقم الجامعي": clean_scalar(group.iloc[0].get("الرقم الجامعي", "")),
                "الاختبارات": len(group),
                "متاحة": available,
                "قادمة": upcoming,
                "مغلقة": closed,
                "تعذّر التحقق": failed,
                "محاولات مكتملة": finished_attempts,
                "محاولات غير مكتملة": active_attempts,
                "منتهية ولم تبدأ": closed_without_attempt,
                "منتهية ومحاولة مكتملة": closed_with_finished_attempt,
                "حالة الطالب": section_state,
            }
        )
    return pd.DataFrame(rows, columns=columns)


def _quiz_needs_followup(result: Dict[str, Any]) -> bool:
    return any(
        quiz_attempt_is_eligible(quiz)
        for quiz in result.get("_quiz_rows", [])
    )


def _inferred_quiz_result(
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
            "الشعبة": clean_scalar(student.get("الشعبة", "")),
            "حالة الدخول": "لم يُفحص",
            "حالة الفحص": (
                f"مستنتج: {'لديه اختبار يحتاج محاولة' if needs_followup else 'لا تظهر محاولة تحتاج متابعة'} "
                f"وفق فحص {source_name}؛ لم يُفحص هذا الحساب"
            ),
        }
    )
    result["_quiz_rows"] = []
    for quiz in source.get("_quiz_rows", []) or []:
        inferred_quiz = dict(quiz)
        inferred_quiz.update(
            {
                "مصدر الحالة": f"مستنتجة من فحص {source_name}",
            }
        )
        result["_quiz_rows"].append(inferred_quiz)
    return result


def run_quiz_checks(
    students_df: pd.DataFrame,
    options: QuizCheckOptions,
    progress_callback: Optional[ProgressCallback] = None,
) -> pd.DataFrame:
    target_df = students_df.copy().reset_index(drop=True)
    if options.max_students:
        target_df = target_df.head(options.max_students)
    results: List[Dict[str, Any]] = []
    dns_error = platform_dns_error()
    if dns_error:
        for index, (_, student) in enumerate(target_df.iterrows(), start=1):
            result = {
                "اسم الطالب": student_display_name(student),
                "الرقم الجامعي": student_academic_id(student),
                "الشعبة": clean_scalar(student.get("الشعبة", "")),
                "حالة الدخول": "تعذر حل DNS",
                "حالة الفحص": f"أُوقف قبل تسجيل الدخول: {dns_error}",
                "عدد الاختبارات": 0,
            }
            results.append(result)
            if progress_callback:
                progress_callback(index, len(target_df), result)
        summary = pd.DataFrame(results)
        summary.attrs["quiz_details"] = flatten_quiz_details([])
        return summary

    if getattr(options, "use_fast_engine", True):
        try:
            from fast_lms_engine import run_fast_checks
            from student_scan import select_students_for_scan

            candidates_df = select_students_for_scan(target_df, options.student_selection_mode)
            sum_df, _, quiz_df = run_fast_checks(
                candidates_df,
                max_workers=getattr(options, "max_workers", 3),
                check_assignments=False,
                check_quizzes=True,
                target_day=options.target_day,
                progress_callback=progress_callback,
            )
            sum_df.attrs["quiz_details"] = quiz_df.to_dict("records") if isinstance(quiz_df, pd.DataFrame) else quiz_df
            sum_df.attrs["quiz_details_df"] = quiz_df
            return sum_df
        except Exception as fast_err:
            pass

    driver = None
    try:
        try:
            driver = init_chrome_driver(
                headless=options.headless,
                fast=True,
                allow_edge_fallback=False,
            )
        except Exception as exc:
            for index, (_, student) in enumerate(target_df.iterrows(), start=1):
                result = _failed_quiz_result(student, exc)
                results.append(result)
                if progress_callback:
                    progress_callback(index, len(target_df), result)
            summary = pd.DataFrame(
                [{key: value for key, value in row.items() if not key.startswith("_")} for row in results]
            )
            summary.attrs["quiz_details"] = flatten_quiz_details(results)
            return summary

        completed = 0
        for _, section_students, scan_candidates in section_scan_plan(
            target_df,
            options.student_selection_mode,
        ):
            actual_results: List[Dict[str, Any]] = []
            scanned_keys: set[tuple[str, str]] = set()
            for _, student in scan_candidates.iterrows():
                scan_started = time.perf_counter()
                if driver is None:
                    try:
                        driver = init_chrome_driver(
                            headless=options.headless,
                            fast=True,
                            allow_edge_fallback=False,
                        )
                    except Exception as exc:
                        result = _failed_quiz_result(student, exc)
                        result["زمن الفحص (ثانية)"] = round(
                            time.perf_counter() - scan_started,
                            1,
                        )
                        results.append(result)
                        actual_results.append(result)
                        scanned_keys.add(student_record_key(student))
                        completed += 1
                        if progress_callback:
                            progress_callback(completed, len(target_df), result)
                        continue
                try:
                    result = check_student_quizzes(driver, student, options)
                except Exception as exc:
                    result = _failed_quiz_result(student, exc)

                if result.get("حالة الدخول") == "تعذر الاتصال بالمتصفح":
                    force_close_driver(driver)
                    driver = None
                    try:
                        driver = init_chrome_driver(
                            headless=options.headless,
                            fast=True,
                            allow_edge_fallback=False,
                        )
                        result = check_student_quizzes(driver, student, options)
                    except Exception as exc:
                        result = _failed_quiz_result(student, exc)
                    if result.get("حالة الدخول") == "تعذر الاتصال بالمتصفح":
                        result["حالة الفحص"] = (
                            "أُعيد تشغيل المتصفح وأُعيد الفحص مرة واحدة، "
                            "لكن المتصفح توقف عن الاستجابة مجددًا."
                        )

                result["زمن الفحص (ثانية)"] = round(time.perf_counter() - scan_started, 1)
                results.append(result)
                actual_results.append(result)
                scanned_keys.add(student_record_key(result))
                completed += 1
                if progress_callback:
                    progress_callback(completed, len(target_df), result)
                try:
                    if driver is not None and not logout_session(driver):
                        force_close_driver(driver)
                        driver = None
                except Exception:
                    force_close_driver(driver)
                    driver = None

                if (
                    options.student_selection_mode == SCAN_SELECTION_ENDPOINTS
                    and result.get("حالة الدخول") == "تم الدخول"
                    and _quiz_needs_followup(result)
                ):
                    for _, unscanned in section_students.iterrows():
                        if student_record_key(unscanned) in scanned_keys:
                            continue
                        inferred = _inferred_quiz_result(unscanned, result, True)
                        results.append(inferred)
                        scanned_keys.add(student_record_key(unscanned))
                        completed += 1
                        if progress_callback:
                            progress_callback(completed, len(target_df), inferred)
                    break

            if options.student_selection_mode == SCAN_SELECTION_ENDPOINTS and len(actual_results) == 2:
                endpoints_verified = all(
                    item.get("حالة الدخول") == "تم الدخول"
                    and not clean_scalar(item.get("حالة الفحص", "")).startswith(
                        ("لم يكتمل", "تعذر", "تعذّر", "فشل", "لم يتم")
                    )
                    for item in actual_results
                )
                if endpoints_verified:
                    clean_source = actual_results[-1]
                    for _, unscanned in section_students.iterrows():
                        if student_record_key(unscanned) in scanned_keys:
                            continue
                        inferred = _inferred_quiz_result(
                            unscanned,
                            clean_source,
                            _quiz_needs_followup(clean_source),
                        )
                        results.append(inferred)
                        scanned_keys.add(student_record_key(unscanned))
                        completed += 1
                        if progress_callback:
                            progress_callback(completed, len(target_df), inferred)
    finally:
        force_close_driver(driver)

    summary = pd.DataFrame(
        [{key: value for key, value in row.items() if not key.startswith("_")} for row in results]
    )
    summary.attrs["quiz_details"] = flatten_quiz_details(results)
    return summary


def _failed_quiz_result(student: pd.Series, exc: Exception) -> Dict[str, Any]:
    is_browser_failure = browser_unresponsive(exc)
    return {
        "اسم الطالب": student_display_name(student),
        "الرقم الجامعي": student_academic_id(student),
        "الشعبة": clean_scalar(student.get("الشعبة", "")),
        "حالة الدخول": "تعذر الاتصال بالمتصفح" if is_browser_failure else "لم يبدأ",
        "حالة الفحص": _quiz_error_message(exc),
        "عدد الاختبارات": 0,
        "_quiz_rows": [],
    }