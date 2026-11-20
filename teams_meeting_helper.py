# -*- coding: utf-8 -*-
"""
مساعد محاضرات التيمز: جمع حالة اللقاء وروابط العرض فقط.
لا ينضم إلى Teams ولا يكتب اسم الطالب ولا يبقى في الاجتماع.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

import pandas as pd
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By

from assignment_checker import (
    LMS_MY_COURSES_URL,
    ensure_university_login,
    navigate_to_lms,
    navigate_to_lms_fast,
    student_academic_id,
    student_display_name,
)
from jazan_bot import (
    clean_scalar,
    dump_debug_files,
    force_close_driver,
    init_chrome_driver,
    logout_session,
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

JOIN_INSTRUCTIONS = (
    "1) اضغط «الانضمام إلى اللقاء» (أو الزر الشامل للكل) لفتح بروفايل الطالب.\n"
    "2) النظام يكمل تلقائياً: المنصة → Teams → بدون صوت/فيديو → كتابة اسم الطالب → Join now.\n"
    "3) تبقى النافذة مفتوحة للطالب ليستمع للمحاضرة — أغلقها يدوياً عند الانتهاء.\n"
    "4) المايك والكاميرا مرفوضان افتراضياً لتسهيل الدخول السريع."
)


@dataclass
class TeamsMeetingOptions:
    headless: bool = True
    max_students: Optional[int] = None
    page_wait_seconds: float = 0.25
    target_day: str = ""
    target_shift: str = "الكل"
    cancel_event: Optional[Any] = None
    max_meetings_inspect: Optional[int] = None


def _is_cancelled(options: TeamsMeetingOptions) -> bool:
    ev = getattr(options, "cancel_event", None)
    return ev is not None and bool(getattr(ev, "is_set", lambda: False)())


def _open_url(driver, url: str) -> None:
    try:
        driver.get(url)
    except TimeoutException:
        try:
            driver.execute_script("window.stop();")
        except Exception:
            pass


def _shorten(text: str, limit: int = 220) -> str:
    text = " ".join(clean_scalar(text).split())
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def classify_meeting_shift(hour: Optional[int]) -> str:
    if hour is None:
        return "بدون وقت"
    # فترة العصر 4–7: أي بداية من 16 إلى 18
    if 16 <= hour <= 18:
        return "محاضرة 4–7"
    # فترة المساء 7–10: أي بداية من 19 إلى 21
    if 19 <= hour <= 21:
        return "محاضرة 7–10"
    return "وقت آخر"


def parse_meeting_datetime(text: str) -> Tuple[Optional[datetime], Optional[int]]:
    """Extract datetime and hour from titles like '... - 2026-10-04 16:00'."""
    text = clean_scalar(text)
    match = re.search(r"(20\d{2})-(\d{2})-(\d{2})[ T](\d{1,2}):(\d{2})", text)
    if not match:
        match = re.search(r"(\d{1,2})/(\d{1,2})/(20\d{2}).*?(\d{1,2}):(\d{2})", text)
        if match:
            day, month, year, hour, minute = match.groups()
            try:
                dt = datetime(int(year), int(month), int(day), int(hour), int(minute))
                return dt, dt.hour
            except ValueError:
                return None, None
        return None, None
    year, month, day, hour, minute = match.groups()
    try:
        dt = datetime(int(year), int(month), int(day), int(hour), int(minute))
        return dt, dt.hour
    except ValueError:
        return None, None


def enrich_meeting_schedule_fields(meeting: Dict[str, str]) -> Dict[str, str]:
    """املأ اليوم/الدوام/الوقت من العنوان إن نقصت."""
    row = dict(meeting)
    title = clean_scalar(row.get("عنوان اللقاء", "")) or clean_scalar(row.get("اسم المادة", ""))
    dt, hour = parse_meeting_datetime(title)
    if not clean_scalar(row.get("وقت البداية", "")) and dt:
        row["وقت البداية"] = dt.strftime("%Y-%m-%d %H:%M")
    if not clean_scalar(row.get("اليوم", "")) and dt:
        row["اليوم"] = ARABIC_WEEKDAYS.get(dt.weekday(), "")
    if not clean_scalar(row.get("الدوام", "")) or row.get("الدوام") == "بدون وقت":
        if hour is not None:
            row["الدوام"] = classify_meeting_shift(hour)
    row["_parsed_dt"] = dt
    return row


def next_weekday_date(
    target_day: str,
    reference_date: Optional[datetime] = None,
) -> Optional[datetime]:
    """Return the next date for a selected weekday, including today when it matches."""
    day_indexes = {day: index for index, day in ARABIC_WEEKDAYS.items()}
    target_index = day_indexes.get(clean_scalar(target_day))
    if target_index is None:
        return None
    current = reference_date or datetime.now()
    days_ahead = (target_index - current.weekday()) % 7
    return current + timedelta(days=days_ahead)


def meeting_matches_filters(
    meeting: Dict[str, str],
    target_day: str,
    target_shift: str,
    reference_date: Optional[datetime] = None,
) -> bool:
    """فلترة صارمة حسب اليوم والدوام المحددين — بدون إعادة كل اللقاءات عند الفراغ."""
    row = enrich_meeting_schedule_fields(meeting)
    meeting_day = clean_scalar(row.get("اليوم", ""))
    meeting_shift = clean_scalar(row.get("الدوام", ""))
    parsed_dt = row.get("_parsed_dt")

    if target_day and target_day != "الكل":
        if not meeting_day:
            return False
        if meeting_day != target_day:
            return False
        if reference_date is not None and parsed_dt is not None:
            if parsed_dt.date() != reference_date.date():
                return False

    if target_shift and target_shift != "الكل":
        if not meeting_shift or meeting_shift != target_shift:
            return False
    return True


def parse_course_name_from_title(title: str) -> str:
    title = clean_scalar(title)
    # نمط شائع: رمز - اسم المادة - تاريخ
    parts = [p.strip() for p in re.split(r"\s*-\s*", title) if p.strip()]
    if len(parts) >= 2:
        # تخطّي الرمز الرقمي غالباً في الجزء الأول
        for part in parts[1:]:
            if re.fullmatch(r"20\d{2}-\d{2}-\d{2}.*", part):
                continue
            if re.search(r"\d{1,2}:\d{2}", part) and len(part) < 20:
                continue
            return part
    return title


def collect_teammeeting_links(driver) -> List[Dict[str, str]]:
    """جمع روابط لقاءات Teams من لوحة الطالب والتقويم."""
    found: Dict[str, Dict[str, str]] = {}

    selectors = [
        "a[href*='mod/teammeeting/view.php']",
        "a[data-action='view-event'][href*='teammeeting']",
        "li[data-event-component='mod_teammeeting'] a[href*='teammeeting']",
    ]
    for sel in selectors:
        for anchor in driver.find_elements(By.CSS_SELECTOR, sel):
            href = clean_scalar(anchor.get_attribute("href"))
            if not href or "teammeeting/view.php" not in href:
                continue
            title = clean_scalar(anchor.get_attribute("title")) or clean_scalar(anchor.text)
            if not title:
                title = href
            cm_id = ""
            match = re.search(r"[?&]id=(\d+)", href)
            if match:
                cm_id = match.group(1)
            key = cm_id or href
            if key in found:
                continue
            dt, hour = parse_meeting_datetime(title)
            found[key] = {
                "عنوان اللقاء": title,
                "اسم المادة": parse_course_name_from_title(title),
                "رابط صفحة اللقاء": href,
                "معرّف النشاط": cm_id,
                "وقت البداية": dt.strftime("%Y-%m-%d %H:%M") if dt else "",
                "اليوم": ARABIC_WEEKDAYS.get(dt.weekday(), "") if dt else "",
                "الدوام": classify_meeting_shift(hour),
                "الساعة": str(hour) if hour is not None else "",
            }
    return list(found.values())


def normalize_teams_launcher_url(url: str) -> str:
    """
    أبقِ صيغة المنصة launcher.html كما هي.
    لا نحوّل إلى /l/meetup-join ولا إلى light-meetings.
    """
    return preserve_teams_join_url(url)


def preserve_teams_join_url(url: str) -> str:
    """احفظ رابط Teams بصيغة المنصة (launcher.html) إن أمكن."""
    url = clean_scalar(url)
    if not url:
        return ""
    low = url.lower()
    if "dl/launcher/launcher.html" in low or (
        "launcher.html" in low and "type=meetup-join" in low
    ):
        return url
    # light-meetings أو meetup-join مباشر → أعد بناء صيغة المنصة
    if "light-meetings" in low or "meetup-join" in low or "launcher.html" in low:
        try:
            from teams_profile_launcher import _to_platform_launcher_url

            rebuilt = _to_platform_launcher_url(url)
            if rebuilt and "launcher.html" in rebuilt.lower():
                return rebuilt
        except Exception:
            pass
    if "launcher.html" in low:
        return url
    return url


def resolve_teams_join_url(driver, join_php_url: str, timeout: float = 4.5) -> str:
    """
    فتح join.php داخل جلسة المنصة المصادَقة والتقاط رابط Teams النهائي.
    يُغلق التبويب فوراً بعد الالتقاط — لا بقاء في الاجتماع.
    """
    join_php_url = clean_scalar(join_php_url)
    if not join_php_url:
        return ""
    main = driver.current_window_handle
    before = list(driver.window_handles)
    try:
        driver.execute_script("window.open(arguments[0], '_blank');", join_php_url)
    except Exception:
        return ""
    deadline = time.time() + timeout
    new_handle = None
    while time.time() < deadline and new_handle is None:
        handles = driver.window_handles
        for h in handles:
            if h not in before:
                new_handle = h
                break
        time.sleep(0.12)
    if not new_handle:
        return ""
    captured = ""
    try:
        driver.switch_to.window(new_handle)
        while time.time() < deadline:
            current = clean_scalar(driver.current_url)
            low = current.lower()
            if any(x in low for x in ("teams.microsoft.com", "teams.live.com", "meetup-join", "launcher.html")):
                captured = preserve_teams_join_url(current)
                break
            # أحياناً تظهر صفحة وسيطة داخل LMS قبل التحويل
            time.sleep(0.15)
        if not captured:
            captured = preserve_teams_join_url(clean_scalar(driver.current_url))
            if "teammeeting" in captured.lower() or "jazanu.edu.sa" in captured.lower():
                captured = ""
    finally:
        try:
            driver.close()
        except Exception:
            pass
        try:
            driver.switch_to.window(main)
        except Exception:
            try:
                driver.switch_to.window(driver.window_handles[0])
            except Exception:
                pass
    return captured


def _page_status_and_join_link(driver) -> Dict[str, str]:
    """قراءة حالة اللقاء واستخراج رابط Teams الحقيقي عبر join.php عند الحاجة."""
    body = clean_scalar(driver.find_element(By.TAG_NAME, "body").text)
    low = body.lower()

    status = "غير متاح"
    note = ""
    join_link = ""
    join_php = ""

    upcoming_markers = ("المحاضرة قادمة", "اللقاء قادم", "لم تبدأ", "upcoming", "not started")
    ongoing_markers = ("الانضمام إلى اللقاء", "انضم إلى اللقاء", "انضمام إلى اللقاء", "جارٍ الآن", "join meeting", "join the meeting")
    ended_markers = ("انتهت", "المحاضرة منتهية", "اللقاء منتهٍ", "ended", "finished", "closed")

    if any(m in body for m in ended_markers) or any(m in low for m in ("ended", "finished")):
        status = "منتهية"
        note = "المحاضرة منتهية أو مغلقة"
    elif any(m in body for m in ongoing_markers) or "جارٍ الآن" in body:
        status = "جارية"
        note = "المحاضرة جارية"
    elif any(m in body for m in upcoming_markers) or "قادمة" in body:
        status = "قادمة"
        note = "المحاضرة قادمة — زر الانضمام غير متاح بعد"

    for anchor in driver.find_elements(By.CSS_SELECTOR, "a[href]"):
        href = clean_scalar(anchor.get_attribute("href"))
        text = clean_scalar(anchor.text)
        if not href:
            continue
        href_low = href.lower()
        if any(x in href_low for x in ("teams.microsoft.com", "teams.live.com", "meetup-join", "launcher.html")):
            join_link = preserve_teams_join_url(href)
            if status == "غير متاح":
                status = "جارية"
                note = "وُجد رابط Teams في الصفحة"
        if "teammeeting/join.php" in href_low:
            join_php = href
            if status == "غير متاح":
                status = "جارية"
                note = "زر الانضمام متاح"
            if any(k in text for k in ("الانضمام", "انضم", "Join")) and status == "غير متاح":
                status = "جارية"

    if join_php and not join_link and status not in ("منتهية", "قادمة"):
        # التقاط رابط Teams فقط للقاءات الجارية/المتاحة — يوفر ثوانٍ على المنتهية والقادمة
        resolved = resolve_teams_join_url(driver, join_php, timeout=4.0)
        if resolved:
            join_link = resolved
            note = "تم استخراج رابط انضمام Teams المباشر"
        else:
            # لا نضع join.php في الزر لأنه يعيد المستخدم لصفحة دخول LMS خارج الجلسة
            note = (note + " — تعذر استخراج رابط Teams المباشر حالياً").strip(" —")
    elif join_php and not join_link and status in ("منتهية", "قادمة"):
        note = note or ("المحاضرة منتهية" if status == "منتهية" else "المحاضرة قادمة")

    if status == "قادمة" and not note:
        note = "المحاضرة قادمة"
    if status == "جارية" and join_link:
        note = note or "اضغط زر الانضمام لفتح Teams في المتصفح"
    if status == "جارية" and not join_link:
        note = (note + " — افتح صفحة اللقاء من المنصة بعد تسجيل الدخول ثم اضغط الانضمام").strip(" —")

    return {
        "حالة اللقاء": status,
        "ملاحظة الحالة": note,
        "رابط الانضمام": join_link,
        "رابط join.php": join_php,
    }


def inspect_meeting_page(driver, meeting: Dict[str, str], wait_seconds: float = 0.6) -> Dict[str, str]:
    href = meeting.get("رابط صفحة اللقاء", "")
    detail = dict(meeting)
    detail.setdefault("حالة اللقاء", "غير متاح")
    detail.setdefault("ملاحظة الحالة", "")
    detail.setdefault("رابط الانضمام", "")
    if not href:
        detail["ملاحظة الحالة"] = "لا يوجد رابط لصفحة اللقاء"
        return detail
    _open_url(driver, href)
    time.sleep(wait_seconds)
    try:
        info = _page_status_and_join_link(driver)
        detail.update(info)
    except Exception as exc:
        detail["حالة اللقاء"] = "غير متاح"
        detail["ملاحظة الحالة"] = f"تعذر قراءة صفحة اللقاء: {exc.__class__.__name__}"

    # دعم الحالة من وقت البداية إن بقيت «غير متاح»
    if detail.get("حالة اللقاء") == "غير متاح" and meeting.get("وقت البداية"):
        try:
            start_dt = datetime.strptime(meeting["وقت البداية"], "%Y-%m-%d %H:%M")
            now = datetime.now()
            end_dt = start_dt + timedelta(hours=3)
            if now < start_dt:
                detail["حالة اللقاء"] = "قادمة"
                detail["ملاحظة الحالة"] = detail.get("ملاحظة الحالة") or "حسب وقت البداية: المحاضرة لم تبدأ بعد"
            elif start_dt <= now <= end_dt:
                detail["حالة اللقاء"] = "جارية"
                detail["ملاحظة الحالة"] = (
                    detail.get("ملاحظة الحالة")
                    or "حسب وقت البداية: ضمن نافذة المحاضرة"
                )
            else:
                detail["حالة اللقاء"] = "منتهية"
                detail["ملاحظة الحالة"] = detail.get("ملاحظة الحالة") or "حسب وقت البداية: انتهت نافذة المحاضرة"
        except Exception:
            pass
    return detail


def check_student_meetings(driver, student: pd.Series, options: TeamsMeetingOptions) -> Dict[str, Any]:
    """Login as section representative and list today's Teams meetings (display only)."""
    result: Dict[str, Any] = {
        "اسم الطالب": student_display_name(student),
        "الرقم الجامعي": student_academic_id(student),
        "رقم الهوية": clean_scalar(student.get("رقم الهوية", "")),
        "التخصص": clean_scalar(student.get("التخصص", "")),
        "الشعبة": clean_scalar(student.get("الشعبة", "")),
        "حالة الدخول": "لم يبدأ",
        "حالة الفحص": "لم يبدأ",
        "عدد اللقاءات": 0,
        "اسم المادة": "",
        "وقت البداية": "",
        "حالة اللقاء": "",
        "رابط صفحة اللقاء": "",
        "رابط الانضمام": "",
        "ملاحظة الحالة": "",
        "تعليمات للطالب": JOIN_INSTRUCTIONS,
        "يوجد محاضرة بالجدول": "نعم",
        "_meeting_rows": [],
    }

    if _is_cancelled(options):
        result["حالة الفحص"] = "أُوقفت العملية بواسطة المستخدم"
        result["حالة اللقاء"] = "ملغى"
        return result

    try:
        # سجّل الدخول من صفحة جامعة جازان أولاً، ثم افتح LMS.
        if not ensure_university_login(driver, student, fast=True):
            # محاولة ثانية أبطأ فقط عند الفشل
            if not ensure_university_login(driver, student, fast=False):
                result["حالة الدخول"] = "فشل تسجيل الدخول"
                result["حالة الفحص"] = "لم يتم الفحص"
                return result

        if _is_cancelled(options):
            result["حالة الدخول"] = "تم الدخول"
            result["حالة الفحص"] = "أُوقفت العملية بواسطة المستخدم"
            result["حالة اللقاء"] = "ملغى"
            return result

        result["حالة الدخول"] = "تم الدخول"
        lms_ok = False
        try:
            lms_ok = bool(navigate_to_lms_fast(driver))
        except Exception:
            lms_ok = False
        if not lms_ok:
            try:
                lms_ok = bool(navigate_to_lms(driver))
            except Exception:
                lms_ok = False
        if not lms_ok:
            result["حالة الفحص"] = "تعذر فتح المنصة التعليمية"
            return result

        if _is_cancelled(options):
            result["حالة الفحص"] = "أُوقفت العملية بواسطة المستخدم"
            result["حالة اللقاء"] = "ملغى"
            return result

        _open_url(driver, LMS_MY_COURSES_URL)
        time.sleep(0.25)
        meetings = collect_teammeeting_links(driver)
        if not meetings:
            _open_url(driver, LMS_MY_COURSES_URL)
            time.sleep(0.35)
            meetings = collect_teammeeting_links(driver)

        if _is_cancelled(options):
            result["حالة الفحص"] = "أُوقفت العملية بواسطة المستخدم"
            result["حالة اللقاء"] = "ملغى"
            return result

        meetings = [enrich_meeting_schedule_fields(m) for m in meetings]
        today = datetime.now()
        ref_date = next_weekday_date(options.target_day, today)
        filtered = [
            m
            for m in meetings
            if meeting_matches_filters(m, options.target_day, options.target_shift, reference_date=ref_date)
        ]
        # افحص الأقرب لوقت الآن أولاً (احتمال أعلى لوجود زر انضمام)
        def _meeting_priority(m: Dict[str, str]) -> tuple:
            dt = m.get("_parsed_dt")
            if isinstance(dt, datetime):
                return (0, abs((dt - today).total_seconds()))
            return (1, 0.0)

        filtered.sort(key=_meeting_priority)

        configured_limit = getattr(options, "max_meetings_inspect", None)
        inspect_limit = (
            max(1, int(configured_limit))
            if configured_limit is not None
            else len(filtered)
        )
        wait_s = float(getattr(options, "page_wait_seconds", 0.25) or 0.25)
        detailed: List[Dict[str, str]] = []
        for meeting in filtered[:inspect_limit]:
            if _is_cancelled(options):
                break
            row = inspect_meeting_page(driver, meeting, wait_s)
            row = enrich_meeting_schedule_fields(row)
            row["رابط زر الانضمام"] = preferred_join_url(row)
            row.pop("_parsed_dt", None)
            detailed.append(row)

        if _is_cancelled(options) and not detailed:
            result["حالة الفحص"] = "أُوقفت العملية بواسطة المستخدم"
            result["حالة اللقاء"] = "ملغى"
            return result

        result["_meeting_rows"] = detailed
        result["عدد اللقاءات"] = len(detailed)
        if detailed:
            result["اسم المادة"] = "\n".join(clean_scalar(r.get("اسم المادة", "")) for r in detailed if r.get("اسم المادة"))
            result["وقت البداية"] = "\n".join(clean_scalar(r.get("وقت البداية", "")) for r in detailed if r.get("وقت البداية"))
            result["حالة اللقاء"] = "\n".join(clean_scalar(r.get("حالة اللقاء", "")) for r in detailed if r.get("حالة اللقاء"))
            result["رابط صفحة اللقاء"] = "\n".join(
                clean_scalar(r.get("رابط صفحة اللقاء", "")) for r in detailed if r.get("رابط صفحة اللقاء")
            )
            result["رابط الانضمام"] = "\n".join(
                clean_scalar(r.get("رابط الانضمام", "")) for r in detailed if r.get("رابط الانضمام")
            )
            result["ملاحظة الحالة"] = "\n".join(
                clean_scalar(r.get("ملاحظة الحالة", "")) for r in detailed if r.get("ملاحظة الحالة")
            )
            has_join = any(
                clean_scalar(r.get("رابط صفحة اللقاء", ""))
                or clean_scalar(r.get("رابط join.php", ""))
                or preferred_join_url(r)
                for r in detailed
            )
            if has_join:
                result["حالة الفحص"] = "تم جمع لقاءات التيمز"
            else:
                result["حالة الفحص"] = "لا يوجد رابط للقاء"
                result["ملاحظة الحالة"] = (
                    "يوجد محاضرة لهذا الطالب، لكن لا يظهر زر/رابط انضمام في المنصة."
                )
        else:
            # الطالب ضمن نطاق اليوم/الدوام من الجدول — عدم ظهور الزر ≠ عدم وجود محاضرة
            result["حالة الفحص"] = "لا يوجد رابط للقاء"
            result["حالة اللقاء"] = "يوجد محاضرة بلا رابط"
            result["ملاحظة الحالة"] = (
                "يوجد محاضرة لهذا الطالب في الجدول لهذا اليوم/الدوام، "
                "لكن لم يُعثر على زر انضمام في المنصة التعليمية."
            )
            result["يوجد محاضرة بالجدول"] = "نعم"
        return result

    except Exception as exc:
        if _is_cancelled(options):
            result["حالة الفحص"] = "أُوقفت العملية بواسطة المستخدم"
            result["حالة اللقاء"] = "ملغى"
            return result
        result["حالة الفحص"] = f"لم يكتمل الفحص: {exc.__class__.__name__}"
        if result["حالة الدخول"] == "لم يبدأ":
            result["حالة الدخول"] = "فشل تسجيل الدخول"
        try:
            dump_debug_files(
                driver,
                f"teams_error_{result['الشعبة']}_{result['الرقم الجامعي']}",
                save_image=False,
            )
        except Exception:
            pass
        return result


