# -*- coding: utf-8 -*-
"""
Fast LMS Engine for Jazan University Platform & Moodle LMS.
Uses direct, lightweight HTTP requests (requests.Session) instead of heavy Selenium browsers.
Provides high-speed assignment, quiz, and comprehensive scanning with multi-threading support.
"""
from __future__ import annotations

import concurrent.futures
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup

from assignment_checker import parse_moodle_datetime


PLATFORM_BASE_URL = "https://platform.jazanu.edu.sa"
LOGIN_URL = f"{PLATFORM_BASE_URL}/login"
LMS_LOGIN_URL = f"{PLATFORM_BASE_URL}/login-lms"
LMS_ROOT_URL = f"{PLATFORM_BASE_URL}/lms"
LMS_MY_URL = f"{LMS_ROOT_URL}/my/"
LMS_COURSES_URL = f"{LMS_ROOT_URL}/my/courses.php"
LMS_AJAX_SERVICE_URL = f"{LMS_ROOT_URL}/lib/ajax/service.php"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,"
        "image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7"
    ),
    "Accept-Encoding": "gzip, deflate",
    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
    "Connection": "keep-alive",
}


def clean_val(val: Any) -> str:
    if val is None or pd.isna(val):
        return ""
    if isinstance(val, float) and val.is_integer():
        return str(int(val)).strip()
    return str(val).strip()


def normalize_subject_key(text: str) -> str:
    text = clean_val(text).lower()
    text = (
        text.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ة", "ه")
        .replace("ى", "ي")
    )
    return re.sub(r"\s+", " ", text).strip()


@dataclass
class FastCheckResult:
    student_name: str = ""
    academic_id: str = ""
    national_id: str = ""
    section: str = ""
    major: str = ""
    login_status: str = "ناجح"
    check_status: str = "مكتمل"
    error_message: str = ""
    elapsed_seconds: float = 0.0
    
    # Assignments summary
    has_assignments: str = "لا"
    total_assignments: int = 0
    checked_assignments: int = 0
    submitted_assignments: int = 0
    pending_assignments: int = 0
    closed_unsubmitted_assignments: int = 0
    assignment_rows: List[Dict[str, Any]] = field(default_factory=list)
    
    # Quizzes summary
    has_quizzes: str = "لا"
    total_quizzes: int = 0
    available_quizzes: int = 0
    finished_quizzes: int = 0
    quiz_student_status: str = "لا يوجد اختبارات متاحة"
    quiz_rows: List[Dict[str, Any]] = field(default_factory=list)


def is_real_moodle_grade(val: str) -> bool:
    if not val:
        return False
    v = clean_val(val).strip()
    if not v or v in {"-", "–", "—", "ـ", "غير متاح", "لم يتم وضع علامة بعد", "لا توجد علامة"}:
        return False
    if re.match(r"^[-–—\s]*/\s*\d+", v):
        return False
    m = re.search(r"(\d+(?:\.\d+)?)", v)
    return bool(m)


MOODLE_DATE_REGEX = re.compile(
    r'(?:(?:الأحد|الإثنين|الاثنين|الثلاثاء|الأربعاء|الاربعاء|الخميس|الجمعة|السبت|Sunday|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|يوم\s+\S+)[،,\s]+)?'
    r'\d{1,2}\s+(?:يناير|فبراير|مارس|أبريل|ابريل|مايو|يونيو|يوليو|أغسطس|اغسطس|سبتمبر|أكتوبر|اكتوبر|نوفمبر|ديسمبر|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4}'
    r'(?:[،,\s]+(?:الساعة\s+)?\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM|صباحاً|مساءً|ص|م)?)?',
    re.I
)


def _clean_moodle_date(raw: str) -> str:
    if not raw:
        return ""
    m = MOODLE_DATE_REGEX.search(raw)
    if m:
        return m.group(0).strip()
    v = re.split(r"(?:[مسيأ]?ُ?غلق|إغلاق|متطلبات|قم بحل|لديك|المحاولات)", raw)[0].strip()
    return v if len(v) >= 5 else ""


def extract_quiz_dates_from_soup(soup: BeautifulSoup) -> Tuple[str, str]:
    """Accurately extracts opening (مفتوح) and closing (يُغلق) dates from Moodle quiz page."""
    opens_at = ""
    closes_at = ""

    # 1. First, check modern Moodle activity-dates / activity-information container
    dates_container = soup.find(class_=lambda c: c and ("activity-dates" in c or "activity-information" in c or "activity-header" in c))
    search_nodes = [dates_container] if dates_container else []
    search_nodes.append(soup)

    for node in search_nodes:
        if not node:
            continue
        for el in node.find_all(True):
            t = el.get_text(" ", strip=True)
            if not opens_at:
                m_open = re.search(r"(?:مفتوح|تاريخ الفتح|يفتح|بدأ في|Opens?)\s*[:：]\s*([^\n<]{5,120})", t)
                if m_open:
                    val = _clean_moodle_date(m_open.group(1))
                    if val:
                        opens_at = val

            if not closes_at:
                m_close = re.search(r"(?:يُ?غلق|سيُ?غلق|أُ?غلق|مغلق|تاريخ الإغلاق|ينتهي في|Closes?|Closed?)\s*[:：]?\s*([^\n<]{5,120})", t)
                if m_close:
                    val = _clean_moodle_date(m_close.group(1))
                    if val:
                        closes_at = val

            if opens_at and closes_at:
                break
        if opens_at or closes_at:
            break

    # 2. Regex fallback across whole page text if still missing
    if not opens_at or not closes_at:
        page_text = soup.get_text("\n", strip=True)
        for line in page_text.splitlines():
            line_str = line.strip()
            if not opens_at and any(k in line_str for k in ["مفتوح:", "يفتح:", "Opens:"]):
                parts = re.split(r"[:：]", line_str, 1)
                if len(parts) > 1:
                    val = _clean_moodle_date(parts[1])
                    if val:
                        opens_at = val
            if not closes_at and any(k in line_str for k in ["يُغلق:", "يغلق:", "سيغلق:", "مغلق:", "أغلق هذا الاختبار في", "Closes:", "Closed:"]):
                parts = re.split(r"[:：]", line_str, 1)
                if len(parts) > 1:
                    val = _clean_moodle_date(parts[1])
                    if val:
                        closes_at = val

    return opens_at, closes_at


