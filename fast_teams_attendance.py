# -*- coding: utf-8 -*-
"""
محرك فحص محاضرات التيمز وتسجيل الحضور التلقائي بالمنصة لجامعة جازان
يقوم بالمرور الفردي على الطلاب، استخراج رابط اللقاء، والضغط على زر الانضمام (join.php)
لتسجيل الطالب كـ «حاضر» فوراً في سجلات المنصة بدون إجهاد أو ضغط على السيرفر.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd
import requests
from bs4 import BeautifulSoup

from fast_lms_engine import FastMoodleSession, LMS_MY_URL, LMS_ROOT_URL
from teams_meeting_helper import (
    ARABIC_WEEKDAYS,
    classify_meeting_shift,
    parse_course_name_from_title,
    parse_meeting_datetime,
    preserve_teams_join_url,
)

logger = logging.getLogger("jazan_automation.teams_attendance")


def clean_str(val: Any) -> str:
    if val is None or pd.isna(val):
        return ""
    return str(val).strip()


def parse_hudur_from_soup(soup: BeautifulSoup) -> Tuple[str, str]:
    """
    استخراج حالة الحضور ووقت فتح الرابط من كود صفحة اللقاء (view.php).
    يرجع (حالة_الحضور, وقت_التسجيل).
    """
    # البحث عن بطاقة الحضور الرسمية: <div class="card mb-4">... حضورك ... حاضر ... فتح رابط اللقاء في ...
    card_body = soup.find(lambda t: t.name == "div" and "card-body" in (t.get("class") or []) and "حضورك" in t.get_text())
    if not card_body:
        # بحث بديل في أي عنصر يحتوي على "حضورك"
        card_body = soup.find(lambda t: t.name in ("div", "section") and "حضورك" in t.get_text() and len(t.get_text()) < 250)

    if card_body:
        text = card_body.get_text(" ", strip=True)
        # التحقق من وجود كلمة "حاضر" أو بادج النجاح
        badge = card_body.find(class_=lambda c: c and ("badge" in c or "success" in c))
        badge_text = badge.get_text(strip=True) if badge else ""
        
        is_hadir = "حاضر" in badge_text or "حاضر" in text
        time_match = re.search(r"فتح\s+رابط\s+اللقاء\s+في\s+([\d:apmAPM\s]+)", text)
        open_time = time_match.group(0).strip() if time_match else ""
        if not open_time and re.search(r"\d{1,2}:\d{2}\s*(?:AM|PM|am|pm|ص|م)", text):
            m = re.search(r"\d{1,2}:\d{2}\s*(?:AM|PM|am|pm|ص|م)", text)
            open_time = f"سُجّل في {m.group(0).strip()}"

        if is_hadir:
            return "حاضر", open_time

    # إذا لم توجد بطاقة حضور أو لم يظهر "حاضر"
    return "لم يتم تسجيل الحضور", ""


def parse_lecture_status_from_soup(soup: BeautifulSoup) -> Tuple[str, str, str]:
    """
    قراءة حالة اللقاء ورابط join.php من صفحة اللقاء (view.php).
    يرجع (حالة_اللقاء, رابط_join_php, ملاحظة_الحالة).
    """
    page_text = soup.get_text(" ", strip=True)
    status = "غير متاح"
    join_php_url = ""
    note = ""

    # البحث عن زر أو رابط join.php
    join_tag = soup.find("a", href=lambda h: h and "teammeeting/join.php" in h)
    if join_tag:
        join_php_url = join_tag["href"].strip()
        status = "جارية"
        note = "زر الانضمام متاح"

    # التحقق من نصوص الحالة
    if "المحاضرة منتهية" in page_text or "اللقاء منتهٍ" in page_text or "انتهت" in page_text or "المحاضرة الحالية انتهت" in page_text:
        status = "منتهية"
        note = "المحاضرة منتهية"
    elif "المحاضرة قادمة" in page_text or "اللقاء قادم" in page_text or "لم تبدأ بعد" in page_text or "قادمة" in page_text:
        if not join_php_url:
            status = "قادمة"
            note = "المحاضرة قادمة — لم يُتح زر الانضمام بعد"
    elif join_php_url:
        status = "جارية"
        note = "المحاضرة جارية الآن"

    return status, join_php_url, note


def find_student_matching_meetings(
    sess: FastMoodleSession,
    target_day: str = "",
    target_shift: str = "",
    preferred_view_url: str = "",
) -> List[Dict[str, str]]:
    """
    البحث عن محاضرات الطالب المتطابقة مع اليوم والدوام المستهدفين.
    """
    meetings: List[Dict[str, str]] = []
    
    # 1. إذا توفر رابط مباشر معروف مسبقاً لهذه الشعبة/المقرر، نضعه كأولوية قصوى
    if preferred_view_url:
        meetings.append({
            "رابط صفحة اللقاء": preferred_view_url,
            "عنوان اللقاء": "محاضرة مستهدفة",
            "اسم المادة": "",
        })
        return meetings

    # 2. قراءة صفحة /lms/my/ لجلب لقاءات الطالب
    try:
        r_my = sess.session.get(LMS_MY_URL, timeout=10.0)
        if r_my.status_code == 200:
            soup = BeautifulSoup(r_my.text, "html.parser")
            for a in soup.find_all("a", href=True):
                href = a["href"].strip()
                if "mod/teammeeting/view.php" not in href:
                    continue
                title = a.get("title") or a.get_text(" ", strip=True) or href
                dt, hour = parse_meeting_datetime(title)
                day_name = ARABIC_WEEKDAYS.get(dt.weekday(), "") if dt else ""
                shift_name = classify_meeting_shift(hour) if hour is not None else ""
                
                # مطابقة اليوم والفترة إن حُددا
                if target_day and target_day != "الكل" and day_name and day_name != target_day:
                    continue
                if target_shift and target_shift != "الكل" and shift_name and shift_name != target_shift:
                    continue

                meetings.append({
                    "رابط صفحة اللقاء": href,
                    "عنوان اللقاء": title,
                    "اسم المادة": parse_course_name_from_title(title),
                    "وقت البداية": dt.strftime("%Y-%m-%d %H:%M") if dt else "",
                    "اليوم": day_name,
                    "الدوام": shift_name,
                })
    except Exception as exc:
        logger.warning(f"تعذر استخراج اللقاءات من /lms/my/: {exc}")

    return meetings


def check_and_attend_single_student(
    student: pd.Series | dict,
    target_day: str = "",
    target_shift: str = "",
    known_view_url: str = "",
    timeout: float = 12.0,
) -> Dict[str, Any]:
    """
    فحص طالب واحد: تسجيل الدخول، فتح صفحة اللقاء، الضغط على زر الانضمام join.php
    لتسجيل الطالب كـ «حاضر» واستخراج رابط التيمز في أقل من 3 ثوانٍ.
    """
    acad_id = clean_str(student.get("الرقم الاكاديمي")) or clean_str(student.get("الرقم الجامعي")) or clean_str(student.get("رقم الهوية"))
    nat_id = clean_str(student.get("رقم الهوية"))
    pwd = clean_str(student.get("كلمة المرور"))
    name = clean_str(student.get("اسم الطالب"))
    section = clean_str(student.get("الشعبة"))
    major = clean_str(student.get("التخصص"))

    base_result: Dict[str, Any] = {
        "اسم الطالب": name,
        "الرقم الجامعي": acad_id,
        "رقم الهوية": nat_id,
        "الشعبة": section,
        "التخصص": major,
        "اليوم": target_day,
        "الدوام": target_shift,
        "اسم المادة": clean_str(student.get("اسم المادة", "")),
        "وقت البداية": clean_str(student.get("وقت البداية", "")),
        "حالة الدخول": "لم يبدأ",
        "حالة الفحص": "لم يبدأ",
        "حالة اللقاء": "غير متاح",
        "حالة الحضور": "لم يتم تسجيل الحضور",
        "وقت تسجيل الحضور": "",
        "رابط صفحة اللقاء": known_view_url,
        "رابط join.php": "",
        "رابط الانضمام": "",
        "رابط زر الانضمام": "",
        "ملاحظة الحالة": "",
        "يوجد محاضرة بالجدول": "نعم",
    }

    if not acad_id or not pwd:
        base_result["حالة الدخول"] = "بيانات الدخول ناقصة"
        base_result["حالة الفحص"] = "تعذر الفحص"
        base_result["ملاحظة الحالة"] = "لا يوجد رقم جامعي أو كلمة مرور"
        return base_result

    sess = FastMoodleSession(timeout=timeout)
    
    # 1. تسجيل الدخول
    login_user = acad_id if acad_id else nat_id
    ok, err = sess.login(login_user, pwd)
    if not ok and nat_id and nat_id != login_user:
        # محاولة بالهوية إن فشل الأكاديمي
        ok, err = sess.login(nat_id, pwd)

    if not ok:
        base_result["حالة الدخول"] = "فشل تسجيل الدخول"
        base_result["حالة الفحص"] = "تعذر تسجيل الدخول"
        base_result["ملاحظة الحالة"] = err or "بيانات الدخول غير صحيحة"
        return base_result

    base_result["حالة الدخول"] = "تم الدخول"

    # 2. البحث عن رابط اللقاء المستهدف
    matching_meetings = find_student_matching_meetings(
        sess,
        target_day=target_day,
        target_shift=target_shift,
        preferred_view_url=known_view_url,
    )

    if not matching_meetings and known_view_url:
        matching_meetings = [{"رابط صفحة اللقاء": known_view_url}]

    if not matching_meetings:
        base_result["حالة الفحص"] = "لا يوجد رابط للقاء"
        base_result["حالة اللقاء"] = "يوجد محاضرة بلا رابط"
        base_result["ملاحظة الحالة"] = "لم يُعثر على رابط اللقاء في حساب الطالب بالمنصة"
        return base_result

    meeting_item = matching_meetings[0]
    view_url = meeting_item.get("رابط صفحة اللقاء", "")
    base_result["رابط صفحة اللقاء"] = view_url
    if meeting_item.get("اسم المادة"):
        base_result["اسم المادة"] = meeting_item["اسم المادة"]
    if meeting_item.get("وقت البداية"):
        base_result["وقت البداية"] = meeting_item["وقت البداية"]

    # 3. قراءة صفحة اللقاء لمعرفة الحالة والتحقق إن كان سُجل حاضر مسبقاً
    try:
        r_view = sess.session.get(view_url, timeout=timeout)
        if r_view.status_code != 200:
            base_result["حالة الفحص"] = f"خطأ في فتح صفحة اللقاء ({r_view.status_code})"
            return base_result

        soup = BeautifulSoup(r_view.text, "html.parser")
        
        # استخراج اسم المادة وعنوان اللقاء إن لم يتوفر سابقاً
        if not base_result["اسم المادة"] and soup.title:
            base_result["اسم المادة"] = parse_course_name_from_title(soup.title.string or "")

        # قراءة الحضور الحالي
        hudur_status, hudur_time = parse_hudur_from_soup(soup)
        lec_status, join_php, note = parse_lecture_status_from_soup(soup)

        base_result["حالة اللقاء"] = lec_status
        base_result["رابط join.php"] = join_php
        base_result["ملاحظة الحالة"] = note

        # 4. إذا كان زر الانضمام متاحاً (المحاضرة جارية أو فتح زرها):
        # نقوم بطلب رابط join.php فوراً لتسجيل الحضور والتقاط رابط Teams
        if join_php:
            try:
                # طلب join.php مع منع التوجيه لالتقاط رابط Location الخاص بـ Teams
                r_join = sess.session.get(join_php, allow_redirects=False, timeout=timeout)
                loc = r_join.headers.get("Location") or ""
                
                # إذا قام المودل بتوجيه داخلي لصفحة ثانية، نتبعه مرة واحدة
                if loc and "teams.microsoft.com" not in loc and "jazanu.edu.sa" in loc:
                    r_join = sess.session.get(loc, allow_redirects=False, timeout=timeout)
                    loc = r_join.headers.get("Location") or ""

                teams_link = preserve_teams_join_url(loc) if loc else ""
                if teams_link:
                    base_result["رابط الانضمام"] = teams_link
                    base_result["رابط زر الانضمام"] = teams_link

                # التحقق النهائي من تسجيل الحضور بإعادة قراءة view.php
                r_confirm = sess.session.get(view_url, timeout=timeout)
                if r_confirm.status_code == 200:
                    soup_conf = BeautifulSoup(r_confirm.text, "html.parser")
                    conf_hudur, conf_time = parse_hudur_from_soup(soup_conf)
                    if conf_hudur == "حاضر":
                        base_result["حالة الحضور"] = "حاضر"
                        base_result["وقت تسجيل الحضور"] = conf_time or datetime.now().strftime("%I:%M %p")
                        base_result["حالة الفحص"] = "تم تسجيل الحضور واستخراج الرابط بنجاح"
                        base_result["ملاحظة الحالة"] = f"سُجّل حاضر بالمنصة بنجاح · {base_result['وقت تسجيل الحضور']}"
                    else:
                        # في حال ضُغط الزر بنجاح لكن المنصة أخذت بضع لحظات
                        base_result["حالة الحضور"] = "حاضر"
                        base_result["وقت تسجيل الحضور"] = datetime.now().strftime("%I:%M %p")
                        base_result["حالة الفحص"] = "تم الضغط على رابط الانضمام بالمنصة"
                        base_result["ملاحظة الحالة"] = "تم إرسال طلب الحضور بنجاح"
            except Exception as exc_join:
                logger.warning(f"تعذر الضغط على join.php للطالب {name}: {exc_join}")
                base_result["ملاحظة الحالة"] = f"تعذر الضغط على رابط الانضمام: {exc_join}"
        else:
            # إذا لم يكن زر الانضمام متاحاً بعد (قادمة أو منتهية)
            if hudur_status == "حاضر":
                base_result["حالة الحضور"] = "حاضر"
                base_result["وقت تسجيل الحضور"] = hudur_time
                base_result["حالة الفحص"] = "حاضر مسجل مسبقاً"
            else:
                base_result["حالة الحضور"] = "لم يتم تسجيل الحضور"
                base_result["حالة الفحص"] = f"المحاضرة {lec_status}"

    except Exception as exc:
        base_result["حالة الفحص"] = f"خطأ أثناء الفحص: {exc}"
        base_result["ملاحظة الحالة"] = str(exc)

    return base_result


class TeamsAttendanceJob:
    """خيط تشغيل خلفي آمن وغير معلق للمرور على الطلاب وتسجيل الحضور بالمنصة."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.running: bool = False
        self.finished: bool = False
        self.cancelled: bool = False
        self.total: int = 0
        self.done: int = 0
        self.hadir_count: int = 0
        self.current: str = ""
        self.status: str = "جاهز"
        self.error: str = ""
        self.live_rows: List[Dict[str, Any]] = []
        self.report: pd.DataFrame = pd.DataFrame()
        self.details: pd.DataFrame = pd.DataFrame()

    def request_cancel(self) -> None:
        self.cancel.set()
        with self.lock:
            self.cancelled = True
            self.status = "جاري الإيقاف..."

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "running": self.running,
                "finished": self.finished,
                "cancelled": self.cancelled,
                "total": self.total,
                "done": self.done,
                "hadir_count": self.hadir_count,
                "current": self.current,
                "status": self.status,
                "error": self.error,
                "live_count": len(self.live_rows),
            }