def preferred_join_url(meeting: Dict[str, str]) -> str:
    """رابط زر الانضمام: صيغة المنصة launcher.html إن وُجدت."""
    teams = clean_scalar(meeting.get("رابط الانضمام", ""))
    low = teams.lower()
    if teams and any(
        x in low for x in ("teams.microsoft.com", "teams.live.com", "meetup-join", "launcher.html")
    ):
        return preserve_teams_join_url(teams)
    return ""


def _clone_result_for_student(template: Dict[str, Any], student: pd.Series) -> Dict[str, Any]:
    cloned = dict(template)
    cloned["اسم الطالب"] = student_display_name(student)
    cloned["الرقم الجامعي"] = student_academic_id(student)
    cloned["رقم الهوية"] = clean_scalar(student.get("رقم الهوية", ""))
    cloned["التخصص"] = clean_scalar(student.get("التخصص", "")) or clean_scalar(template.get("التخصص", ""))
    cloned["الشعبة"] = clean_scalar(student.get("الشعبة", "")) or clean_scalar(template.get("الشعبة", ""))
    meetings = []
    for meeting in template.get("_meeting_rows") or []:
        row = dict(meeting)
        row["رابط زر الانضمام"] = preferred_join_url(row)
        meetings.append(row)
    cloned["_meeting_rows"] = meetings
    if meetings:
        cloned["رابط الانضمام"] = "\n".join(
            preferred_join_url(m) for m in meetings if preferred_join_url(m)
        )
    return cloned