class FastMoodleSession:
    """Manages direct HTTP session for a single student."""

    def __init__(self, timeout: float = 12.0):
        self.session = requests.Session()
        self.session.headers.update(DEFAULT_HEADERS)
        self.session.trust_env = False  # Avoid proxy interception
        self.timeout = timeout
        self.sesskey: Optional[str] = None
        self.course_page_cache: Dict[str, str] = {}

    def get_course_page(self, course_id: str) -> str:
        """Cached retrieval of course/view.php to avoid re-downloading large course pages multiple times."""
        if course_id in self.course_page_cache:
            return self.course_page_cache[course_id]
        course_url = f"{LMS_ROOT_URL}/course/view.php?id={course_id}"
        try:
            rc = self.session.get(course_url, timeout=self.timeout)
            if rc.status_code == 200:
                self.course_page_cache[course_id] = rc.text
                return rc.text
        except Exception:
            pass
        return ""

    def login(self, username: str, password: str) -> Tuple[bool, str]:
        """Logs student into the main platform and authorizes Moodle SSO session."""
        try:
            # 1. Fetch login page to extract CSRF token
            r_page = self.session.get(LOGIN_URL, timeout=self.timeout)
            if r_page.status_code != 200:
                return False, f"فشل فتح صفحة تسجيل الدخول (HTTP {r_page.status_code})"
            
            soup = BeautifulSoup(r_page.text, "html.parser")
            token_input = soup.find("input", {"name": "_token"})
            if not token_input or not token_input.get("value"):
                return False, "تعذر استخراج رمز الحماية CSRF"
            
            csrf_token = token_input["value"]

            # 2. POST login form
            payload = {
                "_token": csrf_token,
                "login_type": "id",
                "user_name": username,
                "password": password,
                "remember": "1",
            }
            r_login = self.session.post(LOGIN_URL, data=payload, timeout=self.timeout)
            
            # Check if still on /login or error displayed
            if "/login" in (r_login.url or "").lower() and "platform" not in (r_login.url or "").lower():
                soup_err = BeautifulSoup(r_login.text, "html.parser")
                alert = soup_err.find(class_=lambda c: c and ("alert" in c or "error" in c))
                err_text = alert.get_text(strip=True) if alert else "بيانات الدخول غير صحيحة"
                return False, err_text

            # 3. Enter Moodle LMS via SSO redirect
            r_lms = self.session.get(LMS_LOGIN_URL, timeout=self.timeout + 4.0)
            if "/login" in (r_lms.url or "").lower() and "/lms" not in (r_lms.url or "").lower():
                return False, "فشل الانتقال إلى منصة LMS التعليمية"

            # 4. Extract Moodle sesskey
            m = re.search(r'sesskey=([a-zA-Z0-9]+)', r_lms.text)
            if m:
                self.sesskey = m.group(1)
            else:
                r_my = self.session.get(LMS_MY_URL, timeout=self.timeout)
                m2 = re.search(r'sesskey=([a-zA-Z0-9]+)', r_my.text)
                if m2:
                    self.sesskey = m2.group(1)

            return True, ""
        except requests.exceptions.Timeout:
            return False, "انتهت مهلة الاتصال بالخادم"
        except Exception as exc:
            return False, f"خطأ شبكة: {exc}"

    def get_enrolled_courses(self) -> List[Dict[str, str]]:
        """Retrieves enrolled courses list using Moodle AJAX service or HTML fallback."""
        courses: List[Dict[str, str]] = []
        if self.sesskey:
            try:
                srv_url = f"{LMS_AJAX_SERVICE_URL}?sesskey={self.sesskey}"
                srv_payload = [
                    {
                        "index": 0,
                        "methodname": "core_course_get_enrolled_courses_by_timeline_classification",
                        "args": {
                            "offset": 0,
                            "limit": 0,
                            "classification": "all",
                            "sort": "fullname",
                        },
                    }
                ]
                r_srv = self.session.post(srv_url, json=srv_payload, timeout=self.timeout)
                if r_srv.status_code == 200:
                    data = r_srv.json()
                    raw_courses = data[0].get("data", {}).get("courses", [])
                    for rc in raw_courses:
                        cid = clean_val(rc.get("id"))
                        cname = clean_val(rc.get("fullname"))
                        if cid and cid != "1":
                            courses.append({"id": cid, "name": cname})
            except Exception:
                pass

        if not courses:
            try:
                r_ov = self.session.get(
                    f"{LMS_ROOT_URL}/grade/report/overview/index.php", timeout=self.timeout
                )
                soup = BeautifulSoup(r_ov.text, "html.parser")
                seen = set()
                for a in soup.find_all("a", href=True):
                    m = re.search(r"course/view\.php\?id=(\d+)", a["href"])
                    if m:
                        cid = m.group(1)
                        if cid not in seen and cid != "1":
                            seen.add(cid)
                            courses.append({"id": cid, "name": a.get_text(strip=True)})
            except Exception:
                pass

        return courses

    def inspect_assignment_details(self, assign_url: str) -> Dict[str, Any]:
        """Inspects mod/assign/view.php to accurately determine submission capability and dates."""
        res = {
            "state": "لم يتم تقديم تسليمات",
            "badge_type": "pending",
            "badge_text": "لم يتم تقديم تسليمات",
            "can_submit_now": False,
            "is_submitted": False,
            "sub_status": "",
            "opens_at": "",
            "due_at": "",
            "time_remaining": "",
            "action_buttons": [],
            "note": "",
        }
        try:
            r = self.session.get(assign_url, timeout=self.timeout)
            if r.status_code != 200:
                return res

            soup = BeautifulSoup(r.text, "html.parser")
            main = soup.find("div", {"role": "main"}) or soup.find("section", {"id": "region-main"}) or soup.body
            text = main.get_text(" ", strip=True) if main else soup.get_text(" ", strip=True)

            # 1. Dates
            date_div = soup.find("div", class_=lambda x: x and ("activity-dates" in x or "activity-information" in x))
            d_text = date_div.get_text(" ", strip=True) if date_div else text
            m1 = re.search(r"(?:تفتح|المتاح|متاح من)[:：]\s*(.+?)(?=(?:تستحق|المستحق|تاريخ الاستحقاق)[:：]|$)", d_text)
            m2 = re.search(r"(?:تستحق|المستحق|تاريخ الاستحقاق)[:：]\s*(.+?)(?=\s*(?:الزمن|حالة|$))", d_text)
            opens_at = m1.group(1).strip() if m1 else ""
            due_at = m2.group(1).strip() if m2 else ""
            res["opens_at"] = opens_at
            res["due_at"] = due_at

            # 2. Buttons
            has_add = bool(soup.find(lambda tag: tag.name in ["button", "input", "a"] and any(k in (tag.get("value") or tag.get_text(strip=True) or "") for k in ["أضف تسليم", "إضافة تسليم", "Add submission"])))
            has_edit = bool(soup.find(lambda tag: tag.name in ["button", "input", "a"] and any(k in (tag.get("value") or tag.get_text(strip=True) or "") for k in ["تحرير التسليم", "تعديل التسليم", "Edit submission"])))
            has_remove = bool(soup.find(lambda tag: tag.name in ["button", "input", "a"] and any(k in (tag.get("value") or tag.get_text(strip=True) or "") for k in ["إزالة التسليم", "حذف التسليم", "Remove submission"])))

            if has_add:
                res["action_buttons"].append("أضف تسليم")
            if has_edit:
                res["action_buttons"].append("تحرير التسليم")
            if has_remove:
                res["action_buttons"].append("إزالة التسليم")

            # 3. Submission table
            sub_status = ""
            time_remaining = ""
            table = soup.find("table", class_=lambda x: x and ("generaltable" in x or "submissionsummarytable" in x))
            if table:
                for tr in table.find_all("tr"):
                    th = tr.find(["th", "td"])
                    tds = tr.find_all("td")
                    td = tds[-1] if tds else None
                    if th and td:
                        th_txt = th.get_text(strip=True)
                        td_txt = td.get_text(strip=True)
                        if "حالة التسليم" in th_txt:
                            sub_status = td_txt
                        elif "الزمن المتبقي" in th_txt:
                            time_remaining = td_txt

            res["sub_status"] = sub_status
            res["time_remaining"] = time_remaining

            is_sub = (
                "مسلّمة للتقييم" in sub_status
                or "مسلمة للتقييم" in sub_status
                or has_edit
                or has_remove
            )
            res["is_submitted"] = is_sub

            # 4. State classification
            if is_sub:
                res["state"] = "مسلّمة (قابلة للتحرير)" if has_edit else "مسلّمة للتقييم"
                res["badge_type"] = "submitted"
                res["badge_text"] = "تم التسليم (مسلّمة للتقييم) ✅"
                res["can_submit_now"] = False
                res["note"] = "تم تقديم التسليم بنجاح" + (" · قابلة للتحرير" if has_edit else "")
            elif has_add:
                res["state"] = "تحتاج إلى تسليم"
                res["badge_type"] = "needs_submission"
                res["badge_text"] = "تحتاج إلى تسليم ⚡"
                res["can_submit_now"] = True
                res["note"] = f"متاح للتسليم الآن · متبقي {time_remaining}" if time_remaining else "متاح للتسليم الآن"
            elif opens_at and any(k in d_text for k in ["تفتح:", "المتاح:"]):
                res["state"] = "لم تفتح بعد · ستفتح في الوقت المحدد"
                res["badge_type"] = "scheduled"
                res["badge_text"] = f"لم تفتح بعد · ستفتح في الوقت المحدد ({opens_at}) ⏳"
                res["can_submit_now"] = False
                res["note"] = f"سوف يفتح التسليم في: {opens_at}"
            elif any(k in text for k in ["انتهت فترة التسليم", "هذا الواجب مغلق", "متأخر بـ"]) or (due_at and "باقية" not in time_remaining):
                res["state"] = "منتهية (انتهى وقت التسليم)"
                res["badge_type"] = "closed"
                res["badge_text"] = "منتهية (انتهى وقت التسليم) 🔒"
                res["can_submit_now"] = False
                res["note"] = "انتهت فترة التسليم المحددة في المنصة"
            else:
                res["state"] = "لم يتم تقديم تسليمات"
                res["badge_type"] = "pending"
                res["badge_text"] = "لم يتم تقديم تسليمات"
                res["can_submit_now"] = False
                res["note"] = sub_status or "حالة التسليم غير ظاهرة"
        except Exception:
            pass
        return res

    def check_course_assignments(self, course_id: str, course_name: str) -> List[Dict[str, Any]]:
        """Fetches and parses assignments for a specific course with accurate submission capability detection."""
        results: List[Dict[str, Any]] = []
        seen_urls = set()

        url = f"{LMS_ROOT_URL}/mod/assign/index.php?id={course_id}"
        try:
            r = self.session.get(url, timeout=self.timeout)
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "html.parser")
                table = soup.find("table", {"class": "generaltable"})
                if table:
                    headers = [th.get_text(strip=True) for th in table.find_all("th")]
                    col_map = {}
                    for idx, h in enumerate(headers):
                        if any(k in h for k in ("واجب", "اسم")):
                            col_map["title"] = idx
                        elif any(k in h for k in ("استحقاق", "تاريخ")):
                            col_map["due"] = idx
                        elif any(k in h for k in ("تسليم", "حالة")):
                            col_map["status"] = idx
                        elif any(k in h for k in ("درجة", "علامة")):
                            col_map["grade"] = idx
                        elif "قسم" in h:
                            col_map["section_topic"] = idx

                    for tr in table.find_all("tr"):
                        cells = tr.find_all("td")
                        if not cells:
                            continue
                        cell_texts = [td.get_text(strip=True) for td in cells]
                        a_tag = tr.find("a", href=True)
                        if not a_tag:
                            continue
                        assign_url = urljoin(url, a_tag["href"])
                        seen_urls.add(assign_url)
                        assign_title = a_tag.get_text(strip=True) or (cell_texts[col_map.get("title", 1)] if len(cell_texts) > 1 else "")
                        
                        due_date = cell_texts[col_map.get("due", 2)] if col_map.get("due") is not None and col_map["due"] < len(cell_texts) else ""
                        sub_status = cell_texts[col_map.get("status", 3)] if col_map.get("status") is not None and col_map["status"] < len(cell_texts) else ""
                        grade = cell_texts[col_map.get("grade", 4)] if col_map.get("grade") is not None and col_map["grade"] < len(cell_texts) else ""
                        topic = cell_texts[col_map.get("section_topic", 0)] if col_map.get("section_topic") is not None and col_map["section_topic"] < len(cell_texts) else ""

                        # Smart skip: If already confirmed submitted in index table, skip downloading subpage
                        is_already_submitted = (
                            any(k in sub_status for k in ["مُسلَّمة", "مسلَّمة", "مُسلّم", "مسلّم", "مقدمة", "تم التقييم", "submitted", "graded"])
                            or is_real_moodle_grade(grade)
                        )
                        if is_already_submitted:
                            details = {
                                "state": "مُسلّم",
                                "badge_type": "success",
                                "badge_text": "مُسلّم",
                                "can_submit_now": False,
                                "is_submitted": True,
                                "sub_status": sub_status or "مُسلّم للتقييم",
                                "opens_at": "",
                                "due_at": due_date,
                                "time_remaining": "",
                                "note": "",
                            }
                        else:
                            # Deep inspection of the assignment view page ONLY when not submitted
                            details = self.inspect_assignment_details(assign_url)

                        results.append({
                            "course_id": course_id,
                            "course_name": course_name,
                            "title": assign_title,
                            "url": assign_url,
                            "due_date": details["due_at"] or due_date,
                            "opens_at": details["opens_at"],
                            "submission_status": details["sub_status"] or sub_status,
                            "grade": grade,
                            "section_topic": topic,
                            "is_submitted": details["is_submitted"],
                            "can_submit_now": details["can_submit_now"],
                            "state": details["state"],
                            "badge_text": details["badge_text"],
                            "badge_type": details["badge_type"],
                            "time_remaining": details["time_remaining"],
                            "note": details["note"],
                        })
        except Exception:
            pass

        # 2. Comprehensive check: scan main course view page (from cache) to capture any assignments not in index table!
        try:
            course_html = self.get_course_page(course_id)
            if course_html:
                sc = BeautifulSoup(course_html, "html.parser")
                course_url = f"{LMS_ROOT_URL}/course/view.php?id={course_id}"
                for a in sc.find_all("a", href=True):
                    href = a["href"]
                    if "mod/assign/view.php" in href:
                        assign_url = urljoin(course_url, href)
                        if assign_url in seen_urls:
                            continue
                        seen_urls.add(assign_url)

                        span = a.find("span", {"class": "instancename"})
                        if span:
                            for h in span.find_all(class_=lambda c: c and "accesshide" in str(c)):
                                h.decompose()
                            assign_title = span.get_text(" ", strip=True)
                        else:
                            assign_title = a.get_text(" ", strip=True)

                        for suffix in ["واجب", "الواجب", "مهمة"]:
                            if assign_title.endswith(suffix):
                                assign_title = assign_title[:-len(suffix)].strip()
                        if not assign_title:
                            assign_title = "واجب"

                        details = self.inspect_assignment_details(assign_url)

                        results.append({
                            "course_id": course_id,
                            "course_name": course_name,
                            "title": assign_title,
                            "url": assign_url,
                            "due_date": details["due_at"] or "",
                            "opens_at": details["opens_at"],
                            "submission_status": details["sub_status"] or "غير مسلّم",
                            "grade": "",
                            "section_topic": "",
                            "is_submitted": details["is_submitted"],
                            "can_submit_now": details["can_submit_now"],
                            "state": details["state"],
                            "badge_text": details["badge_text"],
                            "badge_type": details["badge_type"],
                            "time_remaining": details["time_remaining"],
                            "note": details["note"],
                        })
        except Exception:
            pass

        return results

    def inspect_quiz_details(self, quiz_url: str, has_grade_hint: bool = False) -> Dict[str, Any]:
        """Inspects mod/quiz/view.php to accurately determine real attempt state and buttons."""
        res = {
            "can_attempt": "لا",
            "q_status": "غير متاح",
            "att_status": "حالة المحاولة غير ظاهرة",
            "attempt_buttons": [],
            "allowed_attempts": 1,
            "completed_attempts": 0,
            "time_limit": "",
            "opens_at": "",
            "closes_at": "",
        }
        try:
            r = self.session.get(quiz_url, timeout=self.timeout)
            if r.status_code != 200:
                return res
            soup = BeautifulSoup(r.text, "html.parser")
            opens_at_val, closes_at_val = extract_quiz_dates_from_soup(soup)
            res["opens_at"] = opens_at_val
            res["closes_at"] = closes_at_val

            main_div = soup.find("div", {"role": "main"}) or soup.find("section", {"id": "region-main"}) or soup.body
            text = main_div.get_text(" ", strip=True) if main_div else soup.get_text(" ", strip=True)
            text_lower = text.lower()

            # 1. Check for attempt forms (startattempt.php / attempt.php)
            has_attempt_action = False
            for form in soup.find_all("form"):
                action = (form.get("action") or "").lower()
                if any(k in action for k in ["startattempt.php", "attempt.php", "processattempt.php"]):
                    has_attempt_action = True
                    break

            # 2. Check for attempt buttons (distinguishing initial attempt vs re-attempt vs continue)
            initial_attempt_markers = [
                "أداء الاختبار الآن", "أداء الاختبار", "قم بأداء الاختبار الآن", "قم بأداء الاختبار",
                "محاولة الاختبار الآن", "محاولة الاختبار", "قم بمحاولة الاختبار الآن", "قم بمحاولة الاختبار",
                "ابدأ الاختبار", "بدء الاختبار", "بدء المحاولة", "attempt quiz now", "attempt quiz", "start attempt"
            ]
            reattempt_markers = [
                "إعادة أداء الاختبار", "إعادة أداء الاختبار الآن", "إعادة محاولة الاختبار",
                "إعادة المحاولة", "إعادة الاختبار", "re-attempt quiz", "reattempt quiz"
            ]
            continue_markers = [
                "الاستمرار في آخر محاولة", "استئناف المحاولة", "متابعة المحاولة", "استكمال المحاولة",
                "continue the last attempt", "continue attempt"
            ]

            has_reattempt = False
            has_initial_attempt = False
            has_continue = False

            for btn in soup.find_all(["button", "input", "a"]):
                val = (btn.get("value") or btn.get_text(strip=True) or "").strip()
                val_clean = " ".join(val.split())
                val_clean_lower = val_clean.lower()

                if any(k in val_clean for k in reattempt_markers) or "re-attempt" in val_clean_lower or "reattempt" in val_clean_lower:
                    has_reattempt = True
                    if val_clean not in res["attempt_buttons"]:
                        res["attempt_buttons"].append(val_clean)
                elif any(k in val_clean for k in continue_markers) or "continue the last" in val_clean_lower:
                    has_continue = True
                    if val_clean not in res["attempt_buttons"]:
                        res["attempt_buttons"].append(val_clean)
                elif any(k in val_clean for k in initial_attempt_markers) or any(k in val_clean_lower for k in ["attempt quiz", "start attempt"]):
                    has_initial_attempt = True
                    if val_clean not in res["attempt_buttons"]:
                        res["attempt_buttons"].append(val_clean)

            # 3. Check info boxes (allowed attempts, time limit)
            for box in soup.find_all("div", class_=lambda x: x and ("quizinfo" in x or "box" in x or "card" in x)):
                box_txt = box.get_text(" ", strip=True)
                if "المحاولات المسموح بها:" in box_txt:
                    m = re.search(r"المحاولات المسموح بها:\s*(\d+)", box_txt)
                    if m:
                        res["allowed_attempts"] = int(m.group(1))
                if "الحد الزمني:" in box_txt:
                    res["time_limit"] = box_txt.partition("الحد الزمني:")[2].strip()

            # 4. Check previous completed attempts table
            completed_attempts = 0
            in_progress_attempt = False
            summary_table = soup.find("table", class_=lambda x: x and ("quizattemptsummary" in x or "generaltable" in x)) or soup.find("table")
            if summary_table:
                for tr in summary_table.find_all("tr"):
                    row_txt = tr.get_text(" ", strip=True)
                    if any(k in row_txt for k in ["منتهية", "Finished", "اكتملت", "تم التسليم", "تم الإرسال", "مُسلّم", "Submitted"]):
                        completed_attempts += 1
                    if any(k in row_txt for k in ["قيد التنفيذ", "In progress"]):
                        in_progress_attempt = True
            res["completed_attempts"] = completed_attempts

            # 5. Check closed / unavailable markers
            is_closed = any(k in text for k in [
                "هذا الاختبار غير متاح حالياً",
                "هذا الاختبار غير متاح",
                "هذا الاختبار مغلق",
                "تم إغلاق هذا الاختبار",
                "أغلق هذا الاختبار في",
                "The quiz closed on",
                "This quiz is not currently available",
                "غير مسموح بأي محاولات أخرى",
                "لم تتم إضافة أي أسئلة بعد",
            ])

            # Classify - بدقة متناهية وفق رغبة المستخدم:
            # 1. إذا اختبر الطالب وأنهى محاولته وظهر "إعادة أداء الاختبار"، أو أتم محاولاته المتاحة
            if has_reattempt or (completed_attempts > 0 and not has_continue and not has_initial_attempt):
                res["can_attempt"] = "لا"
                res["q_status"] = "مكتمل"
                res["att_status"] = "محاولة مكتملة"

            # 2. إذا كانت هناك محاولة جارية قيد التنفيذ
            elif has_continue or in_progress_attempt:
                res["can_attempt"] = "نعم"
                res["q_status"] = "متاح"
                res["att_status"] = "محاولة غير مكتملة"

            # 3. محاولة متاحة لأول مرة (لم تبدأ أي محاولة بعد ويوجد زر أداء/بدء الاختبار)
            elif (has_initial_attempt or (has_attempt_action and not has_reattempt)) and completed_attempts == 0 and not is_closed:
                res["can_attempt"] = "نعم"
                res["q_status"] = "متاح"
                res["att_status"] = "لم تبدأ محاولة"

            # 4. الاختبار مغلق أو منتهي
            elif is_closed:
                res["can_attempt"] = "لا"
                if completed_attempts > 0:
                    res["q_status"] = "مكتمل"
                    res["att_status"] = "محاولة مكتملة"
                else:
                    res["q_status"] = "مغلق"
                    res["att_status"] = "مغلق"

            # 5. قادم
            elif "لن يكون متاحاً حتى" in text or "will not be available until" in text_lower:
                res["can_attempt"] = "لا"
                res["q_status"] = "قادم"
                res["att_status"] = "لم تبدأ محاولة"

            # 6. غير متاح
            else:
                res["can_attempt"] = "لا"
                res["q_status"] = "غير متاح"
                res["att_status"] = "غير متاح"

        except Exception as e:
            res["_error"] = str(e)
        return res

    def check_course_quizzes(self, course_id: str, course_name: str) -> List[Dict[str, Any]]:
        """Fetches and parses quizzes for a specific course with accurate attempt detection."""
        results: List[Dict[str, Any]] = []
        seen_urls = set()

        # 1. First: try mod/quiz/index.php
        url = f"{LMS_ROOT_URL}/mod/quiz/index.php?id={course_id}"
        try:
            r = self.session.get(url, timeout=self.timeout)
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "html.parser")
                table = soup.find("table", {"class": "generaltable"})
                if table:
                    headers = [th.get_text(strip=True) for th in table.find_all("th")]
                    col_map = {}
                    for idx, h in enumerate(headers):
                        if any(k in h for k in ("اسم", "اختبار")):
                            col_map["title"] = idx
                        elif any(k in h for k in ("يغلق", "تاريخ", "موعد")):
                            col_map["closes"] = idx
                        elif any(k in h for k in ("درجة", "علامة")):
                            col_map["grade"] = idx

                    for tr in table.find_all("tr"):
                        cells = tr.find_all("td")
                        if not cells:
                            continue
                        cell_texts = [td.get_text(strip=True) for td in cells]
                        a_tag = tr.find("a", href=True)
                        if not a_tag:
                            continue
                        raw_href = a_tag["href"]
                        quiz_url = urljoin(url, raw_href)
                        seen_urls.add(quiz_url)
                        quiz_title = a_tag.get_text(strip=True) or (cell_texts[col_map.get("title", 1)] if len(cell_texts) > 1 else "")
                        closes = cell_texts[col_map.get("closes", 2)] if col_map.get("closes") is not None and col_map["closes"] < len(cell_texts) else ""
                        grade = cell_texts[col_map.get("grade", 3)] if col_map.get("grade") is not None and col_map["grade"] < len(cell_texts) else ""
                        has_grade = is_real_moodle_grade(grade)

                        # Smart skip: If the quiz ended in the past (over 2 days ago) AND already has a confirmed grade,
                        # skip fetching the individual quiz view page to save massive bandwidth!
                        is_past_quiz = False
                        if has_grade and closes:
                            try:
                                parsed_c = parse_moodle_datetime(closes)
                                if parsed_c and (datetime.now() - parsed_c).days > 2:
                                    is_past_quiz = True
                            except Exception:
                                pass

                        if is_past_quiz:
                            details = {
                                "can_attempt": "لا",
                                "q_status": "مكتمل",
                                "att_status": "محاولة مكتملة",
                                "attempt_buttons": [],
                                "allowed_attempts": 1,
                                "completed_attempts": 1,
                                "time_limit": "",
                                "opens_at": "",
                                "closes_at": closes,
                            }
                        else:
                            # Deep inspection of the quiz view page for real attempt button and exact dates
                            details = self.inspect_quiz_details(quiz_url, has_grade_hint=has_grade)

                        results.append({
                            "course_id": course_id,
                            "course_name": course_name,
                            "title": quiz_title,
                            "url": quiz_url,
                            "closes_at": details.get("closes_at") or closes,
                            "opens_at": details.get("opens_at") or "",
                            "grade": grade,
                            "has_grade": has_grade,
                            "can_attempt": details["can_attempt"],
                            "q_status": details["q_status"],
                            "att_status": details["att_status"],
                            "attempt_buttons": details["attempt_buttons"],
                            "allowed_attempts": details["allowed_attempts"],
                            "completed_attempts": details["completed_attempts"],
                            "time_limit": details["time_limit"],
                        })
        except Exception:
            pass

        # 2. Comprehensive check: scan main course view page (from cache) to capture any quizzes not in the index table!
        try:
            course_html = self.get_course_page(course_id)
            if course_html:
                sc = BeautifulSoup(course_html, "html.parser")
                course_url = f"{LMS_ROOT_URL}/course/view.php?id={course_id}"
                for a in sc.find_all("a", href=True):
                    href = a["href"]
                    if "mod/quiz/view.php" in href:
                        quiz_url = urljoin(course_url, href)
                        if quiz_url in seen_urls:
                            continue
                        seen_urls.add(quiz_url)

                        # Clean title extraction
                        span = a.find("span", {"class": "instancename"})
                        if span:
                            for h in span.find_all(class_=lambda c: c and "accesshide" in str(c)):
                                h.decompose()
                            quiz_title = span.get_text(" ", strip=True)
                        else:
                            quiz_title = a.get_text(" ", strip=True)

                        for suffix in ["إختبار", "اختبار"]:
                            if quiz_title.endswith(suffix):
                                quiz_title = quiz_title[:-len(suffix)].strip()
                        if not quiz_title:
                            quiz_title = "اختبار"

                        # Deep inspection
                        details = self.inspect_quiz_details(quiz_url, has_grade_hint=False)

                        results.append({
                            "course_id": course_id,
                            "course_name": course_name,
                            "title": quiz_title,
                            "url": quiz_url,
                            "closes_at": details.get("closes_at") or "",
                            "opens_at": details.get("opens_at") or "",
                            "grade": "",
                            "has_grade": False,
                            "can_attempt": details["can_attempt"],
                            "q_status": details["q_status"],
                            "att_status": details["att_status"],
                            "attempt_buttons": details["attempt_buttons"],
                            "allowed_attempts": details["allowed_attempts"],
                            "completed_attempts": details["completed_attempts"],
                            "time_limit": details["time_limit"],
                        })
        except Exception:
            pass

        return results