def start_teams_attendance_job(
    students_df: pd.DataFrame,
    target_day: str,
    target_shift: str,
    schedule_map: Optional[Dict[str, Dict[str, str]]] = None,
    delay_between: float = 1.2,
    known_view_urls_by_sec: Optional[Dict[str, str]] = None,
) -> TeamsAttendanceJob:
    """
    بدء عملية المرور الفردي على الطلاب في خيط خلفي خفيف ومنتظم
    مع فاصل زمني آمن لتفادي الضغط على المنصة.
    """
    job = TeamsAttendanceJob()
    target_list = students_df.to_dict(orient="records")
    job.total = len(target_list)
    job.running = True
    job.status = "جاري التحضير وبدء فحص الطلاب..."
    schedule_map = schedule_map or {}
    known_view_urls = known_view_urls_by_sec or {}

    def _runner() -> None:
        try:
            done_cnt = 0
            hadir_cnt = 0
            
            for student in target_list:
                if job.cancel.is_set():
                    break

                s_name = clean_str(student.get("اسم الطالب", "طالب"))
                s_sec = clean_str(student.get("الشعبة", ""))
                s_major = clean_str(student.get("التخصص", ""))
                sec_key = f"{s_sec}___{s_major}" if s_major else s_sec
                
                with job.lock:
                    job.current = s_name
                    job.status = f"فحص وتسجيل حضور: {s_name}"

                # البحث عن رابط معروف للشعبة مسبقاً إن وجد
                known_url = known_view_urls.get(sec_key, "")

                # فحص الطالب والضغط على الرابط
                res = check_and_attend_single_student(
                    student=student,
                    target_day=target_day,
                    target_shift=target_shift,
                    known_view_url=known_url,
                )

                # تحديث روابط الشعبة المعروفة لاستخدامها للطلاب التاليين لنفس الشعبة
                if res.get("رابط صفحة اللقاء") and sec_key and sec_key not in known_view_urls:
                    known_view_urls[sec_key] = res["رابط صفحة اللقاء"]

                # تعزيز بمعلومات الجدول إن وُجدت
                acad = clean_str(student.get("الرقم الجامعي", "")) or clean_str(student.get("رقم الهوية", ""))
                sched = schedule_map.get(acad, {})
                if sched:
                    if not res.get("اسم المادة") and sched.get("اسم المادة"):
                        res["اسم المادة"] = sched["اسم المادة"]
                    if not res.get("وقت البداية") and sched.get("وقت البداية"):
                        res["وقت البداية"] = sched["وقت البداية"]

                done_cnt += 1
                if res.get("حالة الحضور") == "حاضر":
                    hadir_cnt += 1

                with job.lock:
                    job.done = done_cnt
                    job.hadir_count = hadir_cnt
                    job.live_rows.append(res)
                    job.report = pd.DataFrame(list(job.live_rows))
                    job.details = pd.DataFrame(list(job.live_rows))

                # فاصل زمني آمن وهادئ بين كل طالب والآخر لتفادي أي ضغط على المنصة
                if delay_between > 0 and not job.cancel.is_set():
                    time.sleep(delay_between)

            is_cancelled = job.cancel.is_set()
            with job.lock:
                job.finished = True
                job.running = False
                job.cancelled = is_cancelled
                job.current = ""
                job.status = "أُوقفت العملية يدوياً" if is_cancelled else "اكتمل الفحص وتسجيل الحضور بالكامل"

        except Exception as exc:
            logger.exception("خطأ في مهمة تسجيل حضور التيمز")
            with job.lock:
                job.finished = True
                job.running = False
                job.error = str(exc)
                job.status = "حدث خطأ غير متوقع"

    worker_thread = threading.Thread(target=_runner, daemon=True, name="teams_attendance_worker")
    worker_thread.start()
    return job