def flatten_meeting_details(results: List[Dict[str, Any]]) -> pd.DataFrame:
    rows: List[Dict[str, str]] = []
    for result in results:
        base = {
            "الشعبة": result.get("الشعبة", ""),
            "اسم الطالب": result.get("اسم الطالب", ""),
            "الرقم الجامعي": result.get("الرقم الجامعي", ""),
            "التخصص": result.get("التخصص", ""),
        }
        meetings = result.get("_meeting_rows") or []
        has_scheduled = clean_scalar(result.get("يوجد محاضرة بالجدول", "")) in {
            "نعم",
            "1",
            "true",
            "True",
        } or clean_scalar(result.get("حالة اللقاء", "")) == "يوجد محاضرة بلا رابط"
        # أي طالب دخل مسار جمع اليوم مفترض أن له محاضرة بالجدول ما لم يفشل الدخول قبل الفحص
        if not has_scheduled and clean_scalar(result.get("حالة الدخول", "")) == "تم الدخول":
            has_scheduled = True
        if not meetings:
            note = clean_scalar(result.get("ملاحظة الحالة", "")) or clean_scalar(
                result.get("حالة الفحص", "")
            )
            status = clean_scalar(result.get("حالة اللقاء", "")) or clean_scalar(
                result.get("حالة الفحص", "")
            )
            if has_scheduled and (
                "لا يوجد رابط" in status
                or "لا يوجد رابط" in note
                or "مطابقة" in status
                or not clean_scalar(result.get("رابط صفحة اللقاء", ""))
            ):
                status = "يوجد محاضرة بلا رابط"
                if "يوجد محاضرة" not in note:
                    note = (
                        "يوجد محاضرة لهذا الطالب في الجدول، لكن لا يوجد رابط/زر انضمام في المنصة."
                    )
            rows.append(
                {
                    **base,
                    "اسم المادة": clean_scalar(result.get("اسم المادة", "")),
                    "عنوان اللقاء": "",
                    "اليوم": clean_scalar(result.get("اليوم", "")),
                    "الدوام": clean_scalar(result.get("الدوام", "")),
                    "وقت البداية": clean_scalar(result.get("وقت البداية", "")),
                    "حالة اللقاء": status,
                    "رابط صفحة اللقاء": "",
                    "رابط join.php": "",
                    "رابط الانضمام": "",
                    "رابط زر الانضمام": "",
                    "ملاحظة الحالة": note,
                    "يوجد محاضرة بالجدول": "نعم" if has_scheduled else "لا",
                    "تعليمات للطالب": JOIN_INSTRUCTIONS,
                }
            )
            continue
        for meeting in meetings:
            join_url = preferred_join_url(meeting)
            page_url = clean_scalar(meeting.get("رابط صفحة اللقاء", ""))
            join_php = clean_scalar(meeting.get("رابط join.php", ""))
            status = clean_scalar(meeting.get("حالة اللقاء", ""))
            note = clean_scalar(meeting.get("ملاحظة الحالة", ""))
            if has_scheduled and not (page_url or join_php or join_url):
                status = status or "يوجد محاضرة بلا رابط"
                if "يوجد محاضرة" not in note:
                    note = (
                        "يوجد محاضرة لهذا الطالب، لكن لا يوجد رابط/زر انضمام ظاهر."
                    )
            rows.append(
                {
                    **base,
                    "اسم المادة": meeting.get("اسم المادة", "")
                    or clean_scalar(result.get("اسم المادة", "")),
                    "عنوان اللقاء": meeting.get("عنوان اللقاء", ""),
                    "اليوم": meeting.get("اليوم", "") or clean_scalar(result.get("اليوم", "")),
                    "الدوام": meeting.get("الدوام", "") or clean_scalar(result.get("الدوام", "")),
                    "وقت البداية": meeting.get("وقت البداية", ""),
                    "حالة اللقاء": status,
                    "رابط صفحة اللقاء": page_url,
                    "رابط join.php": join_php,
                    "رابط الانضمام": meeting.get("رابط الانضمام", ""),
                    "رابط زر الانضمام": join_url,
                    "ملاحظة الحالة": note,
                    "يوجد محاضرة بالجدول": "نعم" if has_scheduled else "لا",
                    "تعليمات للطالب": JOIN_INSTRUCTIONS,
                }
            )
    columns = [
        "الشعبة",
        "اسم الطالب",
        "الرقم الجامعي",
        "التخصص",
        "اسم المادة",
        "عنوان اللقاء",
        "اليوم",
        "الدوام",
        "وقت البداية",
        "حالة اللقاء",
        "رابط صفحة اللقاء",
        "رابط join.php",
        "رابط الانضمام",
        "رابط زر الانضمام",
        "ملاحظة الحالة",
        "يوجد محاضرة بالجدول",
        "تعليمات للطالب",
    ]
    if not rows:
        return pd.DataFrame(columns=columns)
    df = pd.DataFrame(rows)
    for col in columns:
        if col not in df.columns:
            df[col] = ""
    return df[columns]