def check_single_student_fast(
    student: pd.Series | Dict[str, Any],
    check_assignments: bool = True,
    check_quizzes: bool = True,
    target_day: str = "الكل",
    allowed_subjects: Optional[List[str]] = None,
) -> FastCheckResult:
    """Executes full assignment and/or quiz check for a single student."""
    t0 = time.time()
    s_name = clean_val(student.get("اسم الطالب") or student.get("الاسم"))
    nat_id = clean_val(student.get("رقم الهوية") or student.get("الهوية"))
    acad_id = clean_val(student.get("الرقم الاكاديمي") or student.get("الرقم الجامعي"))
    password = clean_val(student.get("كلمة المرور") or student.get("كلمة السر"))
    section = clean_val(student.get("الشعبة"))
    major = clean_val(student.get("التخصص"))

    res = FastCheckResult(
        student_name=s_name,
        academic_id=acad_id,
        national_id=nat_id,
        section=section,
        major=major,
    )

    usernames = [u for u in [nat_id, acad_id] if u]
    if not usernames or not password:
        res.login_status = "بيانات الدخول ناقصة"
        res.check_status = "تعذر الفحص"
        res.error_message = "رقم الهوية أو كلمة المرور غير متوفرة"
        res.elapsed_seconds = round(time.time() - t0, 1)
        return res

    session = FastMoodleSession()
    logged_in = False
    err_msg = ""
    for u in usernames:
        ok, err = session.login(u, password)
        if ok:
            logged_in = True
            break
        err_msg = err

    if not logged_in:
        res.login_status = "فشل تسجيل الدخول"
        res.check_status = "تعذر الدخول"
        res.error_message = err_msg or "بيانات الدخول غير مقبولة"
        res.elapsed_seconds = round(time.time() - t0, 1)
        return res

    res.login_status = "ناجح"

    courses = session.get_enrolled_courses()
    if not courses:
        res.check_status = "لا توجد مقررات مسجلة"
        res.elapsed_seconds = round(time.time() - t0, 1)
        return res

    # Filter courses if specific subjects are targeted for this day/section
    if allowed_subjects and target_day != "الكل":
        norm_allowed = [normalize_subject_key(s) for s in allowed_subjects if s]
        filtered_courses = []
        for c in courses:
            c_norm = normalize_subject_key(c["name"])
            if any(a in c_norm for a in norm_allowed):
                filtered_courses.append(c)
        if filtered_courses:
            courses = filtered_courses

    all_assign_rows: List[Dict[str, Any]] = []
    all_quiz_rows: List[Dict[str, Any]] = []

    submitted_count = 0
    pending_count = 0

    for c in courses:
        cid = c["id"]
        cname = c["name"]

        # 1. Assignments
        if check_assignments:
            assigns = session.check_course_assignments(cid, cname)
            for a in assigns:
                can_sub = a.get("can_submit_now", False)
                is_sub = a.get("is_submitted", False)
                state = a.get("state", "لم يتم تقديم تسليمات")
                badge_text = a.get("badge_text", "لم يتم تقديم تسليمات")
                sub_status = a.get("submission_status", "")

                if can_sub:
                    pending_count += 1
                elif is_sub:
                    submitted_count += 1

                all_assign_rows.append({
                    "اليوم": target_day,
                    "الشعبة": section,
                    "اسم الطالب": s_name,
                    "الرقم الجامعي": acad_id,
                    "التخصص": major,
                    "اسم المادة": cname,
                    "رمز المقرر": cid,
                    "اسم الواجب": a["title"],
                    "تاريخ نزول الواجب": a.get("opens_at", ""),
                    "تاريخ الفتح": a.get("opens_at", ""),
                    "تاريخ الاستحقاق": a["due_date"],
                    "تاريخ الإغلاق": a["due_date"],
                    "حالة التسليم": sub_status or state,
                    "حالة الواجب": state,
                    "حالة الفحص": state,
                    "شارة الواجب": badge_text,
                    "مصدر الحالة": "LMS Moodle (Direct HTTP - Verified Page)",
                    "سبب الاستبعاد": "",
                    "قابل للتسليم": "نعم" if can_sub else "لا",
                    "الدرجة": a["grade"],
                    "الزمن المتبقي": a.get("time_remaining", ""),
                    "رابط الواجب": a["url"],
                    "رابط التحميل": a["url"],
                    "وصف الواجب": a.get("note", ""),
                    "قسم المقرر": a["section_topic"],
                })

        # 2. Quizzes
        if check_quizzes:
            quizzes = session.check_course_quizzes(cid, cname)
            for q in quizzes:
                can_att = q.get("can_attempt", "لا")
                q_status = q.get("q_status", "غير متاح")
                att_status = q.get("att_status", "غير متاح")
                q_opens = q.get("opens_at", "")
                q_closes = q.get("closes_at", "")

                if can_att == "نعم":
                    res.available_quizzes += 1
                    st_status = "يوجد محاولة متاحة للحل"
                elif q_status == "مكتمل" or att_status == "محاولة مكتملة" or q.get("has_grade") or q.get("completed_attempts", 0) > 0:
                    res.finished_quizzes += 1
                    st_status = "منجز"
                else:
                    st_status = "مغلق / غير متاح"

                btns = q.get("attempt_buttons", [])
                btn_note = f" (زر المنصة: {' · '.join(btns)})" if btns else ""

                # Determine quiz day
                exam_day = target_day
                if exam_day == "الكل":
                    for d_name in ["الأحد", "الإثنين", "الاثنين", "الثلاثاء", "الأربعاء", "الاربعاء", "الخميس", "الجمعة", "السبت"]:
                        if d_name in q_closes or d_name in q_opens:
                            exam_day = "الإثنين" if d_name == "الاثنين" else ("الأربعاء" if d_name == "الاربعاء" else d_name)
                            break

                all_quiz_rows.append({
                    "اليوم": exam_day,
                    "الشعبة": section,
                    "اسم المادة": cname,
                    "اسم الاختبار": q["title"],
                    "حالة الاختبار": q_status,
                    "حالة المحاولة": att_status,
                    "حالة الطالب": st_status,
                    "إمكانية المحاولة": can_att,
                    "وقت الفتح": q_opens,
                    "وقت الإغلاق": q_closes,
                    "مفتوح": q_opens or ("متاح الآن" if q_status == "متاح" else "غير متوفر"),
                    "يُغلق": q_closes or "غير متوفر",
                    "الدرجة": q["grade"],
                    "اسم الطالب": s_name,
                    "الرقم الجامعي": acad_id,
                    "رابط الاختبار": q["url"],
                    "أزرار المحاولة": " · ".join(btns),
                    "المحاولات المسموح بها": q.get("allowed_attempts", 1),
                    "المحاولات المنجزة": q.get("completed_attempts", 0),
                    "الحد الزمني": q.get("time_limit", ""),
                    "ملاحظة الفحص": (
                        f"يوجد زر محاولة متاح في المنصة{btn_note}"
                        if can_att == "نعم"
                        else f"حالة الاختبار: {q_status} · {att_status}"
                    ),
                    "مصدر الحالة": "LMS Moodle (Direct HTTP - Verified Page)",
                })

    # Summarize assignments
    res.total_assignments = len(all_assign_rows)
    res.checked_assignments = len(all_assign_rows)
    res.submitted_assignments = submitted_count
    res.pending_assignments = pending_count
    res.has_assignments = "نعم" if pending_count > 0 else "لا"
    res.assignment_rows = all_assign_rows

    # Summarize quizzes
    res.total_quizzes = len(all_quiz_rows)
    res.has_quizzes = "نعم" if res.available_quizzes > 0 else "لا"
    res.quiz_student_status = "يوجد اختبار متاح للحل" if res.available_quizzes > 0 else "كافة الكويزات منجزة"
    res.quiz_rows = all_quiz_rows

    parts = []
    if check_assignments:
        parts.append(f"{submitted_count} واجب مسلّم | {pending_count} يحتاج إلى تسليم")
    if check_quizzes:
        parts.append(f"{res.finished_quizzes} كويز منجز | {res.available_quizzes} متاح للحل")

    res.check_status = f"مكتمل ({len(courses)} مقررات): " + " · ".join(parts)
    res.elapsed_seconds = round(time.time() - t0, 1)
    return res