def run_teams_meeting_checks(
    students_df: pd.DataFrame,
    options: TeamsMeetingOptions,
    progress_callback: Optional[ProgressCallback] = None,
    driver_holder: Optional[Dict[str, Any]] = None,
) -> pd.DataFrame:
    """
    جمع لقاءات التيمز لكل طلاب القائمة.
    يُفحص ممثل واحد لكل شعبة لاستخراج الروابط، ثم تُوزَّع النتيجة على جميع طلاب نفس الشعبة.
    options.cancel_event يوقف الجمع فوراً ويغلق المتصفح.
    """
    target_df = students_df.copy().reset_index(drop=True)
    if options.max_students:
        target_df = target_df.head(options.max_students)

    results: List[Dict[str, Any]] = []
    driver = None
    total = len(target_df)
    done = 0
    try:
        if _is_cancelled(options):
            summary_df = pd.DataFrame()
            summary_df.attrs["meeting_details"] = pd.DataFrame()
            summary_df.attrs["cancelled"] = True
            return summary_df

        driver = init_chrome_driver(
            headless=options.headless,
            fast=True,
            allow_edge_fallback=True,
        )
        if driver_holder is not None:
            driver_holder["driver"] = driver
        if "الشعبة" not in target_df.columns:
            groups = [("بدون شعبة", target_df)]
        elif "التخصص" in target_df.columns:
            groups = list(
                target_df.groupby(
                    [target_df["الشعبة"].map(clean_scalar), target_df["التخصص"].map(clean_scalar)],
                    sort=False,
                )
            )
        else:
            groups = list(target_df.groupby(target_df["الشعبة"].map(clean_scalar), sort=False))

        for section_id, section_df in groups:
            if _is_cancelled(options):
                break
            section_df = section_df.reset_index(drop=True)
            probe = section_df.iloc[0]
            template = check_student_meetings(driver, probe, options)
            for _, student in section_df.iterrows():
                if _is_cancelled(options):
                    cancelled_row = _clone_result_for_student(template, student)
                    cancelled_row["حالة الفحص"] = "أُوقفت العملية بواسطة المستخدم"
                    cancelled_row["حالة اللقاء"] = "ملغى"
                    cancelled_row["_meeting_rows"] = []
                    results.append(cancelled_row)
                    done += 1
                    if progress_callback:
                        progress_callback(done, total, cancelled_row)
                    continue
                result = _clone_result_for_student(template, student)
                # إن فشل دخول الممثل، سجّل ذلك لكل طلاب الشعبة بوضوح
                if template.get("حالة الدخول") != "تم الدخول":
                    result["حالة الدخول"] = template.get("حالة الدخول", "فشل تسجيل الدخول")
                    result["حالة الفحص"] = template.get("حالة الفحص", "لم يتم الفحص")
                results.append(result)
                done += 1
                if progress_callback:
                    progress_callback(done, total, result)

            if _is_cancelled(options):
                break

            browser_died = False
            try:
                browser_died = not logout_session(driver)
            except Exception:
                browser_died = True
            if browser_died or _is_cancelled(options):
                force_close_driver(driver)
                if driver_holder is not None:
                    driver_holder["driver"] = None
                remaining = done < total and not _is_cancelled(options)
                driver = (
                    init_chrome_driver(
                        headless=options.headless,
                        fast=True,
                        allow_edge_fallback=True,
                    )
                    if remaining
                    else None
                )
                if driver_holder is not None:
                    driver_holder["driver"] = driver
                continue
            time.sleep(0.05)
    finally:
        force_close_driver(driver)
        if driver_holder is not None:
            driver_holder["driver"] = None

    summary_rows = [{k: v for k, v in r.items() if k != "_meeting_rows"} for r in results]
    summary_df = pd.DataFrame(summary_rows)
    details_df = flatten_meeting_details(results)
    summary_df.attrs["meeting_details"] = details_df
    summary_df.attrs["cancelled"] = bool(_is_cancelled(options))
    return summary_df


class TeamsCollectJob:
    """جمع محاضرات التيمز في الخلفية مع دعم الإلغاء."""

    def __init__(self) -> None:
        import threading

        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.driver_holder: Dict[str, Any] = {"driver": None}
        self.running = False
        self.finished = False
        self.cancelled = False
        self.total = 0
        self.done = 0
        self.current = ""
        self.status = ""
        self.report: Optional[pd.DataFrame] = None
        self.details: Optional[pd.DataFrame] = None
        self.live_rows: List[Dict[str, Any]] = []
        self.error = ""

    def request_cancel(self) -> None:
        self.cancel.set()
        with self.lock:
            self.cancelled = True
            self.status = "جاري إيقاف جمع اللقاءات…"
            driver = self.driver_holder.get("driver")
        if driver is not None:
            try:
                force_close_driver(driver)
            except Exception:
                pass
            self.driver_holder["driver"] = None

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "running": self.running,
                "finished": self.finished,
                "cancelled": self.cancelled,
                "total": self.total,
                "done": self.done,
                "current": self.current,
                "status": self.status,
                "error": self.error,
                "live_count": len(self.live_rows),
            }


def start_teams_collect_job(
    students_df: pd.DataFrame,
    options: TeamsMeetingOptions,
    schedule_map: Optional[Dict[str, Dict[str, str]]] = None,
    enrich_fn: Optional[Callable[[Dict[str, Any], Dict[str, Dict[str, str]]], Dict[str, Any]]] = None,
) -> TeamsCollectJob:
    """تشغيل جمع اللقاءات في خيط خلفية مع إمكانية الإلغاء من الواجهة."""
    import threading

    job = TeamsCollectJob()
    job.total = len(students_df)
    job.running = True
    job.status = "جاري التحضير…"
    options.cancel_event = job.cancel
    schedule_map = schedule_map or {}

    def _runner() -> None:
        try:

            def on_progress(current: int, total: int, result: Dict[str, Any]) -> None:
                row = dict(result)
                if enrich_fn is not None:
                    try:
                        row = enrich_fn(row, schedule_map)
                    except Exception:
                        pass
                public = {k: v for k, v in row.items() if not str(k).startswith("_")}
                with job.lock:
                    job.done = current
                    job.total = total
                    job.current = clean_scalar(public.get("اسم الطالب", ""))
                    job.status = clean_scalar(public.get("حالة الفحص", "")) or "جاري الجمع…"
                    job.live_rows.append(public)
                    try:
                        detail_part = flatten_meeting_details([row])
                        if job.details is None or job.details.empty:
                            job.details = detail_part
                        elif not detail_part.empty:
                            job.details = pd.concat([job.details, detail_part], ignore_index=True)
                        job.report = pd.DataFrame(list(job.live_rows))
                    except Exception:
                        job.report = pd.DataFrame(list(job.live_rows))

            report_df = run_teams_meeting_checks(
                students_df,
                options,
                progress_callback=on_progress,
                driver_holder=job.driver_holder,
            )
            details = getattr(report_df, "attrs", {}).get("meeting_details")
            cancelled = bool(getattr(report_df, "attrs", {}).get("cancelled")) or job.cancel.is_set()

            if enrich_fn is not None and isinstance(report_df, pd.DataFrame) and not report_df.empty:
                report_df = pd.DataFrame(
                    [enrich_fn(r, schedule_map) for r in report_df.to_dict(orient="records")]
                )
            if enrich_fn is not None and isinstance(details, pd.DataFrame) and not details.empty:
                details = pd.DataFrame(
                    [enrich_fn(r, schedule_map) for r in details.to_dict(orient="records")]
                )

            with job.lock:
                job.report = report_df if isinstance(report_df, pd.DataFrame) else pd.DataFrame()
                job.details = details if isinstance(details, pd.DataFrame) else pd.DataFrame()
                job.cancelled = cancelled
                job.finished = True
                job.running = False
                job.current = ""
                job.status = "تم الإيقاف" if cancelled else "اكتمل الجمع"
                job.done = len(job.report) if isinstance(job.report, pd.DataFrame) else job.done
        except Exception as exc:
            with job.lock:
                job.error = f"{exc.__class__.__name__}: {exc}"
                job.finished = True
                job.running = False
                job.status = "خطأ"
                if job.cancel.is_set():
                    job.cancelled = True
                    job.status = "تم الإيقاف"

    threading.Thread(target=_runner, daemon=True).start()
    return job