def run_fast_checks(
    students_df: pd.DataFrame,
    max_workers: int = 3,
    check_assignments: bool = True,
    check_quizzes: bool = True,
    target_day: str = "الكل",
    section_subjects_by_day: Optional[Dict[str, Dict[str, List[str]]]] = None,
    progress_callback: Optional[Callable[[int, int, Dict[str, Any]], None]] = None,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Runs concurrent fast HTTP checks for all students in students_df.
    Returns:
      (summary_df, assignment_details_df, quiz_details_df)
    """
    total = len(students_df)
    summary_rows: List[Dict[str, Any]] = []
    all_assignment_details: List[Dict[str, Any]] = []
    all_quiz_details: List[Dict[str, Any]] = []

    def _worker(student_row):
        sec = clean_val(student_row.get("الشعبة"))
        allowed = None
        if section_subjects_by_day and sec in section_subjects_by_day:
            day_map = section_subjects_by_day[sec]
            if target_day in day_map:
                allowed = day_map[target_day]
        return check_single_student_fast(
            student_row,
            check_assignments=check_assignments,
            check_quizzes=check_quizzes,
            target_day=target_day,
            allowed_subjects=allowed,
        )

    student_records = [row for _, row in students_df.iterrows()]
    completed_count = 0

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_student = {
            executor.submit(_worker, s): s
            for s in student_records
        }

        for future in concurrent.futures.as_completed(future_to_student):
            res: FastCheckResult = future.result()
            completed_count += 1

            actionable_assigns = [
                a for a in res.assignment_rows
                if not a.get("is_submitted") or str(a.get("حالة الفحص", "")).startswith("غير مسلّم")
            ]
            summary_item = {
                "اسم الطالب": res.student_name,
                "الرقم الجامعي": res.academic_id,
                "رقم الهوية": res.national_id,
                "التخصص": res.major,
                "الشعبة": res.section,
                "حالة الدخول": res.login_status,
                "حالة الفحص": res.check_status,
                "يوجد واجبات": res.has_assignments,
                "عدد الواجبات": len(actionable_assigns) if actionable_assigns else (res.pending_assignments or 0),
                "عدد الواجبات المفحوصة": res.checked_assignments,
                "عدد الواجبات المسلّمة": res.submitted_assignments,
                "عدد الواجبات المنتهية دون تسليم": res.pending_assignments,
                "واجبات تحتاج إلى تسليم": res.pending_assignments,
                "عدد الواجبات المعلقة": res.pending_assignments,
                "اسم المادة": " · ".join(dict.fromkeys(a["اسم المادة"] for a in actionable_assigns if a.get("اسم المادة"))),
                "اسم الواجب": " · ".join(dict.fromkeys(a["اسم الواجب"] for a in actionable_assigns if a.get("اسم الواجب"))),
                "رابط الواجب": "\n".join(dict.fromkeys(a["رابط الواجب"] for a in actionable_assigns if a.get("رابط الواجب"))),
                "تاريخ الاستحقاق": " · ".join(dict.fromkeys(a["تاريخ الاستحقاق"] for a in actionable_assigns if a.get("تاريخ الاستحقاق"))),
                "حالة التسليم": " · ".join(dict.fromkeys(a["حالة التسليم"] for a in actionable_assigns if a.get("حالة التسليم"))),
                "عدد الاختبارات": res.total_quizzes,
                "اختبارات متاحة": res.available_quizzes,
                "اختبارات منجزة": res.finished_quizzes,
                "حالة الاختبارات": res.quiz_student_status,
                "زمن الفحص (ثانية)": res.elapsed_seconds,
                "_assignment_rows": res.assignment_rows,
                "_quiz_rows": res.quiz_rows,
            }
            summary_rows.append(summary_item)
            all_assignment_details.extend(res.assignment_rows)
            all_quiz_details.extend(res.quiz_rows)

            if progress_callback:
                progress_callback(completed_count, total, summary_item)

    summary_df = pd.DataFrame(summary_rows)
    assign_df = pd.DataFrame(all_assignment_details)
    quiz_df = pd.DataFrame(all_quiz_details)

    summary_df.attrs["assignment_details"] = all_assignment_details
    summary_df.attrs["quiz_details"] = all_quiz_details
    summary_df.attrs["assignment_details_df"] = assign_df
    summary_df.attrs["quiz_details_df"] = quiz_df

    return summary_df, assign_df, quiz_df
