# -*- coding: utf-8 -*-
"""لوحة التحكم الموحدة: الطلاب، الجداول، التحضير، وفحص الواجبات."""
from __future__ import annotations

import base64
import hashlib
import io
import pickle
import re
import tempfile
import time
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote, urlparse

import pandas as pd
import streamlit as st

import importlib
import jazan_bot as _jazan_bot

_jazan_bot = importlib.reload(_jazan_bot)

import assignment_checker as _assignment_checker

_assignment_checker = importlib.reload(_assignment_checker)
AssignmentCheckOptions = _assignment_checker.AssignmentCheckOptions
filter_students = _assignment_checker.filter_students
prepare_students_from_upload = _assignment_checker.prepare_students_from_upload
run_assignment_checks = _assignment_checker.run_assignment_checks
student_academic_id = _assignment_checker.student_academic_id
student_display_name = _assignment_checker.student_display_name
summarize_assignment_details = _assignment_checker.summarize_assignment_details

import quiz_checker as _quiz_checker

_quiz_checker = importlib.reload(_quiz_checker)
QuizCheckOptions = _quiz_checker.QuizCheckOptions
run_quiz_checks = _quiz_checker.run_quiz_checks
summarize_quiz_details = _quiz_checker.summarize_quiz_details
filter_quiz_details_by_scope = _quiz_checker.filter_quiz_details_by_scope
filter_quiz_details_by_closing_window = _quiz_checker.filter_quiz_details_by_closing_window
filter_quiz_rows_for_scan = _quiz_checker.filter_quiz_rows_for_scan
parse_quiz_datetime = _quiz_checker.parse_quiz_datetime
import assignment_downloads as _assignment_downloads

_assignment_downloads = importlib.reload(_assignment_downloads)
build_assignment_download_groups = _assignment_downloads.build_assignment_download_groups
download_assignment_package = _assignment_downloads.download_assignment_package
import report_utils as _report_utils

_report_utils = importlib.reload(_report_utils)
_merge_section_reports = _report_utils.merge_section_reports
_merge_student_reports = _report_utils.merge_student_reports

import student_scan as _student_scan

_student_scan = importlib.reload(_student_scan)
SCAN_SELECTION_REPRESENTATIVE = _student_scan.SCAN_SELECTION_REPRESENTATIVE
SCAN_SELECTION_ALL = _student_scan.SCAN_SELECTION_ALL
SCAN_SELECTION_ENDPOINTS = _student_scan.SCAN_SELECTION_ENDPOINTS
SCAN_SELECTION_MODES = _student_scan.SCAN_SELECTION_MODES
select_students_for_scan = _student_scan.select_students_for_scan
build_scan_coverage_report = _student_scan.build_scan_coverage_report
student_record_key = _student_scan.student_record_key

try:
    import assignment_submit_launcher as _asl

    _asl = importlib.reload(_asl)
    spawn_submit_process = _asl.spawn_submit_process
    spawn_quiz_process = _asl.spawn_quiz_process
    spawn_attachment_process = _asl.spawn_attachment_process
    ACTIVITY_LAUNCH_LOG = _asl.ACTIVITY_LAUNCH_LOG
except Exception:
    try:
        from assignment_submit_launcher import (
            ACTIVITY_LAUNCH_LOG,
            spawn_attachment_process,
            spawn_quiz_process,
            spawn_submit_process,
        )
    except ImportError:
        ACTIVITY_LAUNCH_LOG = None
        spawn_submit_process = None  # type: ignore[assignment]
        spawn_quiz_process = None  # type: ignore[assignment]
        spawn_attachment_process = None  # type: ignore[assignment]
try:
    import teams_meeting_helper as _tmh

    # Streamlit يحتفظ بالوحدة في الذاكرة — أعد التحميل دائماً لالتقاط الحقول الجديدة
    _tmh = importlib.reload(_tmh)
    JOIN_INSTRUCTIONS = _tmh.JOIN_INSTRUCTIONS
    TeamsMeetingOptions = _tmh.TeamsMeetingOptions
    flatten_meeting_details = _tmh.flatten_meeting_details
    run_teams_meeting_checks = _tmh.run_teams_meeting_checks
    next_weekday_date = _tmh.next_weekday_date
    start_teams_collect_job = getattr(_tmh, "start_teams_collect_job", None)
except Exception as _tmh_exc:  # noqa: BLE001
    try:
        from teams_meeting_helper import (
            JOIN_INSTRUCTIONS,
            TeamsMeetingOptions,
            flatten_meeting_details,
            run_teams_meeting_checks,
            next_weekday_date,
            start_teams_collect_job,
        )
    except ImportError as exc:
        raise ImportError(f"تعذر تحميل teams_meeting_helper: {_tmh_exc}") from exc
try:
    import teams_profile_launcher as _tpl

    _tpl = importlib.reload(_tpl)
    spawn_join_process = _tpl.spawn_join_process
    spawn_join_all = getattr(_tpl, "spawn_join_all", None)
    run_magic_join_sequential = getattr(_tpl, "run_magic_join_sequential", None)
    start_magic_join_job = getattr(_tpl, "start_magic_join_job", None)
    _to_web_teams_url = _tpl._to_web_teams_url
    TEAMS_LAUNCH_LOG = _tpl.TEAMS_LAUNCH_LOG
    if spawn_join_all is None:
        import time as _time_mod

        def spawn_join_all(rows, stagger_seconds: float = 1.2, target_day: str = "", target_shift: str = "الكل") -> int:
            launched = 0
            seen: set[str] = set()
            for row in rows:
                academic_id = str(row.get("الرقم الجامعي", "") or "").strip()
                page_url = str(row.get("رابط صفحة اللقاء", "") or "").strip()
                join_php = str(row.get("رابط join.php", "") or "").strip()
                status = str(row.get("حالة اللقاء", "") or "").strip()
                day = str(row.get("اليوم", "") or target_day or "").strip()
                shift = str(row.get("الدوام", "") or target_shift or "الكل").strip()
                if not academic_id or academic_id in seen or status == "قادمة":
                    continue
                seen.add(academic_id)
                spawn_join_process(
                    academic_id=academic_id,
                    view_url=page_url,
                    join_php_url=join_php,
                    target_day=day,
                    target_shift=shift,
                )
                launched += 1
                _time_mod.sleep(max(0.4, stagger_seconds))
            return launched
except Exception as _tpl_exc:  # noqa: BLE001
    try:
        from teams_profile_launcher import (
            spawn_join_process,
            spawn_join_all,
            run_magic_join_sequential,
            start_magic_join_job,
            _to_web_teams_url,
            TEAMS_LAUNCH_LOG,
        )
    except ImportError as exc:
        raise ImportError(f"تعذر تحميل teams_profile_launcher: {_tpl_exc}") from exc
try:
    import fast_teams_attendance as _fta
    _fta = importlib.reload(_fta)
    start_teams_attendance_job = getattr(_fta, "start_teams_attendance_job", None)
    check_and_attend_single_student = getattr(_fta, "check_and_attend_single_student", None)
except Exception:
    try:
        from fast_teams_attendance import start_teams_attendance_job, check_and_attend_single_student
    except Exception:
        start_teams_attendance_job = None
        check_and_attend_single_student = None

from html import escape as html_escape
from jazan_bot import (
    BASE_DIR,
    STANDARD_DAYS,
    clean_scalar,
    export_to_weekly_template_excel,
    merge_and_prepare_dataset,
    style_worksheet,
    pick_sample_representatives,
    scrape_all_representative_schedules,
)

LOGO_PATH = BASE_DIR / "الجامعه.svg"
STUDENTS_FILE = BASE_DIR / "ابوبكر.xlsx"
SCHEDULE_CACHE = BASE_DIR / "schedules_cache.pkl"
LOG_FILE = BASE_DIR / "jazan_automation.log"
ASSIGNMENT_DOWNLOAD_ROOT = BASE_DIR / "الواجبات_المحمّلة"

PAGES = [
    "الرئيسية",
    "التشيك الشامل لكل المواد",
    "الطلاب",
    "الجداول والتوزيع",
    "التحضير الأسبوعي",
    "فحص الواجبات",
    "فحص الاختبارات",
    "محاضرات التيمز",
    "سجل التشغيل",
]

PAGE_COPY = {
    "الرئيسية": (
        "لوحة تشغيل جامعة جازان",
        "نظام واحد يقرأ ملف ابوبكر، يسحب جداول الشعب من المنصة، يوزّع الطلاب على وقت الدوام، ويجهّز التحضير وفحص الواجبات.",
    ),
    "التشيك الشامل لكل المواد": (
        "التشيك الشامل في كل المواد (الواجبات والاختبارات)",
        "فحص فائق السرعة لكافة المقررات الدراسية لرصد الواجبات المسلّمة والمعلقة والاختبارات المنجزة والمتاحة في دقائق معدودة.",
    ),
    "الطلاب": (
        "قاعدة الطلاب",
        "عرض ملف ابوبكر والتصفية حسب التخصص والشعبة والفترة قبل أي عملية سحب أو فحص.",
    ),
    "الجداول والتوزيع": (
        "الجداول وأوقات الدوام",
        "الدخول بحساب ممثل واحد لكل شعبة، ثم توزيع طلاب الشعبة على اليوم ودوام الرابعة أو السابعة مساءً.",
    ),
    "التحضير الأسبوعي": (
        "تجهيز شيت التحضير",
        "تنزيل طلاب اليوم والدوام المحددين، أو ملف الأسبوع كاملاً بنفس أعمدة ملف ابوبكر.",
    ),
    "فحص الواجبات": (
        "فحص واجبات الطلاب",
        "فحص ممثل واحد أو جميع الطلاب أو الأول والأخير لكل شعبة، مع عرض حالة كل حساب مفحوص.",
    ),
    "فحص الاختبارات": (
        "فحص اختبارات الطلاب",
        "قراءة الاختبارات الظاهرة في مقررات الحسابات المختارة دون بدء محاولة أو إرسال إجابة.",
    ),
    "محاضرات التيمز": (
        "مساعد محاضرات التيمز",
        "يعرض حالة اللقاء ويفتح بروفايل الطالب ثم يكتب الاسم وينضم تلقائياً ليستمع للمحاضرة.",
    ),
    "سجل التشغيل": (
        "سجل العمليات",
        "ما تم داخل هذه الجلسة، وآخر أسطر سجل الأتمتة على الجهاز.",
    ),
}

REQUIRED_COLUMNS = [
    "اسم الطالب",
    "رقم الهوية",
    "البريد الإلكتروني",
    "كلمة المرور",
    "التخصص",
    "الشعبة",
]

ABUBAKR_EXPORT_COLUMNS = [
    "اسم الطالب",
    "رقم الجوال",
    "رقم الهوية",
    "البريد الإلكتروني",
    "كلمة المرور",
    "التخصص",
    "الشعبة",
    "المدة",
    "الرقم الجامعي",
    "الفترة",
    "المحضر",
]


st.set_page_config(
    page_title="لوحة تشغيل جامعة جازان",
    page_icon=":material/school:",
    layout="wide",
    initial_sidebar_state="expanded",
)


def asset_data_uri(path: Path) -> str:
    if not path.exists():
        return ""
    mime = "image/svg+xml" if path.suffix.lower() == ".svg" else "image/png"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


LOGO_DATA_URI = asset_data_uri(LOGO_PATH)

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Tajawal:wght@400;500;700;800&display=swap');
    @import url('https://fonts.googleapis.com/css2?family=Material+Symbols+Rounded:opsz,wght,FILL,GRAD@20..48,100..700,0..1,-50..200&display=swap');

    :root {
        --bg: #f5f7f5;
        --panel: #ffffff;
        --panel-soft: #f8faf8;
        --ink: #16231f;
        --muted: #66736d;
        --line: #dfe7e2;
        --green-900: #073f35;
        --green-800: #0b4f43;
        --green-700: #0b6b55;
        --green-100: #e8f4ef;
        --gold: #b78a2c;
        --red: #c33d32;
        --shadow: 0 18px 45px rgba(20, 35, 31, 0.08);
        --radius: 8px;
    }

    html, body, .stApp {
        font-family: 'Tajawal', sans-serif;
    }

    html, body,
    [data-testid="stApp"],
    [data-testid="stAppViewContainer"],
    [data-testid="stMain"],
    [data-testid="stHeader"],
    [data-testid="stSidebar"],
    [data-testid="stSidebarContent"],
    [data-testid="stBottom"],
    .block-container,
    [data-testid="stMarkdownContainer"],
    [data-testid="stWidgetLabel"],
    [data-testid="stCaptionContainer"],
    [data-testid="stAlert"],
    [data-testid="stCheckbox"],
    [data-testid="stRadio"],
    [data-testid="stSelectbox"],
    [data-testid="stNumberInput"],
    [data-testid="stFileUploader"],
    [data-testid="stTextInput"],
    [data-testid="stToggle"],
    [data-testid="stHorizontalBlock"],
    [data-testid="stVerticalBlock"],
    [data-testid="stCode"],
    .stAlert,
    .stTabs,
    .stButton,
    .stDownloadButton,
    .stCodeBlock {
        font-family: 'Tajawal', sans-serif !important;
        direction: rtl !important;
        text-align: right !important;
    }

    [data-testid="stSidebarCollapsedControl"],
    [data-testid="collapsedControl"] {
        left: auto !important;
        right: 0.5rem !important;
    }

    [data-testid="stHeader"] {
        justify-content: flex-start;
    }

    [data-testid="stCheckbox"] label,
    [data-testid="stToggle"] label {
        direction: rtl !important;
        width: 100%;
        justify-content: flex-start;
        gap: 8px;
    }

    [data-testid="stRadio"] label {
        direction: rtl !important;
        width: auto !important;
        justify-content: flex-start;
        gap: 8px;
    }

    div[data-testid="stDataFrame"], .stDataFrame {
        direction: rtl !important;
        text-align: right !important;
    }

    [data-baseweb="select"] *,
    [data-baseweb="popover"],
    [data-baseweb="menu"],
    [role="listbox"] {
        direction: rtl !important;
        text-align: right !important;
    }

    input, textarea {
        direction: rtl !important;
        text-align: right !important;
    }

    [data-testid="stProgress"] > div {
        transform: scaleX(-1);
    }

    .material-symbols-rounded,
    .material-symbols-outlined,
    .material-symbols-sharp,
    .material-icons,
    .material-icons-round,
    span[data-testid="stIconMaterial"],
    button[kind="header"] span,
    [data-testid="collapsedControl"] span,
    [data-testid="stSidebarCollapseButton"] span {
        font-family: 'Material Symbols Rounded', 'Material Symbols Outlined', 'Material Icons' !important;
        font-weight: normal !important;
        font-style: normal !important;
        font-size: 1.25rem;
        line-height: 1;
        letter-spacing: normal;
        text-transform: none;
        display: inline-block;
        white-space: nowrap;
        word-wrap: normal;
        direction: ltr !important;
        text-align: center !important;
        font-feature-settings: 'liga';
        -webkit-font-feature-settings: 'liga';
    }

    /* ===== أيقونات Material Symbols المخصصة ===== */
    .mat-icon {
        font-family: 'Material Symbols Rounded' !important;
        font-weight: normal;
        font-style: normal;
        font-size: 1.1rem;
        line-height: 1;
        letter-spacing: normal;
        text-transform: none;
        display: inline-block;
        white-space: nowrap;
        word-wrap: normal;
        direction: ltr !important;
        font-feature-settings: 'liga';
        -webkit-font-feature-settings: 'liga';
        vertical-align: middle;
        margin-left: 4px;
        color: inherit;
    }

    .mat-icon-sm {
        font-family: 'Material Symbols Rounded' !important;
        font-weight: normal;
        font-style: normal;
        font-size: 0.95rem;
        line-height: 1;
        letter-spacing: normal;
        text-transform: none;
        display: inline-block;
        white-space: nowrap;
        word-wrap: normal;
        direction: ltr !important;
        font-feature-settings: 'liga';
        -webkit-font-feature-settings: 'liga';
        vertical-align: middle;
        margin-left: 3px;
        color: inherit;
    }

    .lsh-icon.mat-icon {
        font-size: 1.4rem;
        display: inline-flex;
        align-items: center;
        justify-content: center;
    }

    body, .stApp {
        background:
            linear-gradient(180deg, rgba(232, 244, 239, 0.72) 0, rgba(245, 247, 245, 0.96) 240px),
            var(--bg);
        color: var(--ink);
    }

    .block-container {
        max-width: 1180px;
        padding: 2.2rem 2.8rem 3rem;
    }

    header[data-testid="stHeader"] {
        background: transparent;
        height: 2.8rem;
    }

    [data-testid="stSidebar"] {
        background: #eef3f0;
        border-left: 1px solid var(--line);
        border-right: none;
    }

    [data-testid="stSidebar"] > div {
        padding: 1.35rem 1.15rem;
    }

    [data-testid="stSidebar"] h1,
    [data-testid="stSidebar"] h2,
    [data-testid="stSidebar"] h3 {
        color: var(--green-900);
        font-weight: 800;
        letter-spacing: 0;
    }

    [data-testid="stSidebar"] label,
    [data-testid="stSidebar"] p {
        color: #384641;
        font-size: 0.92rem;
    }

    [data-testid="stSidebar"] [role="radiogroup"] label {
        background: #fff;
        border: 1px solid var(--line);
        border-radius: 8px;
        padding: 8px 12px;
        margin-bottom: 6px;
        font-weight: 700;
        width: 100%;
        direction: rtl !important;
    }

    .rtl-table-wrap {
        overflow: auto;
        direction: rtl;
        border: 1px solid var(--line);
        border-radius: var(--radius);
        background: #fff;
        margin-top: 8px;
    }

    .rtl-table {
        width: 100%;
        border-collapse: collapse;
        direction: rtl;
        font-size: 0.92rem;
    }

    .rtl-table th,
    .rtl-table td {
        text-align: right;
        direction: rtl;
        unicode-bidi: plaintext;
        padding: 10px 12px;
        border-bottom: 1px solid #e7efeb;
        white-space: nowrap;
    }

    .rtl-table th {
        position: sticky;
        top: 0;
        background: #f3f8f5;
        color: var(--green-900);
        font-weight: 800;
        z-index: 1;
    }

    .rtl-table tr:nth-child(even) td {
        background: #fbfcfb;
    }

    .rtl-table-empty {
        padding: 18px;
        color: var(--muted);
        text-align: right;
    }

    div[data-testid="stMetricValue"] {
        direction: rtl;
    }

    .hero {
        display: grid;
        grid-template-columns: minmax(0, 1fr) auto;
        gap: 28px;
        align-items: center;
        background:
            linear-gradient(135deg, rgba(7, 63, 53, 0.97), rgba(11, 107, 85, 0.94)),
            #073f35;
        border: 1px solid rgba(255, 255, 255, 0.16);
        box-shadow: var(--shadow);
        border-radius: var(--radius);
        padding: 28px 30px;
        margin-bottom: 22px;
        color: #fff;
        min-height: 154px;
        position: relative;
        overflow: hidden;
    }

    .hero::after {
        content: "";
        position: absolute;
        inset: auto -70px -90px auto;
        width: 290px;
        height: 180px;
        border: 1px solid rgba(183, 138, 44, 0.38);
        transform: rotate(-10deg);
        border-radius: 8px;
    }

    .hero h1 {
        margin: 0 0 10px;
        font-size: clamp(1.8rem, 3.4vw, 2.7rem);
        line-height: 1.15;
        font-weight: 800;
        letter-spacing: 0;
    }

    .hero p {
        margin: 0;
        color: rgba(255, 255, 255, 0.78);
        font-size: 1.02rem;
        max-width: 780px;
        line-height: 1.85;
    }

    .hero-badge {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 7px 11px;
        background: rgba(255, 255, 255, 0.1);
        color: #f5dfaa;
        border: 1px solid rgba(245, 223, 170, 0.35);
        border-radius: 999px;
        font-weight: 700;
        font-size: 0.86rem;
        margin-bottom: 13px;
    }

    .hero-logo {
        width: 104px;
        height: 104px;
        border-radius: var(--radius);
        background: rgba(255, 255, 255, 0.96);
        display: grid;
        place-items: center;
        padding: 14px;
        box-shadow: 0 18px 30px rgba(0, 0, 0, 0.16);
        position: relative;
        z-index: 1;
    }

    .hero-logo img {
        max-width: 100%;
        max-height: 100%;
        display: block;
    }

    .section-title {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 18px;
        margin: 26px 0 14px;
    }

    .section-title h2 {
        margin: 0;
        color: var(--ink);
        font-size: 1.45rem;
        font-weight: 800;
        letter-spacing: 0;
    }

    .section-title p {
        margin: 0;
        color: var(--muted);
        font-size: 0.95rem;
    }

    .kpi-card {
        background: var(--panel);
        border: 1px solid var(--line);
        border-radius: var(--radius);
        padding: 18px 18px 16px;
        min-height: 124px;
        box-shadow: 0 10px 24px rgba(20, 35, 31, 0.045);
        position: relative;
        overflow: hidden;
    }

    .kpi-card::before {
        content: "";
        position: absolute;
        top: 0;
        right: 0;
        width: 5px;
        height: 100%;
        background: var(--green-700);
    }

    .kpi-card.gold::before { background: var(--gold); }
    .kpi-card.red::before { background: var(--red); }

    .kpi-label {
        color: var(--muted);
        font-size: 0.9rem;
        font-weight: 600;
        margin-bottom: 12px;
    }

    .kpi-value {
        color: var(--ink);
        font-size: 2.2rem;
        font-weight: 800;
        line-height: 1;
        direction: rtl;
    }

    .kpi-note {
        color: #7b8882;
        font-size: 0.84rem;
        margin-top: 10px;
        min-height: 20px;
    }

    .callout {
        background: var(--green-100);
        border: 1px solid #cfe5da;
        color: var(--green-900);
        border-radius: var(--radius);
        padding: 14px 16px;
        font-weight: 600;
        line-height: 1.8;
    }

    .magic-shell {
        border: 1px solid #cfe0d8;
        border-radius: 18px;
        background:
            radial-gradient(1200px 240px at 100% 0%, rgba(15,92,76,0.10), transparent 60%),
            linear-gradient(180deg, #f4faf7 0%, #ffffff 48%, #fbfcfb 100%);
        padding: 18px 18px 16px;
        margin: 8px 0 16px;
        box-shadow: 0 14px 34px rgba(20, 35, 31, 0.06);
    }
    .magic-shell h4 {
        margin: 0 0 4px;
        color: #0f5c4c;
        font-size: 1.18rem;
        font-weight: 800;
    }
    .magic-sub {
        color: #5b6b66;
        margin-bottom: 14px;
        line-height: 1.7;
        font-size: 0.92rem;
    }
    .magic-meter {
        height: 10px;
        background: #e6eee9;
        border-radius: 999px;
        overflow: hidden;
        margin: 8px 0 12px;
    }
    .magic-meter > span {
        display: block;
        height: 100%;
        background: linear-gradient(90deg, #0f5c4c, #2f8f74);
        border-radius: 999px;
        transition: width 0.25s ease;
    }
    .magic-stats {
        display: grid;
        grid-template-columns: repeat(3, minmax(0, 1fr));
        gap: 10px;
        margin-bottom: 12px;
    }
    .magic-stat {
        background: rgba(255,255,255,0.9);
        border: 1px solid #d7e5de;
        border-radius: 12px;
        padding: 10px 12px;
    }
    .magic-stat b {
        display: block;
        font-size: 1.25rem;
        color: #14332c;
        margin-top: 2px;
    }
    .magic-stat span {
        color: #6a7872;
        font-size: 0.8rem;
    }
    .magic-now {
        background: #12352d;
        color: #f3faf7;
        border-radius: 12px;
        padding: 12px 14px;
        margin-bottom: 12px;
        line-height: 1.7;
    }
    .magic-now strong { color: #9fe3c8; }
    .magic-lists {
        display: grid;
        grid-template-columns: 1.2fr 1fr;
        gap: 10px;
    }
    .magic-list {
        background: #fff;
        border: 1px solid #d9e6df;
        border-radius: 12px;
        padding: 12px;
        min-height: 110px;
    }
    .magic-list h5 {
        margin: 0 0 8px;
        color: #0f5c4c;
        font-size: 0.95rem;
    }
    .magic-chips {
        display: flex;
        flex-wrap: wrap;
        gap: 6px;
    }
    .magic-chip {
        background: #eaf6f0;
        color: #0f5c4c;
        border: 1px solid #cfe5da;
        border-radius: 999px;
        padding: 4px 10px;
        font-size: 0.82rem;
        font-weight: 700;
    }
    .magic-chip.warn {
        background: #fff4f1;
        color: #9a3b2f;
        border-color: #f0d2cb;
    }
    @media (max-width: 900px) {
        .magic-stats, .magic-lists { grid-template-columns: 1fr; }
    }

    .step-grid {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 12px;
    }

    .step-card {
        background: #fff;
        border: 1px solid var(--line);
        border-radius: var(--radius);
        padding: 16px 16px 14px;
        min-height: 112px;
    }

    .step-card strong {
        display: block;
        color: var(--green-900);
        margin-bottom: 6px;
        font-size: 1.02rem;
    }

    .step-card span {
        color: var(--muted);
        line-height: 1.7;
    }

    .empty-state {
        background: var(--panel);
        border: 1px dashed #cbd8d2;
        border-radius: var(--radius);
        min-height: 220px;
        display: grid;
        place-items: center;
        padding: 28px;
        color: var(--muted);
        text-align: center;
    }

    .empty-state strong {
        display: block;
        color: var(--ink);
        font-size: 1.35rem;
        margin-bottom: 8px;
    }

    .sidebar-brand {
        background: var(--panel);
        border: 1px solid var(--line);
        border-radius: var(--radius);
        padding: 16px;
        margin-bottom: 18px;
        box-shadow: 0 10px 24px rgba(20, 35, 31, 0.04);
    }

    .sidebar-brand-top {
        display: flex;
        align-items: center;
        gap: 12px;
    }

    .sidebar-brand img {
        width: 48px;
        height: 48px;
        object-fit: contain;
    }

    .sidebar-brand strong {
        display: block;
        color: var(--green-900);
        font-size: 1rem;
        font-weight: 800;
    }

    .sidebar-brand span {
        color: var(--muted);
        font-size: 0.82rem;
    }

    .stButton > button,
    .stDownloadButton > button {
        border-radius: var(--radius);
        min-height: 44px;
        font-weight: 800;
        border: 1px solid var(--line);
        box-shadow: none;
    }

    .stButton > button[kind="primary"],
    .stDownloadButton > button[kind="primary"] {
        background: var(--green-700);
        border-color: var(--green-700);
        color: #fff;
    }

    .stButton > button[kind="primary"]:hover,
    .stDownloadButton > button[kind="primary"]:hover {
        background: var(--green-800);
        border-color: var(--green-800);
        color: #fff;
    }

    .stSelectbox [data-baseweb="select"],
    .stNumberInput input,
    .stTextInput input {
        border-radius: var(--radius);
        min-height: 44px;
        background: var(--panel-soft);
    }

    [data-testid="stFileUploader"] section {
        border-radius: var(--radius);
        border-color: #cbd8d2;
        background: var(--panel);
    }

    .stAlert {
        border-radius: var(--radius);
    }

    hr {
        border-color: var(--line);
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def clean_value(value) -> str:
    return clean_scalar(value)


clean_val = clean_value


def push_op(action: str, detail: str) -> None:
    rows = st.session_state.setdefault("ops", [])
    rows.insert(
        0,
        {
            "الوقت": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "العملية": action,
            "التفاصيل": detail,
        },
    )
    del rows[40:]


def build_teams_meeting_options(**kwargs):
    """ابنِ TeamsMeetingOptions بأمان حتى لو بقيت نسخة قديمة في ذاكرة Streamlit."""
    import inspect
    import importlib

    try:
        import teams_meeting_helper as tmh

        tmh = importlib.reload(tmh)
        cls = tmh.TeamsMeetingOptions
    except Exception:
        cls = TeamsMeetingOptions
    allowed = set(inspect.signature(cls).parameters)
    return cls(**{k: v for k, v in kwargs.items() if k in allowed})


def sort_labels(values) -> list[str]:
    cleaned = [clean_value(value) for value in values if clean_value(value)]

    def sort_key(value: str):
        return (0, int(value)) if value.isdigit() else (1, value)

    return sorted(set(cleaned), key=sort_key)


@st.cache_data(show_spinner=False)
def load_students_from_uploaded_bytes(file_name: str, file_bytes: bytes) -> pd.DataFrame:
    suffix = Path(file_name).suffix or ".xlsx"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(file_bytes)
        temp_path = Path(tmp.name)
    try:
        return prepare_students_from_upload(temp_path)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except Exception:
            pass


@st.cache_data(show_spinner=False)
def load_students_from_path(path_str: str, mtime: float) -> pd.DataFrame:
    del mtime
    return prepare_students_from_upload(Path(path_str))


def load_schedule_cache() -> list[dict]:
    if not SCHEDULE_CACHE.exists():
        return []
    try:
        with open(SCHEDULE_CACHE, "rb") as cache_file:
            loaded = pickle.load(cache_file)
    except Exception:
        return []
    return loaded if isinstance(loaded, list) else []


def classify_shift(time_text: str) -> str:
    text = clean_value(time_text).upper()
    start = text.split("-")[0]
    match = re.search(r"(\d{1,2})\s*:\s*(\d{2})", start)
    if not match:
        return "بدون وقت" if not text.strip(" -") else "وقت آخر"
    hour = int(match.group(1))
    if "PM" in start and 1 <= hour <= 11:
        hour += 12
    # فترة 4–7 مساءً: بداية من 16 (4م) حتى 18 (6م)
    if 16 <= hour <= 18:
        return "محاضرة 4–7"
    # فترة 7–10 مساءً: بداية من 19 (7م) حتى 21 (9م)
    if 19 <= hour <= 21:
        return "محاضرة 7–10"
    return "وقت آخر"


def lecture_time_label(time_text: str) -> str:
    shift = classify_shift(time_text)
    if shift == "محاضرة 4–7":
        return "4:00 – 7:00 مساءً"
    if shift == "محاضرة 7–10":
        return "7:00 – 10:00 مساءً"
    return clean_value(time_text)


def dataframe_to_excel_bytes(df: pd.DataFrame, sheet_name: str) -> bytes:
    output = io.BytesIO()
    safe_name = (sheet_name or "البيانات")[:31]
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=safe_name)
        style_worksheet(writer.book[safe_name])
        details = getattr(df, "attrs", {}).get("assignment_details")
        if isinstance(details, pd.DataFrame) and not details.empty:
            details.to_excel(writer, index=False, sheet_name="تفاصيل الواجبات")
            style_worksheet(writer.book["تفاصيل الواجبات"])
        meeting_details = getattr(df, "attrs", {}).get("meeting_details")
        if isinstance(meeting_details, pd.DataFrame) and not meeting_details.empty:
            meeting_details.to_excel(writer, index=False, sheet_name="تفاصيل اللقاءات")
            style_worksheet(writer.book["تفاصيل اللقاءات"])
        quiz_details = getattr(df, "attrs", {}).get("quiz_details")
        if isinstance(quiz_details, pd.DataFrame) and not quiz_details.empty:
            quiz_details.to_excel(writer, index=False, sheet_name="تفاصيل الاختبارات")
            style_worksheet(writer.book["تفاصيل الاختبارات"])
        student_coverage = getattr(df, "attrs", {}).get("student_coverage")
        if isinstance(student_coverage, pd.DataFrame) and not student_coverage.empty:
            student_coverage.to_excel(writer, index=False, sheet_name="حالة فحص الطلاب")
            style_worksheet(writer.book["حالة فحص الطلاب"])
    return output.getvalue()


def weekly_workbook_bytes(merged_df: pd.DataFrame) -> bytes:
    with tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx") as tmp:
        path = Path(tmp.name)
    try:
        export_to_weekly_template_excel(merged_df, path)
        return path.read_bytes()
    finally:
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass


def abubakr_export_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Build an export frame matching ابوبكر.xlsx column order."""
    if df is None or df.empty:
        return pd.DataFrame(columns=ABUBAKR_EXPORT_COLUMNS)
    export = pd.DataFrame(index=df.index)
    for column in ABUBAKR_EXPORT_COLUMNS:
        export[column] = df[column] if column in df.columns else ""
    return export.reset_index(drop=True)


def weekly_abubakr_workbook_bytes(
    students_df: pd.DataFrame,
    merged_df: pd.DataFrame,
    major: str,
    section: str | set[str] | None,
    period: str,
    query: str = "",
) -> bytes:
    """Export one Abubakr-format sheet per study day for students with lectures."""
    scoped_students = apply_student_scope(students_df, major, section, period, query)
    scoped_merged = apply_merged_scope(merged_df, major, section, period, query)

    days = list(STANDARD_DAYS)
    for day in scoped_merged.get("اليوم", pd.Series(dtype=str)).dropna().unique():
        day_text = clean_value(day)
        if day_text and day_text not in days:
            days.append(day_text)

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        scheduled_ids: set[str] = set()
        wrote_any = False
        for day in days:
            roster = students_studying_on(scoped_students, scoped_merged, day, "الكل")
            export_df = abubakr_export_frame(roster)
            if "رقم الهوية" in roster.columns:
                scheduled_ids.update(roster["رقم الهوية"].map(clean_value))
            elif "الرقم الجامعي" in roster.columns:
                scheduled_ids.update(roster["الرقم الجامعي"].map(clean_value))
            sheet_name = (day or "اليوم")[:31]
            export_df.to_excel(writer, sheet_name=sheet_name, index=False)
            style_worksheet(writer.book[sheet_name])
            wrote_any = True

        unscheduled = scoped_students.copy()
        if scheduled_ids and "رقم الهوية" in unscheduled.columns:
            unscheduled = unscheduled[~unscheduled["رقم الهوية"].map(clean_value).isin(scheduled_ids - {""})]
        elif scheduled_ids and "الرقم الجامعي" in unscheduled.columns:
            unscheduled = unscheduled[~unscheduled["الرقم الجامعي"].map(clean_value).isin(scheduled_ids - {""})]
        if not unscheduled.empty:
            export_unscheduled = abubakr_export_frame(unscheduled)
            export_unscheduled.to_excel(writer, sheet_name="بدون_جدول", index=False)
            style_worksheet(writer.book["بدون_جدول"])
            wrote_any = True

        if not wrote_any:
            empty = abubakr_export_frame(scoped_students.iloc[0:0])
            empty.to_excel(writer, sheet_name="التحضير", index=False)
            style_worksheet(writer.book["التحضير"])

    return output.getvalue()


def validate_columns(df: pd.DataFrame) -> list[str]:
    return [col for col in REQUIRED_COLUMNS if col not in df.columns]


def render_live_join_roster(
    details_df: pd.DataFrame,
    *,
    target_day: str = "",
    target_shift: str = "الكل",
    key_prefix: str = "live_join",
) -> None:
    """عرض نتيجة الجمع مع زر «الانضمام إلى اللقاء» بدل شارة يوجد محاضرة."""
    if details_df is None or details_df.empty:
        st.caption("بانتظار أول طالب...")
        return

    st.markdown("**نتيجة اللقاءات أثناء الجمع**")
    day_default = clean_value(target_day) or clean_value(st.session_state.get("teams_day", ""))
    shift_default = (
        clean_value(target_shift)
        or clean_value(st.session_state.get("teams_shift", "الكل"))
        or "الكل"
    )

    # حدّ أعلى معقول أثناء الجمع الحي حتى لا يتجمّد الواجهة
    shown = details_df.copy()
    if len(shown) > 80:
        shown = shown.head(80)
        st.caption(f"عرض أول 80 من {len(details_df)} — باقي الأزرار في قسم النتيجة بالأسفل.")

    for idx, row in shown.iterrows():
        name = clean_value(row.get("اسم الطالب", ""))
        academic_id = clean_value(row.get("الرقم الجامعي", ""))
        course = clean_value(row.get("اسم المادة", "")) or "—"
        status = clean_value(row.get("حالة اللقاء", "")) or clean_value(row.get("حالة الفحص", ""))
        day_lbl = clean_value(row.get("اليوم", "")) or day_default
        shift_lbl = clean_value(row.get("الدوام", "")) or shift_default
        page_url = clean_value(row.get("رابط صفحة اللقاء", ""))
        join_php = clean_value(row.get("رابط join.php", ""))
        has_lecture = clean_value(row.get("يوجد محاضرة بالجدول", "")) == "نعم" or status in {
            "يوجد محاضرة بلا رابط",
            "جارية",
            "قادمة",
            "منتهية",
            "غير متاح",
        }
        schedule_bits = " · ".join(x for x in (day_lbl, shift_lbl) if x)
        sub = f"{course}" + (f" · {schedule_bits}" if schedule_bits else "")
        if status:
            sub = f"{sub} · {status}"

        left, right = st.columns([3.2, 1.15], gap="small")
        with left:
            st.markdown(f"**{name or academic_id or '—'}**")
            st.caption(sub)
        with right:
            hadir_st = clean_value(row.get("حالة الحضور", ""))
            hadir_tm = clean_value(row.get("وقت تسجيل الحضور", ""))
            if hadir_st == "حاضر":
                st.markdown(
                    f'<div style="background: rgba(16, 185, 129, 0.12); border: 1.5px solid #10b981; border-radius: 8px; padding: 4px 8px; margin-bottom: 5px; text-align: center; direction: rtl;">'
                    f'<span style="color: #065f46; font-weight: 900; font-size: 12.5px;">حاضر ✅</span>'
                    f'{f"<div style='font-size: 10px; color: #047857; margin-top: 1px;'>{hadir_tm}</div>" if hadir_tm else ""}'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            elif hadir_st == "لم يتم تسجيل الحضور":
                st.markdown(
                    '<div style="background: rgba(239, 68, 68, 0.08); border: 1px solid rgba(239, 68, 68, 0.3); border-radius: 8px; padding: 4px 8px; margin-bottom: 5px; text-align: center; direction: rtl;">'
                    '<span style="color: #991b1b; font-weight: 800; font-size: 11px;">لم يتم تسجيل الحضور</span>'
                    '</div>',
                    unsafe_allow_html=True,
                )
            if status == "قادمة":
                st.button(
                    "المحاضرة قادمة",
                    disabled=True,
                    key=f"{key_prefix}_up_{idx}_{academic_id}",
                )
            elif has_lecture and academic_id:
                if st.button(
                    "الانضمام إلى اللقاء",
                    type="primary",
                    key=f"{key_prefix}_go_{idx}_{academic_id}",
                ):
                    try:
                        process_id = spawn_join_process(
                            academic_id=academic_id,
                            view_url=page_url,
                            join_php_url=join_php,
                            target_day=day_lbl or day_default,
                            target_shift=shift_lbl or shift_default,
                        )
                        st.success(
                            f"بدأ تشغيل متصفح {name} (العملية {process_id}). "
                            "ستظهر تفاصيل الفشل إن حدث في سجل التشغيل."
                        )
                        st.caption(str(TEAMS_LAUNCH_LOG))
                        push_op("انضمام تيمز", f"{name} · {shift_lbl or shift_default}")
                    except Exception as exc:
                        st.error(f"تعذر فتح الانضمام: {exc}")
            else:
                st.button(
                    "لا توجد محاضرة",
                    disabled=True,
                    key=f"{key_prefix}_no_{idx}_{academic_id}",
                )


def live_join_roster_html(details_df: pd.DataFrame) -> str:
    """توافق خلفي — يُفضَّل render_live_join_roster مع أزرار حقيقية."""
    if details_df is None or details_df.empty:
        return '<div class="rtl-table-empty">بانتظار أول طالب...</div>'
    return (
        '<div class="callout">'
        "استخدم أزرار الانضمام إلى اللقاء الظاهرة أعلى هذه المنطقة."
        "</div>"
    )


def table_html(df: pd.DataFrame, height: int = 420) -> str:
    if df is None or df.empty:
        return '<div class="rtl-table-empty">لا توجد بيانات للعرض.</div>'
    safe = df.copy()
    safe.columns = [str(column) for column in safe.columns]
    html_table = safe.to_html(index=False, border=0, classes="rtl-table", escape=True)
    return f'<div class="rtl-table-wrap" style="max-height:{height}px">{html_table}</div>'


def show_table(df: pd.DataFrame, height: int = 420) -> None:
    st.markdown(table_html(df, height), unsafe_allow_html=True)


def assignment_attachment_items(value: object) -> list[tuple[str, str]]:
    items = []
    for item in clean_value(value).splitlines():
        item = clean_value(item)
        if not item:
            continue
        label, separator, url = item.partition("|")
        if not separator:
            url = item
            label = Path(urlparse(url).path).name or "مرفق"
        else:
            label = clean_value(label) or "مرفق"
            url = clean_value(url)
        if url:
            items.append((label, url))
    return items


def mask_sensitive_columns(df: pd.DataFrame) -> pd.DataFrame:
    visible = df.copy()
    if "كلمة المرور" in visible.columns:
        visible["كلمة المرور"] = visible["كلمة المرور"].apply(
            lambda value: "موجودة" if clean_value(value) else "غير موجودة"
        )
    return visible


def login_ready(df: pd.DataFrame) -> pd.DataFrame:
    email = df["البريد الإلكتروني"] if "البريد الإلكتروني" in df.columns else ""
    national_id = df["رقم الهوية"] if "رقم الهوية" in df.columns else ""
    password = df["كلمة المرور"] if "كلمة المرور" in df.columns else ""
    return df[(password != "") & ((email != "") | (national_id != ""))].reset_index(drop=True)


def render_hero(page: str) -> None:
    title, body = PAGE_COPY[page]
    logo_html = f'<img src="{LOGO_DATA_URI}" alt="Jazan University">' if LOGO_DATA_URI else ""
    st.markdown(
        f"""
        <div class="hero">
            <div>
                <div class="hero-badge">جامعة جازان · لوحة التحكم</div>
                <h1>{title}</h1>
                <p>{body}</p>
            </div>
            <div class="hero-logo">{logo_html}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_section(title: str, subtitle: str = "") -> None:
    st.markdown(
        f"""
        <div class="section-title">
            <h2>{title}</h2>
            <p>{subtitle}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_kpi(label: str, value: int | str, note: str = "", variant: str = "") -> None:
    css_variant = f" {variant}" if variant else ""
    st.markdown(
        f"""
        <div class="kpi-card{css_variant}">
            <div class="kpi-label">{label}</div>
            <div class="kpi-value">{value}</div>
            <div class="kpi-note">{note}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_empty_state(title: str, body: str) -> None:
    st.markdown(
        f"""
        <div class="empty-state">
            <div>
                <strong>{title}</strong>
                <span>{body}</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def ensure_session() -> None:
    if "ops" not in st.session_state:
        st.session_state.ops = []
    if "schedules" not in st.session_state:
        st.session_state.schedules = load_schedule_cache()
        st.session_state.schedules_version = 1
    st.session_state.setdefault("schedules_version", 1)
    st.session_state.setdefault("assignment_details", None)
    st.session_state.setdefault("teams_meeting_report", None)
    st.session_state.setdefault("teams_meeting_details", None)
    st.session_state.setdefault("assignment_report_at", None)
    st.session_state.setdefault("quiz_report_at", None)
    st.session_state.setdefault("teams_report_at", None)
    st.session_state.setdefault("assignment_download_failures", {})


def _report_is_stale(timestamp: object, max_age_hours: int = 24) -> bool:
    if not timestamp:
        return True
    try:
        checked_at = datetime.fromisoformat(str(timestamp))
    except (TypeError, ValueError):
        return True
    return (datetime.now() - checked_at).total_seconds() > max_age_hours * 3600


def _format_report_age(timestamp: object) -> str:
    if not timestamp:
        return "لم يُجرَ فحص بعد"
    try:
        checked_at = datetime.fromisoformat(str(timestamp))
    except (TypeError, ValueError):
        return "وقت الفحص غير معروف"
    age_minutes = max(0, int((datetime.now() - checked_at).total_seconds() // 60))
    if age_minutes < 60:
        return f"قبل {age_minutes} دقيقة"
    return f"{age_minutes // 60} ساعة و{age_minutes % 60} دقيقة مضت"


def load_active_students(uploaded_file):
    if uploaded_file is not None:
        frame = load_students_from_uploaded_bytes(uploaded_file.name, uploaded_file.getvalue())
        return frame, uploaded_file.name
    if STUDENTS_FILE.exists():
        frame = load_students_from_path(str(STUDENTS_FILE), STUDENTS_FILE.stat().st_mtime)
        return frame, STUDENTS_FILE.name
    return None, ""


def render_scope_filters(
    students_df: pd.DataFrame,
) -> tuple[str, set[str] | None, str, str]:
    major_values = sort_labels(students_df["التخصص"].unique())
    majors = ["الكل"] + major_values

    period_values: list[str] = []
    if "الفترة" in students_df.columns:
        period_values = sort_labels(students_df["الفترة"].unique())
    periods = ["الكل"] + period_values

    # الافتراضي من ملف ابوبكر: التخصص الموجود في الملف، والفترة مسائي إن وُجدت
    if major_values:
        if len(major_values) == 1:
            default_major = major_values[0]
        else:
            try:
                default_major = (
                    students_df["التخصص"]
                    .map(clean_value)
                    .value_counts()
                    .index[0]
                )
            except Exception:
                default_major = major_values[0]
    else:
        default_major = "الكل"

    if "مسائي" in period_values:
        default_period = "مسائي"
    elif len(period_values) == 1:
        default_period = period_values[0]
    else:
        default_period = "الكل"

    # طبّق الافتراضيات مرة عند أول تحميل أو عند ترقية الإعدادات
    if st.session_state.get("scope_defaults_version") != "excel-major-evening-v1":
        st.session_state.filter_major = default_major
        st.session_state.filter_period = default_period
        st.session_state.scope_defaults_version = "excel-major-evening-v1"

    if st.session_state.get("filter_major") not in majors:
        st.session_state.filter_major = default_major

    major_df = filter_students(students_df, st.session_state.filter_major, "الكل")
    sections = sort_labels(major_df["الشعبة"].unique())

    if st.session_state.get("filter_period") not in periods:
        st.session_state.filter_period = default_period

    if "filter_section_mode" not in st.session_state:
        previous_section = st.session_state.get("filter_section", "الكل")
        if previous_section in sections:
            st.session_state.filter_section_mode = "اختيار شعب"
            st.session_state.filter_sections = [previous_section]
        else:
            st.session_state.filter_section_mode = "كل الشعب"
            st.session_state.filter_sections = []
    st.session_state.filter_sections = [
        value for value in st.session_state.get("filter_sections", []) if value in sections
    ]

    col_major, col_period = st.columns(2, gap="medium")
    with col_major:
        st.selectbox("التخصص", majors, key="filter_major")
    with col_period:
        st.selectbox("الفترة", periods, key="filter_period")
    section_mode = st.segmented_control(
        "نطاق الشعب",
        ["كل الشعب", "اختيار شعب"],
        key="filter_section_mode",
        width="stretch",
    )
    selected_sections: set[str] | None = None
    if section_mode == "اختيار شعب":
        selected_sections = set(
            st.multiselect(
                "حدد شعبة واحدة أو أكثر",
                sections,
                key="filter_sections",
                placeholder="ابحث واختر الشعب",
            )
        )
        if not selected_sections:
            st.info("اختر شعبة واحدة على الأقل، أو غيّر النطاق إلى «كل الشعب».")
    query = st.text_input(
        "بحث سريع",
        key="student_query",
        placeholder="اسم الطالب أو الرقم الأكاديمي أو رقم الهوية",
    )
    return (
        st.session_state.filter_major,
        selected_sections,
        st.session_state.filter_period,
        clean_value(query),
    )


def apply_text_query(df: pd.DataFrame, query: str, columns: list[str]) -> pd.DataFrame:
    text = clean_value(query)
    if not text or df.empty:
        return df
    mask = pd.Series(False, index=df.index)
    for column in columns:
        if column in df.columns:
            mask = mask | df[column].map(clean_value).str.contains(text, case=False, regex=False)
    return df[mask]


def roster_frame(df: pd.DataFrame) -> pd.DataFrame:
    name_column = "اسم الطالب" if "اسم الطالب" in df.columns else "الاسم"
    academic_column = "الرقم الجامعي" if "الرقم الجامعي" in df.columns else "الرقم الاكاديمي"
    data = {
        "اسم الطالب": df[name_column] if name_column in df.columns else "",
        "الرقم الأكاديمي": df[academic_column] if academic_column in df.columns else "",
    }
    if "الشعبة" in df.columns:
        data["الشعبة"] = df["الشعبة"]
    return pd.DataFrame(data).reset_index(drop=True)


def apply_student_scope(
    students_df: pd.DataFrame,
    major: str,
    section: str | set[str] | None,
    period: str,
    query: str = "",
) -> pd.DataFrame:
    selected_sections = _normalize_section_selection(section)
    scoped = filter_students(students_df, major, "الكل")
    if selected_sections is not None:
        if "الشعبة" not in scoped.columns:
            return scoped.iloc[0:0].reset_index(drop=True)
        scoped = scoped[scoped["الشعبة"].map(clean_value).isin(selected_sections)]
    if period != "الكل" and "الفترة" in scoped.columns:
        scoped = scoped[scoped["الفترة"] == period]
    scoped = apply_text_query(scoped, query, ["اسم الطالب", "الرقم الجامعي", "رقم الهوية"])
    return scoped.reset_index(drop=True)


def apply_student_sections_scope(
    students_df: pd.DataFrame,
    major: str,
    sections: set[str] | None,
    period: str,
    query: str = "",
) -> pd.DataFrame:
    return apply_student_scope(students_df, major, sections, period, query)


def _normalize_section_selection(section: str | set[str] | None) -> set[str] | None:
    if section is None or section == "الكل":
        return None
    if isinstance(section, str):
        return {clean_value(section)}
    return {clean_value(value) for value in section if clean_value(value)}


def section_scope_label(section: str | set[str] | None) -> str:
    sections = _normalize_section_selection(section)
    if sections is None:
        return "كل الشعب"
    return "الشعب " + "، ".join(sort_labels(sections))


def apply_merged_scope(
    merged_df: pd.DataFrame,
    major: str,
    section: str | set[str] | None,
    period: str,
    query: str = "",
) -> pd.DataFrame:
    scoped = merged_df.copy()
    if major != "الكل" and "التخصص" in scoped.columns:
        scoped = scoped[scoped["التخصص"] == major]
    selected_sections = _normalize_section_selection(section)
    if selected_sections is not None:
        if "الشعبة" not in scoped.columns:
            return scoped.iloc[0:0].reset_index(drop=True)
        scoped = scoped[scoped["الشعبة"].map(clean_value).isin(selected_sections)]
    if period != "الكل" and "الفترة" in scoped.columns:
        scoped = scoped[scoped["الفترة"] == period]
    scoped = apply_text_query(scoped, query, ["الاسم", "الرقم الاكاديمي", "رقم الهوية"])
    return scoped.reset_index(drop=True)


def apply_merged_sections_scope(
    merged_df: pd.DataFrame,
    major: str,
    sections: set[str] | None,
    period: str,
    query: str = "",
) -> pd.DataFrame:
    return apply_merged_scope(merged_df, major, sections, period, query)


def ensure_merged(students_df: pd.DataFrame, source_name: str) -> pd.DataFrame | None:
    schedules = st.session_state.get("schedules") or []
    version = st.session_state.get("schedules_version", 0)
    student_fingerprint = hashlib.sha256(
        pd.util.hash_pandas_object(students_df, index=True).values.tobytes()
    ).hexdigest()
    cache_key = (
        source_name,
        student_fingerprint,
        len(schedules),
        version,
        "lectures-4-7-and-7-10",
    )
    if st.session_state.get("merged_key") == cache_key:
        return st.session_state.get("merged")
    if not schedules:
        st.session_state.merged = None
        st.session_state.merged_key = cache_key
        return None
    merged = merge_and_prepare_dataset(students_df, schedules)
    merged["الدوام"] = merged["الوقت"].map(classify_shift)
    merged["وقت المحاضرة"] = merged["الوقت"].map(lecture_time_label)
    st.session_state.merged = merged
    st.session_state.merged_key = cache_key
    return merged


def today_study_day() -> str:
    names = ["الاثنين", "الثلاثاء", "الاربعاء", "الخميس", "الجمعة", "السبت", "الاحد"]
    return names[datetime.now().weekday()]


def first_student_per_section(students_df: pd.DataFrame) -> pd.DataFrame:
    """أول طالب جاهز من كل شعبة، وهو ممثل الشعبة في فحص الواجبات."""
    if students_df.empty or "الشعبة" not in students_df.columns:
        return students_df
    ordered = students_df.copy()
    ordered["_ترتيب_الشعبة"] = ordered["الشعبة"].map(
        lambda value: (0, int(value)) if clean_value(value).isdigit() else (1, clean_value(value))
    )
    ordered = ordered.sort_values("_ترتيب_الشعبة", kind="stable")
    subset_cols = ["الشعبة", "التخصص"] if "التخصص" in ordered.columns else ["الشعبة"]
    representatives = ordered.drop_duplicates(subset=subset_cols, keep="first").drop(columns="_ترتيب_الشعبة")
    return representatives.reset_index(drop=True)


def students_studying_on(students_df: pd.DataFrame, merged_df: pd.DataFrame, day: str, shift: str) -> pd.DataFrame:
    """Keep students who have a lecture on the chosen day and shift."""
    day_rows = merged_df.copy()
    if day != "الكل":
        day_rows = day_rows[day_rows["اليوم"].map(clean_value) == day]
    else:
        day_rows = day_rows[day_rows["اليوم"].map(clean_value) != ""]
    if shift != "الكل" and "الدوام" in day_rows.columns:
        day_rows = day_rows[day_rows["الدوام"] == shift]
    if day_rows.empty:
        return students_df.iloc[0:0].copy()

    academic_ids = set(day_rows.get("الرقم الاكاديمي", pd.Series(dtype=str)).map(clean_value)) - {""}
    national_ids = set(day_rows.get("رقم الهوية", pd.Series(dtype=str)).map(clean_value)) - {""}
    matched = pd.Series(False, index=students_df.index)
    if academic_ids and "الرقم الجامعي" in students_df.columns:
        matched = matched | students_df["الرقم الجامعي"].map(clean_value).isin(academic_ids)
    if national_ids and "رقم الهوية" in students_df.columns:
        matched = matched | students_df["رقم الهوية"].map(clean_value).isin(national_ids)
    scoped = students_df[matched].copy()
    if "رقم الهوية" in scoped.columns:
        scoped = scoped.drop_duplicates(subset=["رقم الهوية"])
    return scoped.reset_index(drop=True)


def sections_available_on(
    merged_df: pd.DataFrame | None,
    students_df: pd.DataFrame,
    day: str,
    shift: str,
) -> list[str]:
    """الشعب التي لديها محاضرة في اليوم/الفترة ضمن طلاب النطاق الحالي."""
    if merged_df is None or merged_df.empty or students_df.empty:
        return []
    studying = students_studying_on(students_df, merged_df, day, shift)
    if studying.empty or "الشعبة" not in studying.columns:
        return []
    return sort_labels(studying["الشعبة"].unique())


def schedule_lookup_by_student(
    merged_df: pd.DataFrame | None,
    day: str,
    shift: str,
) -> dict[str, dict[str, str]]:
    """خريطة الرقم الجامعي → بيانات المحاضرة من الجدول (اليوم/الدوام/المادة)."""
    if merged_df is None or merged_df.empty:
        return {}
    day_rows = merged_df.copy()
    if day != "الكل":
        day_rows = day_rows[day_rows["اليوم"].map(clean_value) == day]
    if shift != "الكل" and "الدوام" in day_rows.columns:
        day_rows = day_rows[day_rows["الدوام"] == shift]
    out: dict[str, dict[str, str]] = {}
    for _, row in day_rows.iterrows():
        aid = clean_value(row.get("الرقم الاكاديمي", ""))
        if not aid or aid in out:
            continue
        course = clean_value(row.get("مادة اليوم", "")) or clean_value(row.get("المادة", ""))
        out[aid] = {
            "اليوم": clean_value(row.get("اليوم", "")) or day,
            "الدوام": clean_value(row.get("الدوام", "")) or shift,
            "اسم المادة": course,
            "وقت المحاضرة": clean_value(row.get("وقت المحاضرة", ""))
            or clean_value(row.get("الوقت", "")),
        }
    return out


def enrich_teams_result_with_schedule(result: dict, schedule_map: dict[str, dict[str, str]]) -> dict:
    """أضف من الجدول: يوجد محاضرة / اليوم / الدوام — حتى لو لم يظهر زر الانضمام."""
    row = dict(result)
    aid = clean_value(row.get("الرقم الجامعي", ""))
    info = schedule_map.get(aid) or {}
    if info:
        row["يوجد محاضرة بالجدول"] = "نعم"
        row["اليوم"] = clean_value(row.get("اليوم", "")) or info.get("اليوم", "")
        row["الدوام"] = clean_value(row.get("الدوام", "")) or info.get("الدوام", "")
        if not clean_value(row.get("اسم المادة", "")):
            row["اسم المادة"] = info.get("اسم المادة", "")
        if not clean_value(row.get("وقت البداية", "")) and info.get("وقت المحاضرة"):
            row["وقت البداية"] = info["وقت المحاضرة"]
        meetings = row.get("_meeting_rows") or []
        has_link = any(
            clean_value(m.get("رابط صفحة اللقاء", ""))
            or clean_value(m.get("رابط join.php", ""))
            or clean_value(m.get("رابط الانضمام", ""))
            for m in meetings
        ) or bool(clean_value(row.get("رابط صفحة اللقاء", "")) or clean_value(row.get("رابط الانضمام", "")))
        status = clean_value(row.get("حالة الفحص", ""))
        if not has_link and status not in {"فشل تسجيل الدخول", "لم يتم الفحص", "تعذر فتح المنصة التعليمية"}:
            if "فشل" not in status and "تعذر" not in status:
                row["حالة الفحص"] = "لا يوجد رابط للقاء"
                row["حالة اللقاء"] = clean_value(row.get("حالة اللقاء", "")) or "يوجد محاضرة بلا رابط"
                note = clean_value(row.get("ملاحظة الحالة", ""))
                if "يوجد محاضرة" not in note:
                    shift_lbl = row.get("الدوام") or info.get("الدوام") or ""
                    day_lbl = row.get("اليوم") or info.get("اليوم") or ""
                    row["ملاحظة الحالة"] = (
                        f"يوجد محاضرة لهذا الطالب ({day_lbl} · {shift_lbl})، "
                        "لكن لا يوجد رابط/زر انضمام في المنصة."
                    )
    return row


def unique_people(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    key = "الرقم الاكاديمي" if "الرقم الاكاديمي" in df.columns else "الاسم"
    subset = [key]
    for column in ("اليوم", "الدوام", "الشعبة"):
        if column in df.columns and column not in subset:
            subset.append(column)
    return df.drop_duplicates(subset=subset)


def distribution_table(merged_df: pd.DataFrame) -> pd.DataFrame:
    work = merged_df.copy()
    work = work[work["اليوم"].map(clean_value) != ""]
    if work.empty:
        return pd.DataFrame()
    people = unique_people(work)
    summary = (
        people.groupby(["اليوم", "الدوام"], dropna=False)
        .size()
        .reset_index(name="عدد الطلاب")
    )
    day_order = {day: index for index, day in enumerate(STANDARD_DAYS)}
    summary["_order"] = summary["اليوم"].map(lambda day: day_order.get(day, 99))
    return summary.sort_values(["_order", "الدوام"]).drop(columns="_order").reset_index(drop=True)


def read_log_tail(limit: int = 80) -> str:
    if not LOG_FILE.exists():
        return "لا يوجد سجل بعد."
    lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lines[-limit:])


def page_home(students_df: pd.DataFrame | None, source_name: str, merged_df: pd.DataFrame | None) -> None:
    render_section("وضع التشغيل", "الأرقام تتحدث عن الملف المفتوح والجداول المحفوظة على الجهاز.")
    student_count = 0 if students_df is None else len(students_df)
    section_count = 0 if students_df is None else students_df["الشعبة"].nunique()
    major_count = 0 if students_df is None else students_df["التخصص"].nunique()
    lecture_count = len(st.session_state.get("schedules") or [])
    ready_count = 0 if students_df is None else len(login_ready(students_df))
    distributed = 0 if merged_df is None else int((merged_df["اليوم"].map(clean_value) != "").sum())

    columns = st.columns(4, gap="medium")
    with columns[0]:
        render_kpi("الطلاب", student_count, source_name or "لم يُفتح ملف")
    with columns[1]:
        render_kpi("الشعب", section_count, f"{major_count} تخصص")
    with columns[2]:
        render_kpi("بيانات الدخول", ready_count, "كلمة مرور ومعرف", "gold")
    with columns[3]:
        render_kpi("محاضرات محفوظة", lecture_count, f"{distributed} صف توزيع", "")

    assignment_report = st.session_state.get("assignment_report")
    assignment_details = st.session_state.get("assignment_details")
    quiz_details = st.session_state.get("quiz_details")
    teams_details = st.session_state.get("teams_meeting_details")
    for name, frame in (
        ("assignment_details", assignment_details),
        ("quiz_details", quiz_details),
        ("teams_meeting_details", teams_details),
    ):
        if not isinstance(frame, pd.DataFrame):
            setattr(st.session_state, name, pd.DataFrame())

    assignment_details = st.session_state.assignment_details
    quiz_details = st.session_state.quiz_details
    teams_details = st.session_state.teams_meeting_details
    today = date.today()
    upcoming_window = datetime.now() + timedelta(hours=24)
    due_assignments = pd.DataFrame()
    if (
        isinstance(assignment_details, pd.DataFrame)
        and not assignment_details.empty
        and "حالة الفحص" in assignment_details.columns
        and "تاريخ الاستحقاق" in assignment_details.columns
    ):
        needs_action = assignment_details["حالة الفحص"].map(clean_value).str.startswith(
            ("غير مسلّم", "مسودة")
        )
        parsed_due = assignment_details["تاريخ الاستحقاق"].map(
            lambda value: _assignment_checker.parse_moodle_datetime(clean_value(value))
        )
        due_assignments = assignment_details[
            needs_action
            & parsed_due.map(
                lambda value: value is not None
                and value.date() <= today
            )
        ].copy()

    closing_quizzes = pd.DataFrame()
    if (
        isinstance(quiz_details, pd.DataFrame)
        and not quiz_details.empty
        and "وقت الإغلاق" in quiz_details.columns
    ):
        closes = quiz_details["وقت الإغلاق"].map(
            lambda value: parse_quiz_datetime(clean_value(value))
        )
        closing_quizzes = quiz_details[
            closes.map(
                lambda value: value is not None
                and datetime.now() <= value <= upcoming_window
            )
            & quiz_details.get(
                "حالة المحاولة",
                pd.Series(index=quiz_details.index, dtype=str),
            ).map(clean_value).ne("محاولة مكتملة")
        ].copy()

    live_meetings = pd.DataFrame()
    if (
        isinstance(teams_details, pd.DataFrame)
        and not teams_details.empty
        and "حالة اللقاء" in teams_details.columns
    ):
        live_meetings = teams_details[
            teams_details["حالة اللقاء"].map(clean_value).str.contains(
                "جارية|الآن|مباشر|جارٍ",
                regex=True,
            )
        ].copy()

    retry_assignment_count = 0
    if isinstance(assignment_report, pd.DataFrame) and not assignment_report.empty:
        retry_assignment_count = int(
            (
                assignment_report.get(
                    "حالة الدخول",
                    pd.Series(index=assignment_report.index, dtype=str),
                ).map(clean_value).ne("تم الدخول")
            ).sum()
        )
    quiz_report = st.session_state.get("quiz_report")
    retry_quiz_count = 0
    if isinstance(quiz_report, pd.DataFrame) and not quiz_report.empty:
        retry_quiz_count = int(
            (
                quiz_report.get(
                    "حالة الدخول",
                    pd.Series(index=quiz_report.index, dtype=str),
                ).map(clean_value).ne("تم الدخول")
            ).sum()
        )
    tasks = pd.DataFrame(
        [
            {
                "المتابعة": "واجبات متأخرة أو مستحقة اليوم",
                "العدد": len(due_assignments),
                "آخر فحص": _format_report_age(st.session_state.get("assignment_report_at")),
                "الحالة": "يحتاج متابعة" if len(due_assignments) else "لا توجد عناصر عاجلة",
            },
            {
                "المتابعة": "اختبارات تغلق خلال 24 ساعة",
                "العدد": len(closing_quizzes),
                "آخر فحص": _format_report_age(st.session_state.get("quiz_report_at")),
                "الحالة": "أعد الفحص للتأكد" if _report_is_stale(st.session_state.get("quiz_report_at")) else "ضمن آخر فحص",
            },
            {
                "المتابعة": "لقاءات Teams جارية حسب الفحص",
                "العدد": len(live_meetings),
                "آخر فحص": _format_report_age(st.session_state.get("teams_report_at")),
                "الحالة": "أعد الجمع للتحديث" if _report_is_stale(st.session_state.get("teams_report_at"), 6) else "ضمن آخر جمع",
            },
            {
                "المتابعة": "شعب تحتاج إعادة فحص",
                "العدد": retry_assignment_count + retry_quiz_count,
                "آخر فحص": "الواجبات والاختبارات",
                "الحالة": "يوجد فحص متعذر" if retry_assignment_count + retry_quiz_count else "لا يوجد",
            },
        ]
    )
    render_section(
        "متابعة اليوم",
        "ملخص من آخر نتائج محفوظة في هذه الجلسة؛ لا يجري أي فحص تلقائي. أعد الفحص إذا كانت البيانات قديمة.",
    )
    task_cols = st.columns(3, gap="medium")
    with task_cols[0]:
        render_kpi("واجبات مستحقة/متأخرة", len(due_assignments), _format_report_age(st.session_state.get("assignment_report_at")), "red" if len(due_assignments) else "")
    with task_cols[1]:
        render_kpi("اختبارات تغلق خلال 24 ساعة", len(closing_quizzes), _format_report_age(st.session_state.get("quiz_report_at")), "gold" if len(closing_quizzes) else "")
    with task_cols[2]:
        render_kpi("لقاءات Teams جارية", len(live_meetings), _format_report_age(st.session_state.get("teams_report_at")))
    if any(
        _report_is_stale(st.session_state.get(key), max_age)
        for key, max_age in (
            ("assignment_report_at", 24),
            ("quiz_report_at", 24),
            ("teams_report_at", 6),
        )
    ):
        st.warning("بعض بيانات المتابعة قديمة أو لم تُفحص بعد؛ الأعداد أعلاه تخص آخر نتائج محفوظة فقط.")
    show_table(tasks, 250)
    with st.expander("تفاصيل العناصر القريبة"):
        if not closing_quizzes.empty:
            st.markdown("**اختبارات تغلق خلال 24 ساعة**")
            quiz_cols = [column for column in ("الشعبة", "اسم المادة", "اسم الاختبار", "يُغلق", "حالة المحاولة") if column in closing_quizzes.columns]
            show_table(closing_quizzes[quiz_cols], 240)
        if not due_assignments.empty:
            st.markdown("**واجبات تحتاج متابعة**")
            assignment_cols = [column for column in ("الشعبة", "اسم المادة", "اسم الواجب", "حالة الفحص", "تاريخ الاستحقاق") if column in due_assignments.columns]
            show_table(due_assignments[assignment_cols], 240)
        if not live_meetings.empty:
            st.markdown("**لقاءات Teams الجارية حسب آخر جمع**")
            meeting_cols = [column for column in ("الشعبة", "اسم الطالب", "اسم المادة", "عنوان اللقاء", "وقت البداية", "حالة اللقاء") if column in live_meetings.columns]
            show_table(live_meetings[meeting_cols], 240)

    shortcut_cols = st.columns(3, gap="small")
    for column, target_page, label in zip(
        shortcut_cols,
        ("فحص الواجبات", "فحص الاختبارات", "محاضرات التيمز"),
        ("فتح فحص الواجبات", "فتح فحص الاختبارات", "فتح محاضرات التيمز"),
    ):
        with column:
            if st.button(label, key=f"home_shortcut_{target_page}"):
                st.session_state.navigation_target = target_page
                st.rerun()

    render_section("مسار العمل", "كل زر في الشريط الجانبي ينفّذ مرحلة من نفس الملف.")
    st.markdown(
        """
        <div class="step-grid">
            <div class="step-card"><strong>1. الطلاب</strong><span>راجع التخصص والشعبة والفترة، وتأكد أن حسابات الدخول مكتملة.</span></div>
            <div class="step-card"><strong>2. الجداول والتوزيع</strong><span>كل يوم فيه محاضرتان: من 4 إلى 7، ومن 7 إلى 10، ولكل مادة محاضرها.</span></div>
            <div class="step-card"><strong>3. التحضير الأسبوعي</strong><span>نزّل شيت اليوم والدوام، أو ملف الأسبوع مقسوماً على الأيام.</span></div>
            <div class="step-card"><strong>4. فحص الواجبات</strong><span>واجبات الشعبة التي تحتاج تسليماً فقط — دون المتأخرة أو شعب أخرى.</span></div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def page_students(students_df: pd.DataFrame) -> None:
    render_section("تحديد النطاق", "هذه التصفية تُستخدم أيضاً في الجداول والتحضير وفحص الواجبات.")
    with st.container(border=True):
        major, section, period, query = render_scope_filters(students_df)
        scoped = apply_student_scope(students_df, major, section, period, query)
        ready = login_ready(scoped)

    kpi_cols = st.columns(3, gap="medium")
    with kpi_cols[0]:
        render_kpi("ضمن التصفية", len(scoped), "طالب")
    with kpi_cols[1]:
        render_kpi("جاهزون للدخول", len(ready), "لديهم معرف وكلمة مرور", "gold")
    with kpi_cols[2]:
        render_kpi("الشعب الظاهرة", scoped["الشعبة"].nunique() if not scoped.empty else 0, "بعد التصفية")

    selected_sections = _normalize_section_selection(section)
    if selected_sections is not None:
        render_section(section_scope_label(section), "الاسم والرقم الأكاديمي يظهران للشعب المحددة.")
        show_table(roster_frame(scoped), 420)

    render_section("جدول الطلاب", "كلمات المرور مخفية على الشاشة، وتبقى داخل ملف التنزيل لأن التحضير يحتاجها.")
    with st.container(border=True):
        display_cols = [
            col
            for col in [
                "اسم الطالب",
                "رقم الهوية",
                "البريد الإلكتروني",
                "التخصص",
                "الشعبة",
                "الفترة",
                "الرقم الجامعي",
                "رقم الجوال",
                "كلمة المرور",
            ]
            if col in scoped.columns
        ]
        show_table(mask_sensitive_columns(scoped[display_cols]), 520)
        st.download_button(
            "تنزيل الطلاب الظاهرين",
            data=dataframe_to_excel_bytes(scoped, "الطلاب"),
            file_name=f"طلاب_{major}_{section_scope_label(section)}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )


def _render_schedule_notice() -> None:
    notice = st.session_state.pop("schedule_notice", None)
    if not isinstance(notice, dict):
        return
    message = clean_value(notice.get("message", ""))
    level = notice.get("level")
    if not message or level not in {"success", "warning", "error", "info"}:
        return

    icons = {
        "success": ":material/check_circle:",
        "warning": ":material/warning:",
        "error": ":material/error:",
        "info": ":material/info:",
    }
    st.toast(message, icon=icons[level], duration="long")
    getattr(st, level)(message)


def page_schedules(students_df: pd.DataFrame, merged_df: pd.DataFrame | None) -> None:
    _render_schedule_notice()
    render_section(
        "نطاق السحب",
        "اختر كل الشعب أو شعبة واحدة أو عدة شعب. يُسحب جدول كل شعبة من حساب ممثل واحد ثم يوزّع على طلابها.",
    )
    with st.container(border=True):
        major_values = sort_labels(students_df["التخصص"].unique()) if "التخصص" in students_df else []
        period_values = sort_labels(students_df["الفترة"].unique()) if "الفترة" in students_df else []
        major_options = ["الكل"] + major_values
        period_options = ["الكل"] + period_values
        default_major = (
            students_df["التخصص"].map(clean_value).value_counts().index[0]
            if major_values and "التخصص" in students_df
            else "الكل"
        )
        default_period = "مسائي" if "مسائي" in period_values else (
            period_values[0] if len(period_values) == 1 else "الكل"
        )
        if st.session_state.get("schedule_filter_major") not in major_options:
            st.session_state.schedule_filter_major = default_major
        if st.session_state.get("schedule_filter_period") not in period_options:
            st.session_state.schedule_filter_period = default_period

        filter_col_1, filter_col_2 = st.columns(2, gap="medium")
        with filter_col_1:
            major = st.selectbox("التخصص", major_options, key="schedule_filter_major")
        with filter_col_2:
            period = st.selectbox("الفترة", period_options, key="schedule_filter_period")
        query = clean_value(
            st.text_input(
                "بحث سريع",
                key="schedule_student_query",
                placeholder="اسم الطالب أو الرقم الأكاديمي أو رقم الهوية",
            )
        )

        option_source = apply_student_sections_scope(students_df, major, None, period)
        section_options = sort_labels(option_source["الشعبة"].unique()) if "الشعبة" in option_source else []
        selection_mode = st.segmented_control(
            "الشعب المطلوب سحبها وعرض توزيعها",
            ["كل الشعب", "اختيار شعب"],
            default="كل الشعب",
            key="schedule_section_mode",
            width="stretch",
        )
        selected_sections: set[str] | None = None
        if selection_mode == "اختيار شعب":
            previous_selection = st.session_state.get("schedule_selected_sections", [])
            st.session_state.schedule_selected_sections = [
                value for value in previous_selection if value in section_options
            ]
            selected_values = st.multiselect(
                "حدد شعبة واحدة أو أكثر",
                section_options,
                key="schedule_selected_sections",
                placeholder="ابحث واختر شعبة أو عدة شعب",
            )
            selected_sections = set(selected_values)
            if not selected_sections:
                st.info("اختر شعبة واحدة على الأقل، أو غيّر الاختيار إلى «كل الشعب».")

        scoped = apply_student_sections_scope(students_df, major, selected_sections, period, query)
        ready = login_ready(scoped)
        section_values = scoped["الشعبة"].map(clean_value) if "الشعبة" in scoped.columns else pd.Series(dtype=str)
        ready_section_values = ready["الشعبة"].map(clean_value) if "الشعبة" in ready.columns else pd.Series(dtype=str)
        all_sections = set(section_values) - {""}
        ready_sections = set(ready_section_values) - {""}
        missing_login_sections = sort_labels(all_sections - ready_sections)
        try:
            representatives = pick_sample_representatives(ready) if not ready.empty else ready
        except Exception as exc:
            representatives = ready.iloc[0:0]
            st.error(f"تعذر تحديد ممثلي الشعب: {exc}")

        st.markdown(
            f"""
            <div class="callout">
                النطاق الحالي: {selection_mode} · {len(scoped)} طالب عبر
                {scoped['الشعبة'].nunique() if not scoped.empty else 0} شعبة.
                مؤهّل للسحب {len(representatives)} حساب ممثل موزّع على
                {representatives['الشعبة'].nunique() if not representatives.empty else 0} شعبة.
            </div>
            """,
            unsafe_allow_html=True,
        )
        if missing_login_sections:
            st.warning(
                f"لن تُسحب جداول {len(missing_login_sections)} شعبة لعدم وجود بيانات دخول صالحة: "
                + "، ".join(missing_login_sections)
            )
        else:
            st.caption("تتوفر بيانات دخول صالحة لكل الشعب ضمن النطاق الحالي.")

        action_col, cache_col = st.columns(2, gap="medium")
        with action_col:
            confirm = st.checkbox("أؤكد أن لدي صلاحية استخدام هذه الحسابات لسحب الجداول.", key="confirm_schedule")
            start_pull = st.button(
                "سحب الجداول من المنصة",
                type="primary",
                disabled=not confirm or representatives.empty or (
                    selection_mode == "اختيار شعب" and not selected_sections
                ),
            )
        with cache_col:
            st.write("")
            st.write("")
            reload_cache = st.button("تحديث الجداول المحفوظة")
            st.caption("يعيد تحميل كامل الكاش المحلي؛ السحب من المنصة يلتزم بنطاق الشعب المحدد.")

    if reload_cache:
        st.session_state.schedules = load_schedule_cache()
        st.session_state.schedules_version = st.session_state.get("schedules_version", 1) + 1
        st.session_state.merged_key = None
        push_op("تحديث الكاش", f"عدد المحاضرات المحفوظة: {len(st.session_state.schedules)}")
        st.session_state.schedule_notice = {
            "level": "success",
            "message": f"تم تحديث الجداول المحفوظة: {len(st.session_state.schedules)} محاضرة.",
        }
        st.rerun()

    if start_pull:
        progress_bar = st.progress(0)
        status_box = st.empty()
        live_table = st.empty()
        live_rows: list[dict] = []
        progress_toast = st.toast(
            "بدأ سحب الجداول من منصة الجامعة.",
            icon="spinner",
            duration="infinite",
        )

        def on_progress(current: int, total: int, info: dict) -> None:
            live_rows.append(info)
            progress_bar.progress(current / total if total else 1.0)
            progress_toast.toast(
                f"سحب الجداول: {current} من {total} — شعبة {info.get('الشعبة', '')}",
                icon="spinner",
                duration="infinite",
            )
            status_box.info(
                f"تم فحص {current} من {total}: شعبة {info.get('الشعبة', '')} - {info.get('الحالة', '')}"
            )
            live_table.markdown(table_html(pd.DataFrame(live_rows), 280), unsafe_allow_html=True)

        try:
            with st.spinner("جاري الدخول إلى المنصة وسحب الجداول. أبقِ الصفحة مفتوحة."):
                scrape_all_representative_schedules(
                    representatives,
                    headless=bool(st.session_state.get("run_headless", True)),
                    progress_callback=on_progress,
                )
        except Exception as exc:
            message = f"تعذر إكمال سحب الجداول: {exc.__class__.__name__}: {clean_value(exc)}"
            push_op("فشل سحب الجداول", message)
            st.session_state.schedule_notice = {"level": "error", "message": message}
            st.rerun()

        st.session_state.schedules = load_schedule_cache()
        st.session_state.schedules_version = st.session_state.get("schedules_version", 1) + 1
        st.session_state.merged_key = None
        st.session_state.last_schedule_run = pd.DataFrame(live_rows)
        selected_section_label = (
            "كل الشعب"
            if selected_sections is None
            else "الشعب " + "، ".join(sort_labels(selected_sections))
        )
        push_op("سحب الجداول", f"{len(representatives)} شعبة ضمن {major} / {selected_section_label}")
        successful = sum(
            row.get("الحالة") in {"تم استخراج الجدول", "لا توجد محاضرات"}
            for row in live_rows
        )
        failed = len(live_rows) - successful
        message = (
            f"انتهى السحب: {successful} نتيجة مكتملة من {len(live_rows)} محاولة؛ "
            f"{failed} تحتاج مراجعة. الجداول السابقة للشعب التي تعذّر سحبها محفوظة."
        )
        st.session_state.schedule_notice = {
            "level": "warning" if failed else "success",
            "message": message,
        }
        st.rerun()

    last_run = st.session_state.get("last_schedule_run")
    if isinstance(last_run, pd.DataFrame) and not last_run.empty:
        render_section("آخر عملية سحب", "نتيجة كل شعبة دخلها النظام في آخر تشغيل.")
        show_table(last_run, 280)

    if merged_df is None or merged_df.empty:
        render_empty_state(
            "لا يوجد توزيع بعد",
            "اسحب الجداول من المنصة، أو اضغط تحديث الجداول المحفوظة إذا كان السحب السابق موجوداً.",
        )
        return

    scoped_merged = apply_merged_sections_scope(merged_df, major, selected_sections, period, query)
    summary = distribution_table(scoped_merged)
    render_section("توزيع الدوام", "محاضرة 4–7 ومحاضرة 7–10، حسب بداية المحاضرة في جدول المنصة.")
    if summary.empty:
        st.info("الجداول المحفوظة لا تطابق النطاق الحالي.")
    else:
        show_table(summary, 320)

    detail_cols = [
        col
        for col in ["الاسم", "الشعبة", "التخصص", "الفترة", "اليوم", "الدوام", "مادة اليوم", "المحاضر", "وقت المحاضرة"]
        if col in scoped_merged.columns
    ]
    visible = scoped_merged[scoped_merged["اليوم"].map(clean_value) != ""]
    render_section("تفاصيل المحاضرات", "كل طالب يظهر مع مادة شعبته ووقتها.")
    show_table(visible[detail_cols], 420)


def page_attendance(students_df: pd.DataFrame, merged_df: pd.DataFrame | None) -> None:
    if merged_df is None or merged_df.empty:
        render_empty_state(
            "جهّز الجداول أولاً",
            "افتح صفحة الجداول والتوزيع واسحب الجداول أو حدّث الملف المحفوظ، ثم ارجع إلى هنا لتنزيل التحضير.",
        )
        return

    render_section("نطاق التحضير", "اختر اليوم والدوام لتنزيل الشيت الجاهز بأعمدة ملف ابوبكر.")
    with st.container(border=True):
        major, section, period, query = render_scope_filters(students_df)
        scoped_students = apply_student_scope(students_df, major, section, period, query)
        scoped_merged = apply_merged_scope(merged_df, major, section, period, query)
        days = ["الكل"] + [day for day in STANDARD_DAYS if day in set(scoped_merged["اليوم"])]
        extra_days = sort_labels(
            day for day in scoped_merged["اليوم"].unique() if clean_value(day) and day not in days
        )
        days.extend(extra_days)
        shifts = ["الكل", "محاضرة 4–7", "محاضرة 7–10", "وقت آخر", "بدون وقت"]
        day_col, shift_col = st.columns(2, gap="medium")
        with day_col:
            selected_day = st.selectbox("اليوم", days)
        with shift_col:
            selected_shift = st.selectbox("الدوام", shifts)

    roster = students_studying_on(scoped_students, scoped_merged, selected_day, selected_shift)
    export_df = abubakr_export_frame(roster)

    kpi_cols = st.columns(3, gap="medium")
    with kpi_cols[0]:
        render_kpi("عدد الطلاب", len(roster), "في اليوم والدوام")
    with kpi_cols[1]:
        render_kpi("الشعب", roster["الشعبة"].nunique() if not roster.empty and "الشعبة" in roster.columns else 0, "في هذا التنزيل", "gold")
    with kpi_cols[2]:
        render_kpi("التخصصات", roster["التخصص"].nunique() if not roster.empty and "التخصص" in roster.columns else 0, "ضمن النطاق")

    with st.container(border=True):
        if roster.empty:
            st.info("لا يوجد طلاب في هذا اليوم والدوام داخل النطاق المحدد.")
        else:
            show_table(mask_sensitive_columns(export_df), 420)

        file_label = f"تحضير_{selected_day}_{selected_shift}".replace(" ", "_")
        left, right = st.columns(2, gap="medium")
        with left:
            st.download_button(
                "تنزيل شيت اليوم والدوام",
                data=dataframe_to_excel_bytes(export_df, selected_day[:31] or "التحضير"),
                file_name=f"{file_label}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
                disabled=roster.empty,
            )
        with right:
            st.download_button(
                "تنزيل ملف الأسبوع كاملاً",
                data=weekly_abubakr_workbook_bytes(
                    students_df, merged_df, major, section, period, query
                ),
                file_name=f"التحضير_الاسبوعي_{major}_{section_scope_label(section)}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        st.caption(
            "التنزيل بنفس أعمدة ملف ابوبكر: اسم الطالب، رقم الجوال، رقم الهوية، البريد، كلمة المرور، التخصص، الشعبة، المدة، الرقم الجامعي، الفترة، المحضر. ملف الأسبوع يقسم الشيتات حسب الأيام."
        )


def build_section_subjects_by_day(
    schedules_df: pd.DataFrame | None,
    shift: str,
) -> dict[str, dict[str, list[str]]]:
    if schedules_df is None or schedules_df.empty:
        return {}
    rows = schedules_df.copy()
    if shift != "الكل" and "الدوام" in rows.columns:
        rows = rows[rows["الدوام"].map(clean_value) == shift]
    subjects: dict[str, dict[str, list[str]]] = {}
    for _, row in rows.iterrows():
        section = clean_value(row.get("الشعبة", ""))
        day = clean_value(row.get("اليوم", ""))
        subject = clean_value(row.get("مادة اليوم", "")) or clean_value(row.get("المادة", ""))
        if not section or not day or not subject:
            continue
        day_subjects = subjects.setdefault(section, {}).setdefault(day, [])
        if subject not in day_subjects:
            day_subjects.append(subject)
    return subjects


def page_comprehensive_check(students_df: pd.DataFrame, merged_df: pd.DataFrame | None) -> None:
    from comprehensive_view import (
        LUXURY_CSS,
        render_live_hud_html,
        render_live_hud_simple,
        render_student_luxury_card,
        render_assignment_result_card,
        render_quiz_result_card,
        render_detail_table,
        render_kpi_grid_html,
        clean_val as _clean_val_lux,
    )

    st.markdown(LUXURY_CSS, unsafe_allow_html=True)

    render_section(
        "وحدة التشيك الشامل في كل المواد (الواجبات والاختبارات)",
        "فحص فائق السرعة لكافة المقررات الدراسية لرصد الواجبات المسلّمة والمعلقة والاختبارات والكويزات المنجزة والمتاحة مع روابط التسليم والدرجات في دقائق معدودة.",
    )

    st.markdown(
        """
        <div style="display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 22px; direction: rtl;">
            <span style="background: rgba(14, 165, 233, 0.12); color: #0284c7; border: 1.5px solid rgba(14, 165, 233, 0.3); padding: 7px 16px; border-radius: 20px; font-weight: 800; font-size: 13px;">
                <span class="mat-icon">bolt</span> فحص متزامن فائق السرعة (Direct HTTP)
            </span>
            <span style="background: rgba(16, 185, 129, 0.12); color: #10b981; border: 1.5px solid rgba(16, 185, 129, 0.3); padding: 7px 16px; border-radius: 20px; font-weight: 800; font-size: 13px;">
                <span class="mat-icon">lock</span> اتصال مباشر وخفيف بدون متصفح
            </span>
            <span style="background: rgba(245, 158, 11, 0.12); color: #d97706; border: 1.5px solid rgba(245, 158, 11, 0.3); padding: 7px 16px; border-radius: 20px; font-weight: 800; font-size: 13px;">
                <span class="mat-icon">target</span> كشف شامل للواجبات والكويزات معاً
            </span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        st.markdown("#### إعداد وتشغيل عملية الفحص الشامل")
        col_scope, col_workers = st.columns([2, 1])
        with col_scope:
            target_scope = st.selectbox(
                "1. نطاق المقررات المستهدفة:",
                [
                    "فحص كافة المقررات الدراسية (شامل كل المواد)",
                    "اليوم الحالي فقط",
                    "السبت",
                    "الأحد",
                    "الاثنين",
                    "الثلاثاء",
                    "الأربعاء",
                    "الخميس",
                ],
                key="comp_scope_select",
            )
        with col_workers:
            workers = st.slider(
                "2. مسارات الفحص المتزامنة (Threads):",
                min_value=1,
                max_value=6,
                value=4,
                help="عدد الطلاب المفحوصين بالتوازي في نفس اللحظة",
                key="comp_workers_slider",
            )

        col_mode, col_sec = st.columns([1.6, 1.4])
        with col_mode:
            student_mode = st.radio(
                "3. تحديد الطلاب:",
                ["جميع الطلاب في الملف", "ممثل واحد لكل شعبة", "اختيار شعب محددة"],
                horizontal=True,
                key="comp_student_mode_radio",
            )
        with col_sec:
            all_sections = [s for s in sort_labels(students_df["الشعبة"].dropna().unique()) if s]
            target_sections = st.multiselect(
                "الشُعب المحددة (يمكنك اختيار أكثر من شعبة):",
                all_sections,
                default=[],
                placeholder="اختر شعبة واحدة أو أكثر...",
                disabled=(student_mode != "اختيار شعب محددة"),
                key="comp_target_sections_multiselect",
            )

        col_act1, col_act2 = st.columns(2)
        with col_act1:
            check_assigns = st.checkbox("فحص الواجبات", value=True, key="comp_check_assigns")
        with col_act2:
            check_quizzes = st.checkbox("فحص الاختبارات والكويزات", value=True, key="comp_check_quizzes")

        st.caption(
            "معدل السرعة الفعلي: حوالي 10 إلى 12 ثانية لكل طالب. "
            "مع 4 مسارات متزامنة: يتم فحص 180 طالب في قرابة 10 دقائق فقط!"
        )

        start_btn = st.button(
            "بدء التشيك الشامل في كل المواد الآن",
            type="primary",
            key="comp_start_button",
        )

    # Live HUD Container
    live_hud_placeholder = st.empty()

    # Handle execution
    if start_btn:
        from fast_lms_engine import run_fast_checks

        if student_mode == "اختيار شعب محددة":
            if not target_sections:
                st.warning("⚠️ يرجى تحديد شعبة واحدة على الأقل لبدء الفحص.")
                return
            target_students = students_df[
                students_df["الشعبة"].astype(str).isin([str(s) for s in target_sections])
            ].copy()
        elif student_mode == "ممثل واحد لكل شعبة":
            from student_scan import select_students_for_scan, SCAN_SELECTION_REPRESENTATIVE
            target_students = select_students_for_scan(students_df, SCAN_SELECTION_REPRESENTATIVE)
        else:
            target_students = students_df.copy()

        target_students = target_students.reset_index(drop=True)
        total_students = len(target_students)

        if total_students == 0:
            st.warning("لم يتم العثور على أي طلاب مطابقين للشروط المحددة.")
            return

        live_results: list[dict] = []
        start_time = time.time()

        def on_comp_progress(current: int, total: int, result: dict) -> None:
            live_results.append(result)
            s_name = result.get("اسم الطالب", "")
            s_sec = result.get("الشعبة", "")
            s_time = result.get("زمن الفحص (ثانية)", 0)
            hud_code = render_live_hud_html(
                current=current,
                total=total,
                last_student_name=s_name,
                last_section=s_sec,
                last_time=s_time,
                start_time=start_time,
                recent_students=live_results,
            )
            if hasattr(live_hud_placeholder, "html"):
                live_hud_placeholder.html(hud_code)
            else:
                live_hud_placeholder.markdown(hud_code, unsafe_allow_html=True)

        day_param = "الكل"
        if target_scope != "فحص كافة المقررات الدراسية (شامل كل المواد)":
            if target_scope == "اليوم الحالي فقط":
                day_param = datetime.now().strftime("%A")
            else:
                day_param = target_scope

        summary_df, assign_df, quiz_df = run_fast_checks(
            target_students,
            max_workers=workers,
            check_assignments=check_assigns,
            check_quizzes=check_quizzes,
            target_day=day_param,
            progress_callback=on_comp_progress,
        )

        st.session_state.comp_report = summary_df
        st.session_state.comp_assignments = assign_df
        st.session_state.comp_quizzes = quiz_df
        st.session_state.comp_total_time = round(time.time() - start_time, 1)
        st.session_state.comp_completed_at = datetime.now().strftime("%Y-%m-%d %I:%M %p")
        live_hud_placeholder.empty()

    # Render Results if available in session state
    if "comp_report" in st.session_state and not st.session_state.comp_report.empty:
        summary_df = st.session_state.comp_report
        assign_df = st.session_state.get("comp_assignments", pd.DataFrame())
        quiz_df = st.session_state.get("comp_quizzes", pd.DataFrame())

        st.divider()

        # Header with completion notice
        total_time = st.session_state.get("comp_total_time", 0)
        completed_at = st.session_state.get("comp_completed_at", "")
        st.markdown(
            f"""
            <div style="background: linear-gradient(135deg, rgba(16,185,129,0.08) 0%, rgba(59,130,246,0.08) 100%); border: 1.5px solid rgba(16,185,129,0.3); border-radius: 16px; padding: 18px 24px; margin-bottom: 20px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; direction: rtl; text-align: right;">
                <div>
                    <h3 style="margin: 0; font-size: 19px; font-weight: 900; color: #065f46;">
                        <span class="mat-icon">celebration</span> تم اكتمال الفحص الشامل بنجاح
                    </h3>
                    <p style="margin: 4px 0 0 0; font-size: 13px; color: #64748b; font-weight: 700;">
                        توقيت الإنجاز: {completed_at} · استغرق بالكامل: <b>{total_time} ثانية</b> (متوسط <b>{total_time/len(summary_df):.1f}ث / طالب</b>)
                    </p>
                </div>
                <div>
                    <span style="background: #10b981; color: #fff; padding: 6px 16px; border-radius: 20px; font-size: 13px; font-weight: 900;">
                        جاهز للمتابعة والتصدير <span class="mat-icon-sm">check_circle</span>
                    </span>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        # KPI Metrics Cards Grid
        total_st = len(summary_df)
        total_sub_assign = int(summary_df["عدد الواجبات المسلّمة"].sum()) if "عدد الواجبات المسلّمة" in summary_df else 0
        total_pend_assign = int(summary_df["عدد الواجبات المعلقة"].sum()) if "عدد الواجبات المعلقة" in summary_df else 0
        total_fin_quiz = int(summary_df["اختبارات منجزة"].sum()) if "اختبارات منجزة" in summary_df else 0
        total_avail_quiz = int(summary_df["اختبارات متاحة"].sum()) if "اختبارات متاحة" in summary_df else 0
        avg_speed = summary_df["زمن الفحص (ثانية)"].mean() if "زمن الفحص (ثانية)" in summary_df else 0

        st.markdown(
            f"""
            <div class="kpi-grid">
                <div class="kpi-card">
                    <div class="kpi-title"><span class="mat-icon-sm">group</span> إجمالي الطلاب المفحوصين</div>
                    <div class="kpi-value">{total_st}</div>
                    <div class="kpi-sub info">كافة الحسابات مشمولة بالفحص</div>
                </div>
                <div class="kpi-card" style="border-inline-start: 4px solid #10b981;">
                    <div class="kpi-title"><span class="mat-icon-sm">task_alt</span> الواجبات المسلّمة</div>
                    <div class="kpi-value" style="color: #059669;">{total_sub_assign}</div>
                    <div class="kpi-sub success">تم إنجازها وتسليمها بنجاح</div>
                </div>
                <div class="kpi-card" style="border-inline-start: 4px solid #f59e0b;">
                    <div class="kpi-title"><span class="mat-icon-sm">warning</span> واجبات تحتاج إلى تسليم</div>
                    <div class="kpi-value" style="color: #d97706;">{total_pend_assign}</div>
                    <div class="kpi-sub warning">تحتاج تسليم وإنجاز فوري</div>
                </div>
                <div class="kpi-card" style="border-inline-start: 4px solid #7c3aed;">
                    <div class="kpi-title"><span class="mat-icon-sm">quiz</span> الكويزات المنجزة</div>
                    <div class="kpi-value" style="color: #7c3aed;">{total_fin_quiz}</div>
                    <div class="kpi-sub info">تمت المحاولة ورصد الدرجات</div>
                </div>
                <div class="kpi-card" style="border-inline-start: 4px solid #ef4444;">
                    <div class="kpi-title"><span class="mat-icon-sm">local_fire_department</span> كويزات متاحة للحل</div>
                    <div class="kpi-value" style="color: #dc2626;">{total_avail_quiz}</div>
                    <div class="kpi-sub danger">مفتوحة حالياً ولم تُنجز</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        # Download Excel
        excel_buffer = io.BytesIO()
        with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
            export_sum = summary_df.drop(columns=["_assignment_rows", "_quiz_rows"], errors="ignore")
            export_sum.to_excel(writer, sheet_name="ملخص نتائج الطلاب", index=False)
            if not assign_df.empty:
                assign_df.to_excel(writer, sheet_name="سجل الواجبات الشامل", index=False)
            if not quiz_df.empty:
                quiz_df.to_excel(writer, sheet_name="سجل الاختبارات والكويزات", index=False)

        col_down, _ = st.columns([1, 2])
        with col_down:
            st.download_button(
                "تحميل تقرير الفحص الشامل بصيغة Excel (منسق)",
                data=excel_buffer.getvalue(),
                file_name=f"تقرير_الفحص_الشامل_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
                key="comp_download_excel_btn",
            )

        # Filters and Search Toolbar
        with st.container(border=True):
            st.markdown("""
            <div class="luxury-section-header">
                <span class="lsh-icon mat-icon">tune</span>
                <span class="lsh-title">لوحة التصفية والفلترة الذكية المتقدمة</span>
                <span class="lsh-badge">فلترة مخصصة</span>
            </div>
            """, unsafe_allow_html=True)

            row1_col1, row1_col2, row1_col3 = st.columns([1.2, 1.2, 1.6])

            # 1. Major filter
            available_majors = ["كل التخصصات"] + [
                m for m in sort_labels(summary_df["التخصص"].dropna().unique()) if m
            ]
            with row1_col1:
                selected_major = st.selectbox(
                    "التخصص:",
                    available_majors,
                    key="comp_filter_major",
                )

            # 2. Section filter (cascades based on major)
            if selected_major != "كل التخصصات":
                sec_pool = summary_df[summary_df["التخصص"].astype(str) == selected_major]["الشعبة"]
            else:
                sec_pool = summary_df["الشعبة"]
            available_sections = ["كل الشعب"] + [
                s for s in sort_labels(sec_pool.dropna().unique()) if s
            ]
            with row1_col2:
                selected_section = st.selectbox(
                    "الشعبة:",
                    available_sections,
                    key="comp_filter_section",
                )

            # 3. Precise Assignment & Tasks status filter
            status_options = [
                "الكل (كافة الطلاب)",
                "تحتاج إلى تسليم فقط (لم يسلّم أي واجب إطلاقاً)",
                "يوجد واجبات تحتاج إلى تسليم (أي تسليم ناقص)",
                "تم تسليمها وقابلة للتحرير (مسودة / تعديل تسليم)",
                "مسلّمة ومكتملة بالكامل (تم إنجاز كافة الواجبات)",
                "لديهم كويزات متاحة للحل",
                "مكتمل تماماً (لا توجد واجبات ولا كويزات معلقة)",
            ]
            with row1_col3:
                selected_status = st.selectbox(
                    "حالة الواجبات والأنشطة:",
                    status_options,
                    key="comp_filter_task_status",
                )

            row2_col1, row2_col2 = st.columns([2.5, 1.5])
            with row2_col1:
                search_query = st.text_input(
                    "بحث سريع بالاسم أو الهوية أو الرقم الجامعي:",
                    placeholder="اكتب اسم الطالب، رقم الهوية، أو الرقم الجامعي...",
                    key="comp_search_query",
                ).strip().lower()

            with row2_col2:
                view_mode = st.radio(
                    "عرض النتائج:",
                    ["بطاقات", "جدول بيانات"],
                    horizontal=True,
                    key="comp_view_mode_radio",
                )

        # Apply the filters
        filtered_df = summary_df.copy()

        # Filter by Major
        if selected_major != "كل التخصصات":
            filtered_df = filtered_df[filtered_df["التخصص"].astype(str) == selected_major]

        # Filter by Section
        if selected_section != "كل الشعب":
            filtered_df = filtered_df[filtered_df["الشعبة"].astype(str) == selected_section]

        # Filter by Search Query
        if search_query:
            filtered_df = filtered_df[
                filtered_df["اسم الطالب"].astype(str).str.lower().str.contains(search_query)
                | filtered_df["رقم الهوية"].astype(str).str.contains(search_query)
                | filtered_df["الرقم الجامعي"].astype(str).str.contains(search_query)
                | filtered_df["الشعبة"].astype(str).str.contains(search_query)
            ]

        # Filter by Task Status
        _pend_col = "واجبات تحتاج إلى تسليم" if "واجبات تحتاج إلى تسليم" in filtered_df.columns else "عدد الواجبات المعلقة"
        _sub_col = "عدد الواجبات المسلّمة"

        if selected_status == "تحتاج إلى تسليم فقط (لم يسلّم أي واجب إطلاقاً)":
            filtered_df = filtered_df[
                (filtered_df[_sub_col] == 0) & (filtered_df[_pend_col] > 0)
            ]
        elif selected_status == "يوجد واجبات تحتاج إلى تسليم (أي تسليم ناقص)":
            filtered_df = filtered_df[filtered_df[_pend_col] > 0]
        elif selected_status == "تم تسليمها وقابلة للتحرير (مسودة / تعديل تسليم)":
            def _has_draft(row):
                for a in row.get("_assignment_rows") or []:
                    st_text = str(a.get("حالة التسليم", "")) + " " + str(a.get("حالة الفحص", ""))
                    if "مسودة" in st_text or "تعديل" in st_text or "draft" in st_text.lower():
                        return True
                return False
            filtered_df = filtered_df[filtered_df.apply(_has_draft, axis=1)]
        elif selected_status == "مسلّمة ومكتملة بالكامل (تم إنجاز كافة الواجبات)":
            filtered_df = filtered_df[
                (filtered_df[_sub_col] > 0) & (filtered_df[_pend_col] == 0)
            ]
        elif selected_status == "لديهم كويزات متاحة للحل":
            filtered_df = filtered_df[filtered_df["اختبارات متاحة"] > 0]
        elif selected_status == "مكتمل تماماً (لا توجد واجبات ولا كويزات معلقة)":
            filtered_df = filtered_df[
                (filtered_df[_pend_col] == 0) & (filtered_df["اختبارات متاحة"] == 0)
            ]

        # Summary strip
        st.markdown(f"""
        <div class="summary-strip">
            <div class="strip-item">الطلاب المطابقون: <b>{len(filtered_df)} من أصل {total_st}</b></div>
            <div class="strip-item">التخصص: <b>{selected_major}</b></div>
            <div class="strip-item">الشعبة: <b>{selected_section}</b></div>
            <div class="strip-item">الحالة: <b>{selected_status}</b></div>
        </div>
        """, unsafe_allow_html=True)

        # Results Tabs
        tab_cards, tab_assigns, tab_quizzes = st.tabs([
            f"نتائج الطلاب ({len(filtered_df)})",
            f"سجل الواجبات ({len(assign_df)})",
            f"سجل الاختبارات ({len(quiz_df)})",
        ])

        with tab_cards:
            if filtered_df.empty:
                st.info("لا توجد نتائج مطابقة لشروط البحث والتصفية.")
            else:
                if view_mode == "بطاقات":
                    from comprehensive_view import render_student_card_top
                    for idx, (_, row) in enumerate(filtered_df.iterrows(), start=1):
                        acad_id = clean_value(row.get("الرقم الجامعي", "")) or clean_value(row.get("رقم الهوية", ""))
                        s_name = clean_value(row.get("اسم الطالب", "طالب"))
                        assign_rows = row.get("_assignment_rows") or []
                        quiz_rows = row.get("_quiz_rows") or []

                        pending_assigns = [
                            a for a in assign_rows
                            if not a.get("is_submitted") and clean_value(a.get("حالة التسليم")) != "مسلّمة للتقييم"
                        ]
                        pending_quizzes = [
                            q for q in quiz_rows
                            if clean_value(q.get("إمكانية المحاولة")) == "نعم"
                            and clean_value(q.get("حالة الطالب")) not in {"منجز", "مكتمل", "محاولة مكتملة"}
                            and clean_value(q.get("حالة المحاولة")) in {"لم تبدأ محاولة", "لم تبدأ المحاولة", "محاولة غير مكتملة"}
                            and not q.get("has_grade")
                            and q.get("completed_attempts", 0) == 0
                        ]

                        with st.container(border=True):
                            # Header with avatar, student info, pills
                            st.markdown(render_student_card_top(row, idx), unsafe_allow_html=True)

                            # Pending items section with direct launcher buttons!
                            if pending_assigns or pending_quizzes:
                                st.markdown("<div style='border-top: 1px dashed #e2e8f0; margin-top: 10px; margin-bottom: 10px;'></div>", unsafe_allow_html=True)
                                for a_idx, a in enumerate(pending_assigns):
                                    a_title = a.get("اسم الواجب", "واجب")
                                    a_course = a.get("اسم المادة", "")
                                    a_due = a.get("تاريخ الاستحقاق", "")
                                    a_url = a.get("رابط الواجب") or a.get("url") or ""

                                    c_desc, c_btn = st.columns([3.8, 1.2], gap="small")
                                    with c_desc:
                                        st.markdown(f"""
                                        <div style="background: #fffbeb; border: 1px solid #fef3c7; border-radius: 10px; padding: 10px 14px; direction: rtl; text-align: right;">
                                            <span style="font-weight: 800; color: #b45309; font-size: 13.5px;">⚠️ واجب يحتاج إلى تسليم: {a_title}</span>
                                            <div style="font-size: 11px; color: #78350f; margin-top: 3px;">📘 {a_course} | موعد التسليم: {a_due}</div>
                                        </div>
                                        """, unsafe_allow_html=True)
                                    with c_btn:
                                        if st.button("إضافة تسليم 🚀", type="primary", key=f"comp_sub_btn_{acad_id}_{idx}_{a_idx}", disabled=not acad_id or not a_url or spawn_submit_process is None):
                                            try:
                                                status = spawn_submit_process(academic_id=acad_id, assignment_url=a_url)
                                                if status in ("launched", "attached", None, True):
                                                    st.success(f"🚀 جاري فتح بروفايل {s_name} وتسجيل الدخول والتوجه لصفحة الواجب...")
                                                elif status == "busy":
                                                    st.warning(f"متصفح {s_name} قيد الفتح حالياً. انتظر بضع ثوانٍ...")
                                                elif status == "profile_busy":
                                                    st.warning(f"بروفايل {s_name} مفتوح حالياً...")
                                                else:
                                                    st.error(f"تعذر فتح البروفايل: {status}")
                                            except Exception as exc:
                                                st.error(f"حدث خطأ أثناء فتح البروفايل: {exc}")

                                for q_idx, q in enumerate(pending_quizzes):
                                    q_title = q.get("اسم الاختبار", "اختبار")
                                    q_course = q.get("اسم المادة", "")
                                    q_closes = q.get("وقت الإغلاق", "")
                                    q_url = q.get("رابط الاختبار") or q.get("url") or ""

                                    c_desc, c_btn = st.columns([3.8, 1.2], gap="small")
                                    with c_desc:
                                        st.markdown(f"""
                                        <div style="background: #fdf4ff; border: 1px solid #f0abfc; border-radius: 10px; padding: 10px 14px; direction: rtl; text-align: right;">
                                            <span style="font-weight: 800; color: #86198f; font-size: 13.5px;">🎯 كويز متاح للحل: {q_title}</span>
                                            <div style="font-size: 11px; color: #701a75; margin-top: 3px;">📘 {q_course} | يغلق: {q_closes}</div>
                                        </div>
                                        """, unsafe_allow_html=True)
                                    with c_btn:
                                        if st.button("بدء الكويز ✍️", key=f"comp_quiz_btn_{acad_id}_{idx}_{q_idx}", disabled=not acad_id or not q_url or spawn_quiz_process is None):
                                            try:
                                                status = spawn_quiz_process(academic_id=acad_id, quiz_url=q_url)
                                                if status in ("launched", "attached", None, True):
                                                    st.success(f"✍️ جاري فتح بروفايل {s_name} وتسجيل الدخول والتوجه للاختبار...")
                                                elif status == "busy":
                                                    st.warning(f"متصفح {s_name} قيد الفتح حالياً...")
                                                else:
                                                    st.error(f"تعذر فتح البروفايل: {status}")
                                            except Exception as exc:
                                                st.error(f"حدث خطأ: {exc}")
                            else:
                                st.markdown("<div style='font-size: 12.5px; color: #10b981; font-weight: 800; margin-top: 6px; direction: rtl; text-align: right;'>✨ ممتاز! كافة الواجبات والاختبارات منجزة بنجاح وبدون أي واجبات تحتاج إلى تسليم.</div>", unsafe_allow_html=True)
                else:
                    # Clean RTL Table
                    display_cols = [
                        "اسم الطالب",
                        "الشعبة",
                        "الرقم الجامعي",
                        "رقم الهوية",
                        "التخصص",
                        "عدد الواجبات المفحوصة",
                        "عدد الواجبات المسلّمة",
                        "واجبات تحتاج إلى تسليم",
                        "عدد الاختبارات",
                        "اختبارات منجزة",
                        "اختبارات متاحة",
                        "زمن الفحص (ثانية)",
                    ]
                    clean_table_df = filtered_df[[c for c in display_cols if c in filtered_df.columns]].copy()
                    table_html_code = clean_table_df.to_html(index=False, classes="clean-table", border=0, escape=True)
                    st.markdown(f'<div class="clean-table-wrap">{table_html_code}</div>', unsafe_allow_html=True)

        with tab_assigns:
            if not assign_df.empty:
                show_assign_cols = [
                    "الشعبة",
                    "اسم الطالب",
                    "اسم المادة",
                    "اسم الواجب",
                    "تاريخ الاستحقاق",
                    "حالة التسليم",
                    "الدرجة",
                    "رابط الواجب",
                ]
                avail_a_cols = [c for c in show_assign_cols if c in assign_df.columns]
                a_table_html = assign_df[avail_a_cols].to_html(index=False, classes="clean-table", border=0, escape=True)
                st.markdown(f'<div class="clean-table-wrap">{a_table_html}</div>', unsafe_allow_html=True)
            else:
                st.info("لا توجد واجبات مسجلة أو لم يتم فحص الواجبات.")

        with tab_quizzes:
            if not quiz_df.empty:
                show_quiz_cols = [
                    "الشعبة",
                    "اسم الطالب",
                    "اسم المادة",
                    "اسم الاختبار",
                    "حالة الاختبار",
                    "وقت الفتح",
                    "وقت الإغلاق",
                    "الدرجة",
                    "رابط الاختبار",
                ]
                avail_q_cols = [c for c in show_quiz_cols if c in quiz_df.columns]
                q_table_html = quiz_df[avail_q_cols].to_html(index=False, classes="clean-table", border=0, escape=True)
                st.markdown(f'<div class="clean-table-wrap">{q_table_html}</div>', unsafe_allow_html=True)
            else:
                st.info("لا توجد اختبارات مسجلة أو لم يتم فحص الاختبارات.")


def page_assignments(students_df: pd.DataFrame, merged_df: pd.DataFrame | None) -> None:
    render_section(
        "نطاق الفحص",
        "اختر نطاق الشعب وطريقة فحص الطلاب: ممثل واحد، جميع الطلاب، أو الأول والأخير من كل شعبة.",
    )
    with st.container(border=True):
        assignment_result_scope = st.segmented_control(
            "الواجبات التي تريد جلبها في النتيجة",
            ["تحتاج إضافة تسليم فقط", "كل الحالات"],
            default="تحتاج إضافة تسليم فقط",
            key="assignment_result_scope",
            width="stretch",
        )
        st.caption(
            "يعرض فحص الواجبات الحالات التي تطابق نطاق النتائج المحدد، مع حفظ حالة كل حساب تم فحصه."
        )
        scope_mode = st.selectbox(
            "نطاق الشعب",
            ["كامل ملف الطلاب", "حسب فلاتر الجدول"],
            key="assignment_scope_mode",
        )
        assignment_selection_mode = st.segmented_control(
            "طريقة اختيار الطلاب للفحص",
            SCAN_SELECTION_MODES,
            default=SCAN_SELECTION_REPRESENTATIVE,
            key="assignment_scan_selection_mode",
            width="stretch",
        )
        st.caption(
            "خيار «جميع الطلاب» يسجل الدخول ويفحص كل حساب تتوفر بيانات دخوله. "
            "خيار «الأول والأخير» يفحص عينة فقط، وقد يستنتج حالة بقية الشعبة."
        )
        use_full_roster = scope_mode == "كامل ملف الطلاب"
        if use_full_roster:
            roster_sections = sort_labels(students_df["الشعبة"].unique())
            roster_section_mode = st.segmented_control(
                "الشعب المطلوب فحصها",
                ["كل الشعب", "اختيار شعب"],
                default="كل الشعب",
                key="assignment_roster_section_mode",
                width="stretch",
            )
            selected_roster_sections: set[str] | None = None
            if roster_section_mode == "اختيار شعب":
                st.session_state.assignment_roster_sections = [
                    value
                    for value in st.session_state.get("assignment_roster_sections", [])
                    if value in roster_sections
                ]
                selected_roster_sections = set(
                    st.multiselect(
                        "حدد شعبة واحدة أو أكثر",
                        roster_sections,
                        key="assignment_roster_sections",
                        placeholder="ابحث واختر الشعب",
                    )
                )
                if not selected_roster_sections:
                    st.info("اختر شعبة واحدة على الأقل قبل بدء الفحص.")
            scoped_source = apply_student_scope(
                students_df, "الكل", selected_roster_sections, "الكل"
            )
            selected_shift = "الكل"
            selected_assignment_day = "كل الأيام"
            scope_label = section_scope_label(selected_roster_sections)
            st.caption(
                f"سيُفحص الطلاب وفق خيار «{assignment_selection_mode}» ضمن النطاق. لا يلزم وجود جدول محفوظ، "
                "ويُقرأ كل مقرر مطابق للشعبة في المنصة."
            )
        else:
            major, section, period, query = render_scope_filters(students_df)
            shift_options = ["الكل", "محاضرة 4–7", "محاضرة 7–10"]
            if st.session_state.get("assignment_shift") not in shift_options:
                st.session_state.assignment_shift = "الكل"
            selected_shift = st.selectbox("الفترة", shift_options, key="assignment_shift")
            selected_assignment_day = ""
            scope_label = section_scope_label(section)
            scoped_source = apply_student_scope(students_df, major, section, period, query)

        scoped = login_ready(scoped_source)
        assignment_students = scoped.iloc[0:0].copy()
        assignment_representatives = scoped.iloc[0:0].copy()
        assignment_check_students = scoped.iloc[0:0].copy()
        assignment_roster_students = scoped_source.iloc[0:0].copy()
        subjects_by_day: dict[str, dict[str, list[str]]] = {}

        if use_full_roster:
            assignment_roster_students = scoped_source.copy().reset_index(drop=True)
            assignment_students = scoped.reset_index(drop=True)
            assignment_representatives = select_students_for_scan(
                assignment_students,
                assignment_selection_mode,
            )
            assignment_check_students = (
                assignment_students.copy()
                if assignment_selection_mode != SCAN_SELECTION_REPRESENTATIVE
                else assignment_representatives.copy()
            )
            if merged_df is not None and not merged_df.empty:
                subjects_by_day = build_section_subjects_by_day(merged_df, "الكل")
        else:
            if merged_df is None or merged_df.empty:
                st.warning("لا يوجد جدول محفوظ؛ لا يمكن تطبيق فلاتر اليوم والفترة.")
            else:
                schedule_scope = apply_merged_scope(merged_df, major, section, period, query)
                subjects_by_day = build_section_subjects_by_day(schedule_scope, selected_shift)
            available_days = {day for days in subjects_by_day.values() for day in days}
            assignment_day_options = ["كل الأيام"]
            assignment_day_options.extend(day for day in STANDARD_DAYS if day in available_days)
            assignment_day_options.extend(
                day for day in sort_labels(available_days) if day and day not in assignment_day_options
            )
            if st.session_state.get("assignment_scan_day") not in assignment_day_options:
                st.session_state.assignment_scan_day = "كل الأيام"
            selected_assignment_day = st.selectbox(
                "يوم فحص الواجبات",
                assignment_day_options,
                key="assignment_scan_day",
            )
            target_assignment_day = (
                "الكل" if selected_assignment_day == "كل الأيام" else selected_assignment_day
            )
            active_sections = {
                section_id
                for section_id, days in subjects_by_day.items()
                if target_assignment_day == "الكل" or target_assignment_day in days
            }
            if target_assignment_day == "الكل":
                # في خيار كل الأيام: تضمين كافة شعب النطاق حتى إن لم يُسحب جدولها بعد
                active_sections = active_sections | (set(scoped["الشعبة"].map(clean_value)) - {""})
            assignment_students = scoped[
                scoped["الشعبة"].map(clean_value).isin(active_sections)
            ].reset_index(drop=True)
            assignment_representatives = select_students_for_scan(
                assignment_students,
                assignment_selection_mode,
            )
            assignment_check_students = (
                assignment_students.copy()
                if assignment_selection_mode != SCAN_SELECTION_REPRESENTATIVE
                else assignment_representatives.copy()
            )
            assignment_roster_students = scoped_source[
                scoped_source["الشعبة"].map(clean_value).isin(active_sections)
            ].reset_index(drop=True)

        target_assignment_day = (
            "الكل"
            if use_full_roster or selected_assignment_day == "كل الأيام"
            else selected_assignment_day
        )
        all_sections = set(assignment_roster_students["الشعبة"].map(clean_value)) - {""}
        eligible_sections = set(assignment_students["الشعبة"].map(clean_value)) - {""}
        missing_credentials = sort_labels(all_sections - eligible_sections)
        missing_credential_students = max(
            0,
            len(assignment_roster_students) - len(assignment_students),
        )
        st.info(
            f"في النطاق {len(all_sections)} شعبة و{len(assignment_roster_students)} طالبًا، "
            f"تتوفر بيانات دخول لـ {len(assignment_students)} طالبًا، "
            f"وسيُفحص {len(assignment_representatives)} حساب وفق خيار «{assignment_selection_mode}»."
        )
        if missing_credential_students:
            st.warning(
                f"لن يُفحص {missing_credential_students} طالبًا لعدم اكتمال بيانات الدخول."
            )
        if missing_credentials:
            st.warning(
                f"لم تُفحص {len(missing_credentials)} شعبة لعدم وجود بيانات دخول صالحة: "
                + "، ".join(missing_credentials)
            )

        st.markdown(
            f"""
            <div class="callout">
                {scope_label} · {selected_shift} · {selected_assignment_day}.
                <br/>أي حالة مسجلة تخص حساب الطالب المفحوص فقط، ولا تُعمّم على زملائه.
            </div>
            """,
            unsafe_allow_html=True,
        )
        render_section("حسابات الفحص", f"طريقة الاختيار: {assignment_selection_mode}.")
        show_table(roster_frame(assignment_representatives), 300)

        assignment_confirm = st.checkbox(
            "أؤكد أن لدي صلاحية استخدام هذه الحسابات لفحص الواجبات وتنزيل مرفقاتها.",
            key="confirm_assignments",
        )
        start_assignment_check = st.button(
            f"بدء فحص واجبات {selected_assignment_day}",
            type="primary",
            disabled=(
                not assignment_confirm
                or assignment_representatives.empty
                or (
                    use_full_roster
                    and roster_section_mode == "اختيار شعب"
                    and not selected_roster_sections
                )
                or (
                    not use_full_roster
                    and isinstance(section, set)
                    and not section
                )
            ),
            key="start_all_day_assignments",
        )
        if start_assignment_check:
            from comprehensive_view import LUXURY_CSS, render_live_hud_simple
            st.markdown(LUXURY_CSS, unsafe_allow_html=True)
            progress_bar = st.progress(0)
            hud_placeholder = st.empty()
            live_results: list[dict] = []
            _assign_scan_start = time.time()

            def on_assignment_progress(current: int, total: int, result: dict) -> None:
                live_results.append(result)
                progress_bar.progress(current / total if total else 1.0)
                hud_html = render_live_hud_simple(
                    current=current,
                    total=total,
                    start_time=_assign_scan_start,
                    recent_students=live_results,
                    hud_title="جاري فحص الواجبات",
                    badge_label=assignment_selection_mode,
                )
                if hasattr(hud_placeholder, "html"):
                    hud_placeholder.html(hud_html)
                else:
                    hud_placeholder.markdown(hud_html, unsafe_allow_html=True)

            options = AssignmentCheckOptions(
                headless=bool(st.session_state.get("run_headless", True)),
                max_students=None,
                save_screenshots=False,
                check_date=datetime.now().strftime("%Y-%m-%d"),
                section_subjects_by_day=subjects_by_day or None,
                target_day=target_assignment_day,
                student_selection_mode=assignment_selection_mode,
            )
            with st.spinner(
                f"جاري فحص الواجبات وفق خيار {assignment_selection_mode} "
                f"· {len(assignment_check_students)} طالب ضمن القائمة · "
                f"{selected_assignment_day}. أبقِ الصفحة مفتوحة."
            ):
                report_df = run_assignment_checks(assignment_check_students, options, on_assignment_progress)
            if not report_df.empty and "يوجد واجبات" in report_df.columns:
                report_df.insert(
                    0,
                    "نتيجة الطالب",
                    report_df["يوجد واجبات"].map(
                        {"نعم": "تحتاج متابعة", "لا": "لا يوجد تسليم مطلوب"}
                    ).fillna("لم يكتمل الفحص"),
                )
            st.session_state.assignment_report = report_df
            st.session_state.assignment_report_at = datetime.now().isoformat(timespec="seconds")
            st.session_state.assignment_scan_representatives = assignment_check_students.copy()
            st.session_state.assignment_scan_roster = assignment_roster_students.copy()
            st.session_state.assignment_report_selection_mode = assignment_selection_mode
            st.session_state.assignment_scan_options = options
            details = getattr(report_df, "attrs", {}).get("assignment_details_df", None)
            if details is None or (isinstance(details, pd.DataFrame) and details.empty):
                details = getattr(report_df, "attrs", {}).pop("assignment_details", None)
            if isinstance(details, list):
                details = pd.DataFrame(details)
            st.session_state.assignment_details = (
                details.copy() if isinstance(details, pd.DataFrame) else pd.DataFrame()
            )
            if isinstance(details, pd.DataFrame) and not details.empty and "حالة الفحص" in details.columns:
                st.session_state.assignment_result_statuses = sort_labels(
                    details["حالة الفحص"].unique()
                )
            else:
                st.session_state.assignment_result_statuses = []
            st.session_state.assignment_submit_section = "اختر شعبة"
            st.session_state.assignment_day_students = assignment_students.copy()
            st.session_state.assignment_package_students = assignment_roster_students.copy()
            st.session_state.assignment_representatives = assignment_representatives.copy()
            st.session_state.assignment_scope_meta = {
                "day": selected_assignment_day,
                "shift": selected_shift,
                "scope": scope_label,
            }
            scanned_count = int(
                report_df.get("حالة الدخول", pd.Series(dtype=str))
                .map(clean_value)
                .ne("لم يُفحص")
                .sum()
            )
            push_op(
                "فحص الواجبات",
                f"{scanned_count} حساب مفحوص / {assignment_selection_mode} / {selected_assignment_day} / {scope_label}",
            )
            st.success(
                f"اكتمل فحص {scanned_count} حساب فعليًا وفق خيار "
                f"{assignment_selection_mode} · {selected_assignment_day}."
            )

    report_df = st.session_state.get("assignment_report")
    details_df = st.session_state.get("assignment_details")
    if not isinstance(report_df, pd.DataFrame):
        report_df = pd.DataFrame()
    if not isinstance(details_df, pd.DataFrame) or details_df.empty:
        saved_details = getattr(report_df, "attrs", {}).get("assignment_details_df", None)
        if saved_details is None or (isinstance(saved_details, pd.DataFrame) and saved_details.empty):
            saved_details = getattr(report_df, "attrs", {}).get("assignment_details", None)
        if isinstance(saved_details, list):
            saved_details = pd.DataFrame(saved_details)
        details_df = saved_details if isinstance(saved_details, pd.DataFrame) else pd.DataFrame()

    from comprehensive_view import LUXURY_CSS as _ASSIGN_LUXURY_CSS
    st.markdown(_ASSIGN_LUXURY_CSS, unsafe_allow_html=True)

    render_section(
        "نتيجة فحص الواجبات",
        "النتيجة تميّز بين حالة الحساب المفحوصة والحالة المستنتجة من عينة الشعبة. "
        "الواجبات غير المرتبطة بيوم تظهر منفصلة ولا تُنسب إلى يوم بالتخمين.",
    )
    saved_assignment_selection_mode = st.session_state.get(
        "assignment_report_selection_mode",
        SCAN_SELECTION_REPRESENTATIVE,
    )
    saved_assignment_roster = st.session_state.get("assignment_scan_roster")
    assignment_coverage = (
        build_scan_coverage_report(
            saved_assignment_roster,
            report_df,
            saved_assignment_selection_mode,
        )
        if isinstance(saved_assignment_roster, pd.DataFrame)
        and saved_assignment_selection_mode != SCAN_SELECTION_REPRESENTATIVE
        else pd.DataFrame()
    )
    if not assignment_coverage.empty:
        with st.container(border=True):
            st.markdown("#### حالة فحص الطلاب")
            st.caption(
                "هذا الجدول يعرض جميع طلاب النطاق. «لم يُفحص» تعني أن النظام لم يفتح حساب الطالب "
                "ولا يملك نتيجة فردية عنه."
            )
            show_table(assignment_coverage, 420)

    found_df = (
        report_df[report_df["يوجد واجبات"] == "نعم"].copy()
        if not report_df.empty and "يوجد واجبات" in report_df.columns
        else report_df.iloc[0:0]
    )
    result_details = details_df
    if (
        assignment_result_scope == "تحتاج إضافة تسليم فقط"
        and not details_df.empty
        and "حالة الفحص" in details_df.columns
    ):
        result_details = details_df[
            details_df["حالة الفحص"].map(clean_value).str.startswith(("غير مسلّم", "مسودة", "معلق", "يحتاج تسليم"))
        ].copy()
    assignment_summary = summarize_assignment_details(result_details)
    if report_df.empty:
        render_empty_state("لا توجد نتيجة واجبات بعد", "شغّل فحص الواجبات من الأعلى.")
    else:
        assignment_meta = st.session_state.get("assignment_scope_meta") or {}
        st.caption(
            f"آخر فحص للواجبات: {_format_report_age(st.session_state.get('assignment_report_at'))}. "
            f"النطاق: {assignment_meta.get('scope', 'غير محفوظ')} · "
            f"{assignment_meta.get('day', 'كل الأيام')} · {assignment_meta.get('shift', 'كل الفترات')}. "
            f"طريقة الاختيار: {saved_assignment_selection_mode}."
        )
        result_cols = st.columns(4, gap="medium")
        with result_cols[0]:
            scanned_count = int(
                report_df.get("حالة الدخول", pd.Series(dtype=str))
                .map(clean_value)
                .ne("لم يُفحص")
                .sum()
            )
            inferred_count = int(
                report_df.get("حالة الدخول", pd.Series(dtype=str))
                .map(clean_value)
                .eq("لم يُفحص")
                .sum()
            )
            render_kpi(
                "الحسابات المفحوصة",
                scanned_count,
                f"{inferred_count} حالة مستنتجة",
            )
        with result_cols[1]:
            action_count = int(assignment_summary["تحتاج تسليم"].sum()) if not assignment_summary.empty else 0
            render_kpi("تحتاج متابعة", action_count, "نتائج مفحوصة أو مستنتجة")
        with result_cols[2]:
            drafts = int(
                details_df.get("حالة الفحص", pd.Series(dtype=str)).map(clean_value).str.startswith("مسودة").sum()
            ) if not details_df.empty else 0
            render_kpi("مسودات تحتاج اعتماد", drafts, "ضمن الواجبات التي تحتاج متابعة")
        with result_cols[3]:
            missing_attachments = int(
                details_df.get("رابط التحميل", pd.Series(index=details_df.index, dtype=str))
                .map(clean_value).eq("").sum()
            ) if not details_df.empty else 0
            render_kpi("بلا مرفق", missing_attachments, "واجبات لا تحتوي ملفًا للتنزيل")
        if "تعذر حل DNS" in set(report_df.get("حالة الدخول", [])):
            st.error("أُوقف الفحص قبل تسجيل الدخول: تعذر حل اسم خادم المنصة عبر DNS. أصلح DNS على الجهاز ثم أعد الفحص.")

        retry_rows = pd.DataFrame()
        failure_mask = pd.Series(False, index=report_df.index)
        for column in ("حالة الدخول", "حالة الفحص"):
            if column in report_df.columns:
                failure_mask |= report_df[column].map(clean_value).str.contains(
                    "فشل|تعذر|تعذّر|لم يكتمل|لم يتم الفحص|أُوقف",
                    regex=True,
                )
        retry_sections = set(report_df.loc[failure_mask, "الشعبة"].map(clean_value)) if "الشعبة" in report_df else set()
        saved_representatives = st.session_state.get("assignment_scan_representatives")
        saved_options = st.session_state.get("assignment_scan_options")
        if isinstance(saved_representatives, pd.DataFrame) and failure_mask.any():
            if saved_assignment_selection_mode == SCAN_SELECTION_REPRESENTATIVE:
                retry_rows = saved_representatives[
                    saved_representatives["الشعبة"].map(clean_value).isin(retry_sections)
                ].copy()
            else:
                retry_student_keys = {
                    student_record_key(row)
                    for _, row in report_df.loc[failure_mask].iterrows()
                }
                retry_rows = saved_representatives[
                    saved_representatives.apply(
                        lambda row: student_record_key(row) in retry_student_keys,
                        axis=1,
                    )
                ].copy()
        if not retry_rows.empty and saved_options is not None:
            if st.button(
                f"إعادة فحص الحسابات المتعذرة فقط ({len(retry_rows)})",
                key="retry_failed_assignments",
            ):
                with st.spinner("إعادة فحص الحسابات التي تعذر فحصها..."):
                    retry_options = replace(
                        saved_options,
                        student_selection_mode=SCAN_SELECTION_ALL,
                    )
                    retry_report = run_assignment_checks(retry_rows, retry_options)
                previous_report = report_df.copy()
                previous_report.attrs["assignment_details"] = details_df.copy()
                if saved_assignment_selection_mode == SCAN_SELECTION_REPRESENTATIVE:
                    merged_report = _merge_section_reports(
                        previous_report,
                        retry_report,
                        "assignment_details",
                    )
                else:
                    merged_report = _merge_student_reports(
                        previous_report,
                        retry_report,
                        "assignment_details",
                    )
                if "يوجد واجبات" in merged_report.columns:
                    merged_report["نتيجة الطالب"] = merged_report["يوجد واجبات"].map(
                        {"نعم": "تحتاج متابعة", "لا": "لا يوجد تسليم مطلوب"}
                    ).fillna("لم يكتمل الفحص")
                merged_details = getattr(merged_report, "attrs", {}).get(
                    "assignment_details",
                    pd.DataFrame(),
                )
                merged_report.attrs["assignment_details"] = merged_details
                st.session_state.assignment_report = merged_report
                st.session_state.assignment_details = merged_details
                st.session_state.assignment_report_at = datetime.now().isoformat(timespec="seconds")
                st.success("اكتملت إعادة الفحص؛ حُفظت النتائج الجديدة مع إبقاء نتائج الشعب الأخرى.")
                st.rerun()

        visible_details = result_details.copy()
        if assignment_summary.empty:
            if assignment_result_scope == "تحتاج إضافة تسليم فقط":
                render_empty_state(
                    "لا توجد واجبات تحتاج إضافة تسليم",
                    "لم يظهر ضمن النطاق المحدد أي واجب مفتوح لم يبدأ الطالب تسليمه.",
                )
            else:
                from comprehensive_view import render_detail_table as _rdt_assign
                from comprehensive_view import render_assignment_result_card as _rarc
                _assign_view_mode = st.radio(
                    "طريقة عرض نتائج الواجبات:",
                    ["بطاقات", "جدول بيانات"],
                    horizontal=True,
                    key="assign_fallback_view_mode",
                )
                if _assign_view_mode == "بطاقات":
                    cards_html = [_rarc(row, i + 1) for i, (_, row) in enumerate(report_df.iterrows())]
                    st.markdown("".join(cards_html), unsafe_allow_html=True)
                else:
                    tbl = _rdt_assign(report_df, [
                        "اسم الطالب", "الشعبة", "الرقم الجامعي", "رقم الهوية",
                        "حالة الدخول", "حالة الفحص", "نتيجة الطالب", "يوجد واجبات", "زمن الفحص (ثانية)"
                    ])
                    if tbl:
                        st.markdown(tbl, unsafe_allow_html=True)
                    else:
                        show_table(report_df, 360)
        else:
            result_days = [day for day in STANDARD_DAYS if day in set(assignment_summary["اليوم"])]
            result_days.extend(
                day for day in sort_labels(assignment_summary["اليوم"].unique())
                if day and day not in result_days
            )
            result_day = st.selectbox(
                "يوم عرض النتائج",
                ["الكل"] + result_days,
                key="assignment_result_day",
            )
            visible_summary = assignment_summary
            visible_details = result_details
            if result_day != "الكل":
                visible_summary = assignment_summary[assignment_summary["اليوم"] == result_day]
                if "اليوم" in result_details.columns:
                    visible_details = result_details[result_details["اليوم"] == result_day]
            # جمع قيم حالة الواجب من العمودين معاً (حالة الفحص + حالة الواجب)
            _status_vals = set()
            for _sc in ("حالة الفحص", "حالة الواجب", "حالة التسليم"):
                if not visible_details.empty and _sc in visible_details.columns:
                    _status_vals.update(visible_details[_sc].map(clean_value).dropna().unique())
            _status_vals.discard("")
            assignment_status_options = sort_labels(list(_status_vals))
            if st.session_state.get("assignment_result_scope_previous") != assignment_result_scope:
                st.session_state.assignment_result_statuses = assignment_status_options
                st.session_state.assignment_result_scope_previous = assignment_result_scope
            else:
                st.session_state.assignment_result_statuses = [
                    status
                    for status in st.session_state.get(
                        "assignment_result_statuses", assignment_status_options
                    )
                    if status in assignment_status_options
                ]
            selected_assignment_statuses = st.multiselect(
                "تصفية حالة الواجب",
                assignment_status_options,
                key="assignment_result_statuses",
            )
            if assignment_status_options and selected_assignment_statuses:
                _mask = pd.Series(False, index=visible_details.index)
                for _sc in ("حالة الفحص", "حالة الواجب", "حالة التسليم"):
                    if _sc in visible_details.columns:
                        _mask |= visible_details[_sc].map(clean_value).isin(selected_assignment_statuses)
                visible_details = visible_details[_mask]
            with st.container(border=True):
                st.markdown("""
                <div class="luxury-section-header">
                    <span class="lsh-icon mat-icon">calendar_today</span>
                    <span class="lsh-title">ملخص اليوم والطالب</span>
                    <span class="lsh-badge">ملخص</span>
                </div>
                """, unsafe_allow_html=True)
                from comprehensive_view import render_detail_table as _rdt_sum
                sum_tbl = _rdt_sum(visible_summary, list(visible_summary.columns))
                if sum_tbl:
                    st.markdown(sum_tbl, unsafe_allow_html=True)
                else:
                    show_table(visible_summary, 320)
            with st.container(border=True):
                st.markdown("""
                <div class="luxury-section-header">
                    <span class="lsh-icon mat-icon">assignment</span>
                    <span class="lsh-title">تفاصيل الواجبات</span>
                    <span class="lsh-badge">تفاصيل كاملة</span>
                </div>
                """, unsafe_allow_html=True)
                st.caption(
                    "مصدر الحالة يوضح إن كانت حالة التسليم مفحوصة أو مستنتجة. زر المرفق يفتحه في بروفايل الطالب المسجّل، "
                    "ويبدأ التنزيل تلقائيًا عندما تسمح المنصة بذلك."
                )
                show_cols = [
                    col for col in (
                        "اليوم",
                        "الشعبة",
                        "اسم الطالب",
                        "اسم المادة",
                        "اسم الواجب",
                        "حالة الواجب",
                        "شارة الواجب",
                        "حالة الفحص",
                        "مصدر الحالة",
                        "حالة التسليم",
                        "الزمن المتبقي",
                        "تاريخ الاستحقاق",
                        "تاريخ الفتح",
                        "قابل للتسليم",
                        "سبب الاستبعاد",
                    ) if col in visible_details.columns
                ]
                from comprehensive_view import render_detail_table as _rdt_det
                det_tbl = _rdt_det(visible_details, show_cols if show_cols else list(visible_details.columns))
                if det_tbl:
                    st.markdown(det_tbl, unsafe_allow_html=True)
                else:
                    show_table(visible_details[show_cols] if show_cols else visible_details, 420)
                if not visible_details.empty and "رابط التحميل" in visible_details.columns:
                    for row_index, assignment_row in visible_details.iterrows():
                        attachments = assignment_attachment_items(
                            assignment_row.get("رابط التحميل", "")
                        )
                        if not attachments:
                            continue
                        student_id = clean_value(assignment_row.get("الرقم الجامعي", ""))
                        student_name = clean_value(assignment_row.get("اسم الطالب", ""))
                        assignment_name = clean_value(assignment_row.get("اسم الواجب", "مرفق"))
                        st.markdown(
                            f"**{clean_value(assignment_row.get('الشعبة', ''))} · "
                            f"{assignment_name} · {student_name}**"
                        )
                        for attachment_index, (attachment_name, attachment_url) in enumerate(attachments):
                            label_col, action_col = st.columns([3, 1], gap="small")
                            with label_col:
                                st.caption(attachment_name)
                            with action_col:
                                attachment_key = (
                                    f"assignment_attachment_{row_index}_{student_id}_{attachment_index}"
                                )
                                if st.button(
                                    "فتح المرفق في البروفايل",
                                    key=attachment_key,
                                    disabled=not student_id or spawn_attachment_process is None,
                                ):
                                    try:
                                        status = spawn_attachment_process(
                                            academic_id=student_id,
                                            attachment_url=attachment_url,
                                        )
                                        if status == "busy":
                                            st.warning("يجري فتح بروفايل الطالب؛ انتظر قليلًا ثم أعد المحاولة.")
                                        elif status == "profile_busy":
                                            st.warning(
                                                "بروفايل الطالب مفتوح لكن تعذّر الاتصال بنافذته؛ لم تُفتح نسخة أخرى."
                                            )
                                        elif status == "invalid":
                                            st.error("بيانات الطالب أو رابط المرفق غير مكتملة.")
                                        elif status == "attached":
                                            st.success(f"فُتح المرفق في تبويب جديد ببروفايل {student_name}.")
                                        else:
                                            st.success(
                                                f"فُتح المرفق في Chrome الخاص بـ {student_name}؛ "
                                                "تحقق من التنزيلات إذا لم يظهر الملف مباشرة."
                                            )
                                        push_op(
                                            "فتح مرفق واجب",
                                            f"{student_name} · شعبة {clean_value(assignment_row.get('الشعبة', ''))} · {attachment_name}",
                                        )
                                    except Exception as exc:
                                        st.error(f"تعذر فتح المرفق: {exc}")

        download_groups = build_assignment_download_groups(visible_details)
        if download_groups:
            with st.container(border=True):
                st.markdown("#### تنزيل وتنظيم الواجبات")
                st.caption(
                    "نزّل كل مرفق مرة واحدة من حساب ممثل الشعبة، ثم يحفظ النظام نسخة مشتركة ونسخة مستقلة لكل طالب "
                    "داخل مجلد «الحل». الملفات الموجودة لا تُستبدل."
                )
                group_labels = {group["key"]: group["label"] for group in download_groups}
                allowed_download_keys = set(group_labels)
                st.session_state.assignment_download_selection = [
                    key
                    for key in st.session_state.get("assignment_download_selection", [])
                    if key in allowed_download_keys
                ]
                selected_download_keys = st.multiselect(
                    "حدد الواجبات التي تريد تنزيلها",
                    options=list(group_labels),
                    format_func=group_labels.__getitem__,
                    key="assignment_download_selection",
                    placeholder="ابحث وحدد واجبًا أو أكثر",
                )
                package_roster = st.session_state.get("assignment_package_students")
                representatives = st.session_state.get("assignment_representatives")
                if not isinstance(package_roster, pd.DataFrame):
                    package_roster = pd.DataFrame()
                if not isinstance(representatives, pd.DataFrame):
                    representatives = pd.DataFrame()

                download_confirm = st.checkbox(
                    "أؤكد أن لدي صلاحية تنزيل هذه المرفقات وحفظ نسخها لطلاب الشعب المحددة.",
                    key="confirm_assignment_download",
                )
                start_download = st.button(
                    "تنزيل وتنظيم الواجبات المحددة",
                    type="primary",
                    disabled=(
                        not selected_download_keys
                        or not download_confirm
                        or package_roster.empty
                        or representatives.empty
                    ),
                    key="start_assignment_download",
                )
                failed_downloads = st.session_state.get("assignment_download_failures", {})
                retryable_download_keys = [
                    group["key"]
                    for group in download_groups
                    if failed_downloads.get(group["key"])
                ]
                retry_download = st.button(
                    f"إعادة محاولة المرفقات المتعثرة فقط ({len(retryable_download_keys)})",
                    disabled=(
                        not retryable_download_keys
                        or not download_confirm
                        or package_roster.empty
                        or representatives.empty
                    ),
                    key="retry_failed_assignment_downloads",
                    help="يعيد تنزيل الروابط التي فشلت فقط، ويتجاوز المرفقات التي نجحت سابقًا.",
                )
                retry_only = bool(retry_download)
                if retry_only:
                    selected_download_keys = retryable_download_keys
                start_download = start_download or retry_download
                if start_download:
                    selected_groups = [
                        group
                        for group in download_groups
                        if group["key"] in selected_download_keys
                    ]
                    download_progress = st.progress(0)
                    download_status = st.empty()
                    download_results: list[dict] = []
                    with st.spinner("جاري تنزيل ملفات الواجبات وتجهيز نسخ الطلاب..."):
                        for index, group in enumerate(selected_groups, start=1):
                            section_students = package_roster[
                                package_roster["الشعبة"].map(clean_value)
                                == group["section"]
                            ].reset_index(drop=True)
                            ready_students = representatives[
                                representatives["الشعبة"].map(clean_value)
                                == group["section"]
                            ]
                            representative_matches = ready_students[
                                ready_students.apply(
                                    lambda row: student_academic_id(row)
                                    == group["representative_id"],
                                    axis=1,
                                )
                            ]
                            representative = (
                                representative_matches.iloc[0]
                                if not representative_matches.empty
                                else (ready_students.iloc[0] if not ready_students.empty else None)
                            )
                            if representative is None and group["has_attachments"]:
                                st.session_state.assignment_download_failures[group["key"]] = [
                                    url for _, url in group["attachments"]
                                ]
                                download_results.append(
                                    {
                                        "الواجب": group["label"],
                                        "النتيجة": "تعذر التنزيل: لا يوجد ممثل لديه بيانات دخول",
                                    }
                                )
                                download_progress.progress(index / len(selected_groups))
                                continue

                            classmates = [
                                {
                                    "name": student_display_name(row),
                                    "academic_id": student_academic_id(row),
                                }
                                for _, row in section_students.iterrows()
                            ]
                            attachments_to_download = group["attachments"]
                            if retry_only:
                                failed_urls = set(
                                    st.session_state.assignment_download_failures.get(
                                        group["key"], []
                                    )
                                )
                                attachments_to_download = [
                                    item for item in attachments_to_download if item[1] in failed_urls
                                ]
                            try:
                                result = download_assignment_package(
                                    representative,
                                    attachments_to_download,
                                    ASSIGNMENT_DOWNLOAD_ROOT,
                                    group["section"],
                                    group["subject"],
                                    group["assignment"],
                                    classmates,
                                )
                                saved_count = len(result["shared_files"])
                                copied_count = len(result["copied_files"])
                                result_row = {
                                    "الواجب": group["label"],
                                    "الملفات المشتركة": saved_count,
                                    "نسخ الطلاب": copied_count,
                                    "المجلد": str(result["package_root"]),
                                    "الأخطاء": " · ".join(result["failures"]),
                                }
                                download_results.append(result_row)
                                if result["failures"]:
                                    if any("جلسة التنزيل" in failure for failure in result["failures"]):
                                        remaining_failed_urls = [url for _, url in attachments_to_download]
                                    else:
                                        remaining_failed_urls = [
                                            url
                                            for label, url in attachments_to_download
                                            if any(
                                                failure.startswith(f"{label}:")
                                                for failure in result["failures"]
                                            )
                                        ]
                                    st.session_state.assignment_download_failures[group["key"]] = remaining_failed_urls
                                    st.warning(
                                        f"{group['label']}: نُزّل {saved_count} مرفق، "
                                        f"وتعذر تنزيل {len(result['failures'])}. "
                                        + " · ".join(result["failures"])
                                    )
                                elif saved_count:
                                    st.session_state.assignment_download_failures.pop(group["key"], None)
                                    st.success(
                                        f"{group['label']}: نُزّل {saved_count} مرفق، "
                                        f"وجُهّزت {copied_count} نسخة طالب."
                                    )
                                else:
                                    if not attachments_to_download:
                                        st.session_state.assignment_download_failures.pop(group["key"], None)
                                    if group["has_attachments"]:
                                        st.error(f"{group['label']}: لم يتم تنزيل أي مرفق.")
                                    else:
                                        st.info(
                                            f"{group['label']}: لا يوجد رابط مرفق في نتيجة الفحص؛ "
                                            "جُهزت مجلدات الطلاب ومجلد الحل فقط."
                                        )
                            except Exception as exc:
                                st.session_state.assignment_download_failures[group["key"]] = [
                                    url for _, url in attachments_to_download
                                ]
                                download_results.append(
                                    {
                                        "الواجب": group["label"],
                                        "النتيجة": f"تعذر التنزيل: {exc}",
                                    }
                                )
                                st.error(f"تعذر تنظيم {group['label']}: {exc}")
                            download_progress.progress(index / len(selected_groups))
                            download_status.info(
                                f"اكتملت معالجة {index} من {len(selected_groups)} واجبًا."
                            )
                    if download_results:
                        show_table(pd.DataFrame(download_results), 320)
                        push_op(
                            "تنزيل واجبات",
                            f"{len(selected_groups)} واجب · {ASSIGNMENT_DOWNLOAD_ROOT}",
                        )

    # طلاب الشعب التي لديها واجب + زر تسليم
    day_students_saved = st.session_state.get("assignment_day_students")
    if not isinstance(day_students_saved, pd.DataFrame):
        day_students_saved = pd.DataFrame()
    # استخدم عمود 'قابل للتسليم' إذا وُجد، وإلا ارجع إلى الفلتر القديم
    if not details_df.empty and "قابل للتسليم" in details_df.columns:
        actionable_details = details_df[
            details_df["قابل للتسليم"].map(clean_value) == "نعم"
        ]
    elif not details_df.empty:
        actionable_details = details_df[
            details_df.get("حالة الفحص", pd.Series(index=details_df.index, dtype=str)).map(clean_value).str.startswith(
                ("غير مسلّم", "مسودة", "معلق", "يحتاج تسليم", "واجب معلق")
            )
        ]
    else:
        actionable_details = details_df
    if (
        not found_df.empty
        and isinstance(day_students_saved, pd.DataFrame)
        and not day_students_saved.empty
        and "الشعبة" in day_students_saved.columns
    ):
        with st.container(border=True):
            st.markdown("#### تسليم للطلاب")
            st.caption(
                "كل طالب يظهر مرة واحدة، وداخله واجباته فقط مع زر تسليم بجانب كل واجب. اضغط مرة واحدة لكل واجب."
            )
            # ── فلتر الواجبات الاحترافي ──
            _badge_filter_opts = ["كل الواجبات 📋", "يحتاج تسليم فقط ⚡", "مسلّمة ✅", "منتهية 🔒", "لم تفتح بعد ⏳"]
            _assign_badge_filter = st.segmented_control(
                "فلترة الواجبات حسب الحالة",
                _badge_filter_opts,
                default="كل الواجبات 📋",
                key="assign_badge_filter",
                width="stretch",
            )
            # تحديد مجموعة الواجبات المرئية بناءً على الفلتر
            _badge_map = {
                "يحتاج تسليم فقط ⚡": "needs_submission",
                "مسلّمة ✅": "submitted",
                "منتهية 🔒": "closed",
                "لم تفتح بعد ⏳": "scheduled",
            }
            _filtered_details = details_df.copy() if not details_df.empty else details_df
            if _assign_badge_filter != "كل الواجبات 📋" and not details_df.empty:
                _target_badge = _badge_map.get(_assign_badge_filter, "")
                if "شارة الواجب" in details_df.columns and _target_badge:
                    _badge_col_vals = details_df["شارة الواجب"].map(clean_value)
                    if _target_badge == "needs_submission":
                        _filtered_details = details_df[
                            _badge_col_vals.str.contains("يحتاج|تسليم|⚡", regex=True, na=False) |
                            (details_df.get("قابل للتسليم", pd.Series(dtype=str)).map(clean_value) == "نعم")
                        ]
                    elif _target_badge == "submitted":
                        _filtered_details = details_df[
                            _badge_col_vals.str.contains("مسلّم|تم التسليم|✅", regex=True, na=False)
                        ]
                    elif _target_badge == "closed":
                        _filtered_details = details_df[
                            _badge_col_vals.str.contains("منتهية|انتهى|🔒", regex=True, na=False)
                        ]
                    elif _target_badge == "scheduled":
                        _filtered_details = details_df[
                            _badge_col_vals.str.contains("لم تفتح|ستفتح|⏳", regex=True, na=False)
                        ]
            # إعادة بناء actionable_details من الفلتر المختار
            if _assign_badge_filter == "كل الواجبات 📋":
                _display_details = actionable_details  # الافتراضي: تحتاج تسليم فقط
            else:
                _display_details = _filtered_details

            if spawn_submit_process is None:
                st.error("دالة تسليم الواجب غير متاحة — أعد تشغيل اللوحة.")
            else:
                all_found_sections = (
                    sort_labels(found_df["الشعبة"].unique())
                    if "الشعبة" in found_df.columns
                    else []
                )
                submission_mode = st.segmented_control(
                    "نطاق الشعب لأزرار التسليم",
                    ["كل الشعب", "اختيار شعب"],
                    default="كل الشعب",
                    key="assignment_submit_mode",
                    width="stretch",
                )
                found_sections = all_found_sections
                if submission_mode == "اختيار شعب":
                    if "assignment_submit_sections" not in st.session_state:
                        previous_submission_section = st.session_state.get(
                            "assignment_submit_section", ""
                        )
                        st.session_state.assignment_submit_sections = (
                            [previous_submission_section]
                            if previous_submission_section in all_found_sections
                            else []
                        )
                    st.session_state.assignment_submit_sections = [
                        value
                        for value in st.session_state.assignment_submit_sections
                        if value in all_found_sections
                    ]
                    found_sections = st.multiselect(
                        "حدد شعبة واحدة أو أكثر لعرض أزرار التسليم",
                        all_found_sections,
                        key="assignment_submit_sections",
                        placeholder="ابحث واختر الشعب",
                    )
                if not found_sections:
                    st.info("اختر شعبة واحدة على الأقل لعرض طلابها وواجباتها.")
                for sec in found_sections:
                    sec_students = day_students_saved[
                        day_students_saved["الشعبة"].map(clean_value) == clean_value(sec)
                    ].reset_index(drop=True)
                    # واجبات هذه الشعبة من التفاصيل أو من صف التقرير
                    sec_assignments: list[dict] = []
                    _src_details = _display_details if "_display_details" in dir() else actionable_details
                    if isinstance(_src_details, pd.DataFrame) and not _src_details.empty and "الشعبة" in _src_details.columns:
                        for _, arow in _src_details[
                            _src_details["الشعبة"].map(clean_value) == clean_value(sec)
                        ].iterrows():
                            url = clean_value(arow.get("رابط الواجب", ""))
                            if not url:
                                continue
                            # قد يكون عدة روابط مفصولة بسطر
                            for one_url in str(url).splitlines():
                                one_url = clean_value(one_url)
                                if not one_url:
                                    continue
                                # جلب بيانات الشارة والحالة
                                _badge_txt = clean_value(arow.get("شارة الواجب", ""))
                                _badge_typ = ""
                                if "يحتاج" in _badge_txt or "⚡" in _badge_txt:
                                    _badge_typ = "needs_submission"
                                elif "مسلّم" in _badge_txt or "✅" in _badge_txt:
                                    _badge_typ = "submitted"
                                elif "منتهية" in _badge_txt or "🔒" in _badge_txt:
                                    _badge_typ = "closed"
                                elif "ستفتح" in _badge_txt or "⏳" in _badge_txt:
                                    _badge_typ = "scheduled"
                                _can_sub = clean_value(arow.get("قابل للتسليم", "")) == "نعم"
                                sec_assignments.append(
                                    {
                                        "اسم الواجب": clean_value(arow.get("اسم الواجب", "")) or "واجب",
                                        "اسم المادة": clean_value(arow.get("اسم المادة", "")),
                                        "رابط الواجب": one_url,
                                        "شارة الواجب": _badge_txt,
                                        "badge_type": _badge_typ,
                                        "قابل للتسليم": _can_sub,
                                        "الزمن المتبقي": clean_value(arow.get("الزمن المتبقي", "")),
                                    }
                                )
                    if not sec_assignments and "رابط الواجب" in found_df.columns:
                        rep_rows = found_df[found_df["الشعبة"].map(clean_value) == clean_value(sec)]
                        for _, rrow in rep_rows.iterrows():
                            for one_url in str(rrow.get("رابط الواجب", "") or "").splitlines():
                                one_url = clean_value(one_url)
                                if one_url:
                                    sec_assignments.append(
                                        {
                                            "اسم الواجب": clean_value(rrow.get("اسم الواجب", "")) or "واجب",
                                            "اسم المادة": clean_value(rrow.get("اسم المادة", "")),
                                            "رابط الواجب": one_url,
                                        }
                                    )
                    # إزالة تكرار الروابط
                    seen_urls: set[str] = set()
                    unique_assigns: list[dict] = []
                    for item in sec_assignments:
                        u = item["رابط الواجب"]
                        if u in seen_urls:
                            continue
                        seen_urls.add(u)
                        unique_assigns.append(item)
                    sec_assignments = unique_assigns

                    st.markdown(
                        f"**شعبة {sec}** — {len(sec_students)} طالب · "
                        f"<span style='color:#0f766e'>{len(sec_assignments)} يحتاج تسليم</span>",
                        unsafe_allow_html=True,
                    )
                    if not sec_assignments:
                        st.info("لا يوجد واجب يحتاج تسليماً لهذه الشعبة حالياً.")
                        continue
                    if sec_students.empty:
                        st.warning("لا يوجد طلاب لهذه الشعبة في نطاق اليوم/الفترة.")
                        continue

                    for s_idx, srow in sec_students.iterrows():
                        s_name = student_display_name(srow)
                        s_id = student_academic_id(srow)
                        with st.container(border=True):
                            st.markdown(f"**{s_name}**")
                            st.caption(f"شعبة {sec} · {s_id}")
                            for a_idx, assign in enumerate(sec_assignments):
                                a_title = assign["اسم الواجب"]
                                a_course = assign.get("اسم المادة", "")
                                a_url = assign["رابط الواجب"]
                                a_badge = assign.get("شارة الواجب", "")
                                a_badge_type = assign.get("badge_type", "")
                                a_can_sub = assign.get("قابل للتسليم", False)
                                a_time_rem = assign.get("الزمن المتبقي", "")
                                # تحديد لون الشارة
                                _badge_colors = {
                                    "needs_submission": ("#065f46", "#d1fae5", "⚡"),
                                    "submitted": ("#3730a3", "#e0e7ff", "✅"),
                                    "closed": ("#991b1b", "#fee2e2", "🔒"),
                                    "scheduled": ("#92400e", "#fef3c7", "⏳"),
                                }
                                _bc = _badge_colors.get(a_badge_type, ("#374151", "#f3f4f6", "📋"))
                                _badge_html = (
                                    f"<span style='background:{_bc[1]};color:{_bc[0]};"
                                    f"padding:2px 8px;border-radius:12px;font-size:0.78rem;"
                                    f"font-weight:600;white-space:nowrap'>{_bc[2]} {a_badge or 'غير محدد'}</span>"
                                ) if a_badge else ""
                                left_col, mid, right = st.columns([0.1, 3.0, 1.4], gap="small")
                                with mid:
                                    st.markdown(f"**{a_title}**")
                                    if a_badge_html := _badge_html:
                                        st.markdown(a_badge_html, unsafe_allow_html=True)
                                    if a_time_rem:
                                        st.caption(f"⏱ {a_time_rem}")
                                    st.caption(a_course or "—")
                                with right:
                                    btn_key = f"assign_submit_{sec}_{s_id}_{a_idx}_{s_idx}"
                                    _btn_type = "primary" if a_can_sub else "secondary"
                                    if st.button(
                                        "تسليم الواجب",
                                        type=_btn_type,
                                        key=btn_key,
                                        disabled=not s_id or not a_url or spawn_submit_process is None,
                                    ):
                                        try:
                                            status = spawn_submit_process(academic_id=s_id, assignment_url=a_url)
                                            if status == "busy":
                                                st.warning(
                                                    f"طلب فتح متصفح {s_name} قيد التنفيذ. يمكنك الضغط على «تسليم الواجب» مجدداً بعد اكتمال فتحه."
                                                )
                                            elif status == "profile_busy":
                                                st.warning(
                                                    f"بروفايل {s_name} مفتوح لكن تعذّر الاتصال به. "
                                                    "أغلق نافذته ثم أعد الضغط؛ لن يفتح النظام نسخة متعارضة."
                                                )
                                            elif status == "invalid":
                                                st.error("بيانات التسليم غير مكتملة.")
                                            elif status == "attached":
                                                st.success(
                                                    f"تم إرسال طلب فتح الواجب في متصفح {s_name} المفتوح."
                                                )
                                                if ACTIVITY_LAUNCH_LOG:
                                                    st.caption(str(ACTIVITY_LAUNCH_LOG))
                                                push_op("تسليم واجب", f"{s_name} · شعبة {sec} · {a_title}")
                                            else:
                                                st.success(
                                                    f"تم إرسال طلب فتح الواجب في بروفايل {s_name}؛ "
                                                    "إذا لم تظهر النافذة، راجع سجل تشغيل المتصفح."
                                                )
                                                if ACTIVITY_LAUNCH_LOG:
                                                    st.caption(str(ACTIVITY_LAUNCH_LOG))
                                                push_op("تسليم واجب", f"{s_name} · شعبة {sec} · {a_title}")
                                        except Exception as exc:
                                            st.error(f"تعذر فتح التسليم: {exc}")

    if not report_df.empty:
        with st.container(border=True):
            st.markdown("""
            <div class="luxury-section-header">
                <span class="lsh-icon mat-icon">bar_chart</span>
                <span class="lsh-title">تقرير الحسابات المفحوصة</span>
                <span class="lsh-badge">سجل كامل</span>
            </div>
            """, unsafe_allow_html=True)
            from comprehensive_view import render_detail_table as _rdt_assign_full
            _afull_tbl = _rdt_assign_full(report_df, list(report_df.columns))
            if _afull_tbl:
                st.markdown(_afull_tbl, unsafe_allow_html=True)
            else:
                show_table(report_df, 420)
            export_df = report_df.copy()
            if not details_df.empty:
                export_df.attrs["assignment_details"] = details_df
            if not assignment_coverage.empty:
                export_df.attrs["student_coverage"] = assignment_coverage
            st.download_button(
                "تنزيل تقرير الواجبات (Excel)",
                data=dataframe_to_excel_bytes(export_df, "تقرير الواجبات"),
                file_name="تقرير_واجبات.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
            )

def page_quizzes(students_df: pd.DataFrame) -> None:
    render_section(
        "نطاق فحص الاختبارات",
        "اختر نطاق الاختبارات وطريقة فحص الطلاب. الفحص لا يبدأ محاولة ولا يرسل إجابة.",
    )
    with st.container(border=True):
        major, section, period, query = render_scope_filters(students_df)
        quiz_roster = apply_student_scope(students_df, major, section, period, query)
        scoped = login_ready(quiz_roster)
        quiz_selection_mode = st.segmented_control(
            "طريقة اختيار الطلاب للفحص",
            SCAN_SELECTION_MODES,
            default=SCAN_SELECTION_REPRESENTATIVE,
            key="quiz_scan_selection_mode",
            width="stretch",
        )
        st.caption(
            "خيار «جميع الطلاب» يسجل الدخول ويفحص كل حساب تتوفر بيانات دخوله. "
            "خيار «الأول والأخير» يفحص عينة فقط، وقد يستنتج حالة بقية الشعبة."
        )
        representatives = select_students_for_scan(scoped, quiz_selection_mode)
        quiz_check_students = (
            scoped.copy()
            if quiz_selection_mode != SCAN_SELECTION_REPRESENTATIVE
            else representatives.copy()
        )
        st.info(
            f"في النطاق {len(quiz_roster)} طالبًا، تتوفر بيانات دخول لـ {len(scoped)}، "
            f"وسيُفحص وفق خيار «{quiz_selection_mode}»."
        )
        if len(quiz_roster) > len(scoped):
            st.warning(
                f"لن يُفحص {len(quiz_roster) - len(scoped)} طالبًا لعدم اكتمال بيانات الدخول."
            )
        scope_label = section_scope_label(section)
        quiz_day_options = ["كل الأيام"] + list(STANDARD_DAYS) + ["الجمعة", "السبت", "غير محدد اليوم"]
        if st.session_state.get("quiz_scan_day") not in quiz_day_options:
            st.session_state.quiz_scan_day = "كل الأيام"
        selected_quiz_day = st.selectbox(
            "يوم فحص الاختبارات",
            quiz_day_options,
            key="quiz_scan_day",
        )
        selected_quiz_result_scope = st.segmented_control(
            "الاختبارات التي تريد عرضها في نتيجة الفحص",
            [
                "المتاحة الآن ولديها محاولة",
                "تنتهي في تاريخ محدد ولديها محاولة",
                "كل الحالات",
            ],
            default="المتاحة الآن ولديها محاولة",
            key="quiz_scan_result_scope",
            width="stretch",
        )
        quiz_closing_date = None
        if selected_quiz_result_scope == "تنتهي في تاريخ محدد ولديها محاولة":
            quiz_closing_date = st.date_input(
                "تاريخ إغلاق الاختبار",
                value=date.today(),
                key="quiz_scan_closing_date",
                help="يطابق تاريخ الإغلاق فقط، مهما كان وقت الإغلاق خلال ذلك اليوم.",
            )
            st.caption(
                "سيعرض الاختبارات المفتوحة التي يظهر فيها زر بدء/استكمال المحاولة، "
                "وتاريخ إغلاقها يطابق التاريخ المختار. تُستبعد المحاولات المكتملة."
            )
        else:
            st.caption(
                "يفحص النظام الاختبارات الظاهرة في المقررات، ثم يعرض فقط ما يطابق النطاق المحدد."
            )
        if (
            selected_quiz_result_scope == "تنتهي في تاريخ محدد ولديها محاولة"
            and st.session_state.get("quiz_use_date_range", False)
        ):
            st.session_state.quiz_use_date_range = False
        use_quiz_date_range = st.checkbox(
            "تحديد نطاق زمني للاختبارات",
            disabled=selected_quiz_result_scope == "تنتهي في تاريخ محدد ولديها محاولة",
            key="quiz_use_date_range",
            help="يُطبّق النطاق على تاريخ فتح الاختبار، أو تاريخ إغلاقه إذا لم يظهر وقت الفتح.",
        )
        quiz_start_date = None
        quiz_end_date = None
        apply_quiz_date_range = (
            use_quiz_date_range
            and selected_quiz_result_scope != "تنتهي في تاريخ محدد ولديها محاولة"
        )
        if apply_quiz_date_range:
            date_start_col, date_end_col = st.columns(2, gap="medium")
            with date_start_col:
                quiz_start_date = st.date_input(
                    "من تاريخ",
                    value=date.today(),
                    key="quiz_date_start",
                )
            with date_end_col:
                quiz_end_date = st.date_input(
                    "إلى تاريخ",
                    value=date.today(),
                    key="quiz_date_end",
                )
            if quiz_end_date < quiz_start_date:
                st.error("تاريخ نهاية النطاق يجب أن يكون مساويًا لتاريخ البداية أو بعده.")
        st.markdown(
            f"""
            <div class="callout">
                {scope_label} · {len(representatives)} ممثل شعبة.
                <br/>النتائج تخص حساب الممثل فقط ولا تُعمّم على بقية الطلاب. الفحص للقراءة فقط ولا يبدأ محاولة.
            </div>
            """,
            unsafe_allow_html=True,
        )
        render_section(
            "حسابات الفحص",
            f"سيُفحص {len(representatives)} حساب وفق خيار «{quiz_selection_mode}».",
        )
        show_table(roster_frame(representatives), 300)
        confirm = st.checkbox(
            "أؤكد أن لدي صلاحية استخدام هذه الحسابات لفحص الاختبارات.",
            key="confirm_quizzes",
        )
        start_quiz_label = (
            f"فحص الاختبارات التي تنتهي في {quiz_closing_date}"
            if quiz_closing_date is not None
            else f"فحص اختبارات {selected_quiz_day}"
        )
        start_check = st.button(
            start_quiz_label,
            type="primary",
            disabled=(
                not confirm
                or representatives.empty
                or (
                    apply_quiz_date_range
                    and quiz_start_date is not None
                    and quiz_end_date is not None
                    and quiz_end_date < quiz_start_date
                )
            ),
            key="start_quiz_check",
        )
        if start_check:
            from comprehensive_view import LUXURY_CSS, render_live_hud_simple
            st.markdown(LUXURY_CSS, unsafe_allow_html=True)
            progress_bar = st.progress(0)
            hud_placeholder_q = st.empty()
            live_results: list[dict] = []
            _quiz_scan_start = time.time()

            def on_progress(current: int, total: int, result: dict) -> None:
                live_results.append(result)
                progress_bar.progress(current / total if total else 1.0)
                hud_html = render_live_hud_simple(
                    current=current,
                    total=total,
                    start_time=_quiz_scan_start,
                    recent_students=live_results,
                    hud_title="جاري فحص الاختبارات والكويزات",
                    badge_label=quiz_selection_mode,
                )
                if hasattr(hud_placeholder_q, "html"):
                    hud_placeholder_q.html(hud_html)
                else:
                    hud_placeholder_q.markdown(hud_html, unsafe_allow_html=True)

            options = QuizCheckOptions(
                headless=bool(st.session_state.get("run_headless", True)),
                max_students=None,
                target_day=(
                    "الكل"
                    if selected_quiz_day == "كل الأيام"
                    or selected_quiz_result_scope == "تنتهي في تاريخ محدد ولديها محاولة"
                    else selected_quiz_day
                ),
                start_date=quiz_start_date if apply_quiz_date_range else None,
                end_date=quiz_end_date if apply_quiz_date_range else None,
                require_available_attempt=(
                    selected_quiz_result_scope == "المتاحة الآن ولديها محاولة"
                ),
                closing_date=quiz_closing_date,
                student_selection_mode=quiz_selection_mode,
            )
            range_label = (
                f" · تاريخ الإغلاق {quiz_closing_date}"
                if quiz_closing_date is not None
                else (
                    f" · {quiz_start_date} إلى {quiz_end_date}"
                    if apply_quiz_date_range
                    else ""
                )
            )
            with st.spinner(
                f"جاري قراءة اختبارات {selected_quiz_day}{range_label} "
                f"وفق خيار {quiz_selection_mode} ضمن {len(quiz_check_students)} حساب. لن يبدأ أي اختبار."
            ):
                report = run_quiz_checks(quiz_check_students, options, on_progress)
            st.session_state.quiz_report = report
            st.session_state.quiz_report_at = datetime.now().isoformat(timespec="seconds")
            st.session_state.quiz_scan_representatives = quiz_check_students.copy()
            st.session_state.quiz_scan_roster = quiz_roster.copy()
            st.session_state.quiz_report_selection_mode = quiz_selection_mode
            st.session_state.quiz_scan_options = options
            details = getattr(report, "quiz_details_df", None)
            if details is None or (isinstance(details, pd.DataFrame) and details.empty):
                details = getattr(report, "attrs", {}).get("quiz_details_df", None)
            if details is None or (isinstance(details, pd.DataFrame) and details.empty):
                details = getattr(report, "attrs", {}).pop("quiz_details", None)
            if isinstance(details, list):
                details = pd.DataFrame(details)
            st.session_state.quiz_details = details.copy() if isinstance(details, pd.DataFrame) else pd.DataFrame()
            if isinstance(details, pd.DataFrame) and not details.empty:
                st.session_state.quiz_result_availability = sort_labels(
                    details["حالة الاختبار"].unique()
                )
                st.session_state.quiz_result_attempts = sort_labels(
                    details["حالة المحاولة"].unique()
                )
            else:
                st.session_state.quiz_result_availability = []
                st.session_state.quiz_result_attempts = []
            st.session_state.quiz_report_day = selected_quiz_day
            st.session_state.quiz_report_date_range = (
                (quiz_start_date, quiz_end_date) if use_quiz_date_range else None
            )
            st.session_state.quiz_report_scope = selected_quiz_result_scope
            st.session_state.quiz_report_closing_date = quiz_closing_date
            st.session_state.quiz_result_scope_previous = None
            st.session_state.quiz_students = scoped.copy()
            scanned_count = int(
                report.get("حالة الدخول", pd.Series(dtype=str)).map(clean_value).ne("لم يُفحص").sum()
            )
            push_op(
                "فحص الاختبارات",
                f"{scanned_count} حساب مفحوص / {quiz_selection_mode} / {selected_quiz_day}{range_label} / {scope_label}",
            )
            st.success(
                f"اكتمل فحص {scanned_count} حساب فعليًا وفق خيار "
                f"{quiz_selection_mode} · {selected_quiz_day}{range_label}."
            )

    quiz_report = st.session_state.get("quiz_report")
    quiz_details = st.session_state.get("quiz_details")
    if not isinstance(quiz_report, pd.DataFrame):
        quiz_report = pd.DataFrame()
    if not isinstance(quiz_details, pd.DataFrame) or quiz_details.empty:
        saved_details = getattr(quiz_report, "quiz_details_df", None)
        if saved_details is None or (isinstance(saved_details, pd.DataFrame) and saved_details.empty):
            saved_details = getattr(quiz_report, "attrs", {}).get("quiz_details_df", None)
        if saved_details is None or (isinstance(saved_details, pd.DataFrame) and saved_details.empty):
            saved_details = getattr(quiz_report, "attrs", {}).get("quiz_details", None)
        if isinstance(saved_details, list):
            saved_details = pd.DataFrame(saved_details)
        quiz_details = saved_details if isinstance(saved_details, pd.DataFrame) else pd.DataFrame()

    saved_quiz_selection_mode = st.session_state.get(
        "quiz_report_selection_mode",
        SCAN_SELECTION_REPRESENTATIVE,
    )
    saved_quiz_roster = st.session_state.get("quiz_scan_roster")
    quiz_coverage = (
        build_scan_coverage_report(
            saved_quiz_roster,
            quiz_report,
            saved_quiz_selection_mode,
        )
        if isinstance(saved_quiz_roster, pd.DataFrame)
        and saved_quiz_selection_mode != SCAN_SELECTION_REPRESENTATIVE
        else pd.DataFrame()
    )
    from comprehensive_view import LUXURY_CSS as _QUIZ_LUXURY_CSS
    st.markdown(_QUIZ_LUXURY_CSS, unsafe_allow_html=True)
    render_section(
        "نتيجة فحص الاختبارات",
        "النتيجة تميّز بين حالة الحساب المفحوصة والحالة المستنتجة من عينة الشعبة؛ "
        "الفحص لا يبدأ محاولة ولا يرسل إجابة.",
    )
    if not quiz_coverage.empty:
        with st.container(border=True):
            st.markdown("""
            <div class="luxury-section-header">
                <span class="lsh-icon mat-icon">group</span>
                <span class="lsh-title">حالة فحص الطلاب</span>
                <span class="lsh-badge">تفصيلي</span>
            </div>
            """, unsafe_allow_html=True)
            st.caption(
                "هذا الجدول يعرض جميع طلاب النطاق. «لم يُفحص» تعني أن النظام لم يفتح حساب الطالب "
                "ولا يملك نتيجة فردية عنه."
            )
            from comprehensive_view import render_detail_table as _rdt_qcov
            _qcov_tbl = _rdt_qcov(quiz_coverage, list(quiz_coverage.columns))
            if _qcov_tbl:
                st.markdown(_qcov_tbl, unsafe_allow_html=True)
            else:
                show_table(quiz_coverage, 420)
    if quiz_report.empty:
        render_empty_state("لا توجد نتيجة اختبارات بعد", "شغّل فحص الاختبارات من الأعلى.")
        return

    retry_mask = pd.Series(False, index=quiz_report.index)
    for column in ("حالة الدخول", "حالة الفحص"):
        if column in quiz_report.columns:
            retry_mask |= quiz_report[column].map(clean_value).str.contains(
                "فشل|تعذر|تعذّر|لم يكتمل|لم يتم الفحص|أُوقف",
                regex=True,
            )
    retry_sections = set(quiz_report.loc[retry_mask, "الشعبة"].map(clean_value)) if "الشعبة" in quiz_report else set()
    saved_quiz_representatives = st.session_state.get("quiz_scan_representatives")
    saved_quiz_options = st.session_state.get("quiz_scan_options")
    if isinstance(saved_quiz_representatives, pd.DataFrame) and retry_mask.any() and saved_quiz_options is not None:
        if saved_quiz_selection_mode == SCAN_SELECTION_REPRESENTATIVE:
            retry_quiz_rows = saved_quiz_representatives[
                saved_quiz_representatives["الشعبة"].map(clean_value).isin(retry_sections)
            ]
        else:
            retry_student_keys = {
                student_record_key(row)
                for _, row in quiz_report.loc[retry_mask].iterrows()
            }
            retry_quiz_rows = saved_quiz_representatives[
                saved_quiz_representatives.apply(
                    lambda row: student_record_key(row) in retry_student_keys,
                    axis=1,
                )
            ]
        if not retry_quiz_rows.empty and st.button(
            f"إعادة فحص حسابات الاختبارات المتعذرة فقط ({len(retry_quiz_rows)})",
            key="retry_failed_quizzes",
        ):
            with st.spinner("إعادة فحص الحسابات التي تعذر فحص اختباراتها..."):
                retry_options = replace(
                    saved_quiz_options,
                    student_selection_mode=SCAN_SELECTION_ALL,
                )
                retry_report = run_quiz_checks(retry_quiz_rows, retry_options)
            previous_report = quiz_report.copy()
            previous_report.attrs["quiz_details"] = quiz_details.copy()
            if saved_quiz_selection_mode == SCAN_SELECTION_REPRESENTATIVE:
                merged_report = _merge_section_reports(
                    previous_report,
                    retry_report,
                    "quiz_details",
                )
            else:
                merged_report = _merge_student_reports(
                    previous_report,
                    retry_report,
                    "quiz_details",
                )
            merged_details = getattr(merged_report, "attrs", {}).get(
                "quiz_details",
                pd.DataFrame(),
            )
            merged_report.attrs["quiz_details"] = merged_details
            st.session_state.quiz_report = merged_report
            st.session_state.quiz_details = merged_details
            st.session_state.quiz_report_at = datetime.now().isoformat(timespec="seconds")
            st.success("اكتملت إعادة الفحص؛ حُفظت النتائج الجديدة مع إبقاء نتائج الشعب الأخرى.")
            st.rerun()

    if "تعذر حل DNS" in set(quiz_report.get("حالة الدخول", [])):
        st.error("أُوقف الفحص قبل تسجيل الدخول: تعذر حل اسم خادم المنصة عبر DNS. أصلح DNS على الجهاز ثم أعد الفحص.")
    st.caption(
        f"آخر فحص: {_format_report_age(st.session_state.get('quiz_report_at'))}. "
        f"النطاق: {st.session_state.get('quiz_report_scope', 'غير محفوظ')} · "
        f"{st.session_state.get('quiz_report_day', 'كل الأيام')}. "
        f"طريقة الاختيار: {saved_quiz_selection_mode}."
    )
    st.caption(f"نطاق آخر فحص: {st.session_state.get('quiz_report_day', 'غير محدد')}")

    saved_range = st.session_state.get("quiz_report_date_range")
    if saved_range:
        st.caption(f"النطاق الزمني لآخر فحص: {saved_range[0]} إلى {saved_range[1]}")

    quiz_result_scope = st.session_state.get(
        "quiz_report_scope",
        "المتاحة الآن ولديها محاولة",
    )
    st.caption(f"نطاق النتائج المختار في آخر فحص: {quiz_result_scope}")
    saved_closing_date = st.session_state.get("quiz_report_closing_date")
    if saved_closing_date is not None:
        st.caption(f"تاريخ الإغلاق المحدد: {saved_closing_date}")
    visible_quiz_details = filter_quiz_details_by_scope(
        quiz_details,
        quiz_result_scope,
        saved_closing_date,
    )
    closing_time_filter = st.selectbox(
        "تصفية الاختبارات حسب موعد الإغلاق",
        ["كل المواعيد", "تغلق اليوم", "تغلق خلال 24 ساعة"],
        key="quiz_closing_time_filter",
    )
    if closing_time_filter != "كل المواعيد" and not visible_quiz_details.empty:
        visible_quiz_details = filter_quiz_details_by_closing_window(
            visible_quiz_details,
            "today" if closing_time_filter == "تغلق اليوم" else "24h",
        )
    if not quiz_details.empty:
        availability_options = [
            value
            for value in ("متاح", "قادم", "مغلق", "غير محدد", "تعذّر التحقق")
            if value in set(quiz_details["حالة الاختبار"].map(clean_value))
        ]
        attempt_options = sort_labels(quiz_details["حالة المحاولة"].unique())
        if quiz_result_scope == "المتاحة الآن ولديها محاولة":
            availability_options = ["متاح"] if "متاح" in availability_options else []
            attempt_options = [
                status
                for status in (
                    "لم تبدأ محاولة",
                    "محاولة غير مكتملة",
                )
                if status in attempt_options
            ]
        if st.session_state.get("quiz_result_scope_previous") != quiz_result_scope:
            st.session_state.quiz_result_availability = list(availability_options)
            st.session_state.quiz_result_attempts = list(attempt_options)
            st.session_state.quiz_result_scope_previous = quiz_result_scope
        else:
            st.session_state.quiz_result_availability = [
                status for status in st.session_state.get("quiz_result_availability", availability_options)
                if status in availability_options
            ]
            st.session_state.quiz_result_attempts = [
                status for status in st.session_state.get("quiz_result_attempts", attempt_options)
                if status in attempt_options
            ]
        filter_col_1, filter_col_2 = st.columns(2, gap="medium")
        with filter_col_1:
            selected_availability = st.multiselect(
                "حالة الاختبار",
                availability_options,
                key="quiz_result_availability",
            )
        with filter_col_2:
            selected_attempts = st.multiselect(
                "حالة المحاولة",
                attempt_options,
                key="quiz_result_attempts",
            )
        if selected_availability:
            visible_quiz_details = visible_quiz_details[
                visible_quiz_details["حالة الاختبار"].map(clean_value).isin(selected_availability)
            ]
        if selected_attempts:
            visible_quiz_details = visible_quiz_details[
                visible_quiz_details["حالة المحاولة"].map(clean_value).isin(selected_attempts)
            ]
        visible_quiz_details = visible_quiz_details.copy()
        st.caption(
            f"يعرض {len(visible_quiz_details)} من {len(quiz_details)} اختبار؛ "
            + (
                "النطاق يستبعد الاختبارات القادمة والمغلقة والمكتملة أو التي لا يظهر فيها زر محاولة."
                if quiz_result_scope == "المتاحة الآن ولديها محاولة"
                else (
                    "تمت المطابقة على تاريخ الإغلاق المحدد، مع استبعاد المحاولات المكتملة."
                    if quiz_result_scope == "تنتهي في تاريخ محدد ولديها محاولة"
                    else "«منتهي ولم تبدأ المحاولة» تعني أن الاختبار أُغلق ولم تظهر محاولة لهذا الحساب."
                )
            )
        )
    elif quiz_result_scope == "المتاحة الآن ولديها محاولة":
        st.info("لا توجد اختبارات متاحة الآن وتظهر لها محاولة قابلة للبدء أو الاستكمال.")

    available_count = (
        int((visible_quiz_details["حالة الاختبار"] == "متاح").sum())
        if "حالة الاختبار" in visible_quiz_details
        else 0
    )
    completed_count = (
        int((visible_quiz_details["حالة المحاولة"] == "محاولة مكتملة").sum())
        if "حالة المحاولة" in visible_quiz_details
        else 0
    )
    quiz_cols = st.columns(3, gap="medium")
    with quiz_cols[0]:
        scanned_count = int(
            quiz_report.get("حالة الدخول", pd.Series(dtype=str))
            .map(clean_value)
            .ne("لم يُفحص")
            .sum()
        )
        inferred_count = int(
            quiz_report.get("حالة الدخول", pd.Series(dtype=str))
            .map(clean_value)
            .eq("لم يُفحص")
            .sum()
        )
        render_kpi("الحسابات المفحوصة", scanned_count, f"{inferred_count} حالة مستنتجة")
    with quiz_cols[1]:
        render_kpi("الاختبارات الظاهرة", len(visible_quiz_details), "بعد الفلاتر")
    with quiz_cols[2]:
        render_kpi("محاولات مكتملة", completed_count, f"{available_count} اختبار متاح", "gold")

    quiz_summary = summarize_quiz_details(visible_quiz_details)
    if quiz_summary.empty:
        if quiz_details.empty:
            from comprehensive_view import render_quiz_result_card as _rqrc
            from comprehensive_view import render_detail_table as _rdt_qrep
            _quiz_view_mode = st.radio(
                "طريقة عرض نتائج الاختبارات:",
                ["بطاقات", "جدول بيانات"],
                horizontal=True,
                key="quiz_fallback_view_mode",
            )
            if _quiz_view_mode == "بطاقات":
                q_cards_html = [_rqrc(row, i + 1) for i, (_, row) in enumerate(quiz_report.iterrows())]
                st.markdown("".join(q_cards_html), unsafe_allow_html=True)
            else:
                q_tbl = _rdt_qrep(quiz_report, [
                    "اسم الطالب", "الشعبة", "الرقم الجامعي", "رقم الهوية",
                    "حالة الدخول", "حالة الفحص", "زمن الفحص (ثانية)"
                ])
                if q_tbl:
                    st.markdown(q_tbl, unsafe_allow_html=True)
                else:
                    show_table(quiz_report, 360)
        else:
            st.info(
                "لا توجد اختبارات متاحة الآن يظهر فيها زر المحاولة، أو لا توجد محاولات غير مكتملة."
                if quiz_result_scope == "المتاحة الآن ولديها محاولة"
                else (
                    f"لا توجد اختبارات مفتوحة غير مكتملة تنتهي بتاريخ {saved_closing_date}."
                    if quiz_result_scope == "تنتهي في تاريخ محدد ولديها محاولة"
                    else "لا توجد اختبارات تطابق نطاق التاريخ وحالات الاختبار والمحاولة المختارة."
                )
            )
    else:
        with st.container(border=True):
            st.markdown("""
            <div class="luxury-section-header">
                <span class="lsh-icon mat-icon">calendar_today</span>
                <span class="lsh-title">ملخص الاختبارات حسب اليوم والطالب</span>
                <span class="lsh-badge">ملخص</span>
            </div>
            """, unsafe_allow_html=True)
            from comprehensive_view import render_detail_table as _rdt_qsum
            _qsum_tbl = _rdt_qsum(quiz_summary, list(quiz_summary.columns))
            if _qsum_tbl:
                st.markdown(_qsum_tbl, unsafe_allow_html=True)
            else:
                show_table(quiz_summary, 320)
        with st.container(border=True):
            st.markdown("""
            <div class="luxury-section-header">
                <span class="lsh-icon mat-icon">target</span>
                <span class="lsh-title">تفاصيل الاختبارات</span>
                <span class="lsh-badge">تفاصيل كاملة</span>
            </div>
            """, unsafe_allow_html=True)
            quiz_columns = [
                col for col in (
                    "اليوم", "الشعبة", "اسم الطالب", "اسم المادة", "اسم الاختبار",
                    "حالة الاختبار", "حالة المحاولة", "حالة الطالب", "مفتوح", "يُغلق",
                    "إمكانية المحاولة", "الدرجة", "مصدر الحالة", "رابط الاختبار", "ملاحظة الفحص",
                ) if col in visible_quiz_details.columns
            ]
            from comprehensive_view import render_detail_table as _rdt_qdet
            _qdet_tbl = _rdt_qdet(visible_quiz_details, quiz_columns if quiz_columns else list(visible_quiz_details.columns))
            if _qdet_tbl:
                st.markdown(_qdet_tbl, unsafe_allow_html=True)
            else:
                show_table(visible_quiz_details[quiz_columns], 420)

    with st.container(border=True):
        st.markdown("""
        <div class="luxury-section-header">
            <span class="lsh-icon mat-icon">bar_chart</span>
            <span class="lsh-title">تقرير الاختبارات الكامل</span>
            <span class="lsh-badge">سجل الحسابات</span>
        </div>
        """, unsafe_allow_html=True)
        from comprehensive_view import render_detail_table as _rdt_qfull
        _qfull_tbl = _rdt_qfull(quiz_report, list(quiz_report.columns))
        if _qfull_tbl:
            st.markdown(_qfull_tbl, unsafe_allow_html=True)
        else:
            show_table(quiz_report, 360)
        export = quiz_report.copy()
        if not visible_quiz_details.empty:
            export.attrs["quiz_details"] = visible_quiz_details
        if not quiz_coverage.empty:
            export.attrs["student_coverage"] = quiz_coverage
        st.download_button(
            "تنزيل تقرير الاختبارات (Excel)",
            data=dataframe_to_excel_bytes(export, "تقرير الاختبارات"),
            file_name="تقرير_الاختبارات.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            type="primary",
        )

    quiz_students = st.session_state.get("quiz_students")
    if not isinstance(quiz_students, pd.DataFrame) or quiz_students.empty:
        quiz_students = scoped
    if not visible_quiz_details.empty and "رابط الاختبار" in visible_quiz_details.columns:
        with st.container(border=True):
            st.markdown("#### الطلاب والانتقال إلى الاختبار")
            st.caption("يفتح الزر صفحة الاختبار في بروفايل الطالب المشترك فوراً؛ لا يبدأ محاولة تلقائياً.")
            quiz_rows = visible_quiz_details.drop_duplicates(subset=["الشعبة", "رابط الاختبار"])
            for quiz_index, (_, quiz_row) in enumerate(quiz_rows.iterrows()):
                section_id = clean_value(quiz_row.get("الشعبة", ""))
                quiz_url = clean_value(quiz_row.get("رابط الاختبار", ""))
                if quiz_url and not quiz_url.startswith("http"):
                    quiz_url = urljoin(f"{LMS_ROOT_URL}/mod/quiz/", quiz_url)
                quiz_name = clean_value(quiz_row.get("اسم الاختبار", "اختبار"))
                course_name = clean_value(quiz_row.get("اسم المادة", ""))
                raw_open = clean_value(quiz_row.get("وقت الفتح", "")) or clean_value(quiz_row.get("مفتوح", ""))
                opens_at = raw_open if raw_open not in {"نعم", "لا"} else "غير متوفر"
                if not opens_at:
                    opens_at = "غير متوفر"
                closes_at = clean_value(quiz_row.get("وقت الإغلاق", "")) or clean_value(quiz_row.get("يُغلق", "")) or "غير متوفر"
                can_att = clean_value(quiz_row.get("إمكانية المحاولة", ""))
                att_status = clean_value(quiz_row.get("حالة المحاولة", ""))
                q_status = clean_value(quiz_row.get("حالة الاختبار", ""))
                btn_names = clean_value(quiz_row.get("أزرار المحاولة", ""))

                section_students = quiz_students[
                    quiz_students["الشعبة"].map(clean_value) == section_id
                ].reset_index(drop=True)

                st.markdown(
                    f"**شعبة {section_id} · {course_name} · {quiz_name}**"
                    f" · **مفتوح:** {opens_at} · **يُغلق:** {closes_at}"
                )
                if section_students.empty:
                    st.info("لا يوجد طلاب ضمن نطاق الفحص لهذه الشعبة.")
                    continue
                for student_index, (_, student) in enumerate(section_students.iterrows()):
                    student_name = student_display_name(student)
                    academic_id = student_academic_id(student)
                    row_col, badge_col, button_col = st.columns([2.5, 1.4, 1.1], gap="small")
                    with row_col:
                        st.markdown(f"**{student_name}**")
                        st.caption(f"{academic_id} · شعبة {section_id}")
                    with badge_col:
                        if can_att == "نعم":
                            st.markdown(
                                f'<div style="background: rgba(16, 185, 129, 0.12); border: 1.5px solid #10b981; border-radius: 8px; padding: 4px 8px; text-align: center; direction: rtl;">'
                                f'<span style="color: #065f46; font-weight: 900; font-size: 12px;">لديها محاولة متاحة للحل ✅</span>'
                                f'{f"<div style='font-size: 10px; color: #047857; margin-top: 1px;'>{btn_names}</div>" if btn_names else ""}'
                                f'</div>',
                                unsafe_allow_html=True,
                            )
                        elif att_status == "محاولة مكتملة" or q_status == "مكتمل":
                            st.markdown(
                                '<div style="background: rgba(99, 102, 241, 0.1); border: 1px solid rgba(99, 102, 241, 0.3); border-radius: 8px; padding: 4px 8px; text-align: center; direction: rtl;">'
                                '<span style="color: #4338ca; font-weight: 800; font-size: 11.5px;">محاولة مكتملة 🏁</span>'
                                '</div>',
                                unsafe_allow_html=True,
                            )
                        else:
                            st.markdown(
                                f'<div style="background: rgba(156, 163, 175, 0.1); border: 1px solid rgba(156, 163, 175, 0.3); border-radius: 8px; padding: 4px 8px; text-align: center; direction: rtl;">'
                                f'<span style="color: #4b5563; font-weight: 700; font-size: 11px;">{q_status or "مغلق"} · {att_status or "غير متاح"}</span>'
                                f'</div>',
                                unsafe_allow_html=True,
                            )
                    with button_col:
                        button_key = f"open_quiz_{quiz_index}_{section_id}_{academic_id}_{student_index}"
                        if st.button(
                            "فتح الاختبار",
                            key=button_key,
                            type="primary" if can_att == "نعم" else "secondary",
                            disabled=(not academic_id or not quiz_url or spawn_quiz_process is None),
                        ):
                            try:
                                status = spawn_quiz_process(academic_id=academic_id, quiz_url=quiz_url)
                                if status == "profile_busy":
                                    st.warning(
                                        f"بروفايل {student_name} مفتوح حالياً؛ يجري فتح تبويب الاختبار داخله."
                                    )
                                elif status == "busy":
                                    st.warning(f"يجري تشغيل بروفايل {student_name} بالفعل؛ انتظر ثوانٍ...")
                                elif status == "invalid":
                                    st.error("بيانات الطالب أو رابط الاختبار غير مكتملة.")
                                elif status in ("attached", "launched"):
                                    st.success(
                                        f"✅ تم فتح بروفايل {student_name} بنجاح والانتقال لصفحة الاختبار!"
                                    )
                                    if ACTIVITY_LAUNCH_LOG:
                                        st.caption(str(ACTIVITY_LAUNCH_LOG))
                                    push_op("فتح اختبار", f"{student_name} · شعبة {section_id} · {quiz_name}")
                                else:
                                    st.success(
                                        f"تم إرسال طلب فتح الاختبار في بروفايل {student_name}."
                                    )
                                    if ACTIVITY_LAUNCH_LOG:
                                        st.caption(str(ACTIVITY_LAUNCH_LOG))
                                    push_op("فتح اختبار", f"{student_name} · شعبة {section_id} · {quiz_name}")
                            except Exception as exc:
                                st.error(f"تعذر فتح الاختبار: {exc}")
                st.divider()


def page_teams_meetings(students_df: pd.DataFrame, merged_df: pd.DataFrame | None) -> None:
    render_section(
        "نطاق محاضرات التيمز",
        "اختر اليوم ثم فترة المحاضرة لتظهر الشعب المتاحة فقط. "
        "عند اختيار «الكل» يُعرض جميع طلاب تلك الشعب. الجمع يفحص ممثلاً واحداً لكل شعبة ثم يوزّع الروابط على الجميع.",
    )
    st.session_state.setdefault("open_teams_drivers", [])
    with st.container(border=True):
        # تخصص + فترة دراسية (مسائي…) بدون شعبة عامة — الشعبة تُفلتر حسب اليوم/الدوام
        major_values = sort_labels(students_df["التخصص"].unique()) if "التخصص" in students_df.columns else []
        majors = ["الكل"] + major_values
        period_values = (
            sort_labels(students_df["الفترة"].unique()) if "الفترة" in students_df.columns else []
        )
        periods = ["الكل"] + period_values
        if st.session_state.get("scope_defaults_version") != "excel-major-evening-v1":
            default_major = major_values[0] if len(major_values) == 1 else (
                students_df["التخصص"].map(clean_value).value_counts().index[0]
                if major_values and "التخصص" in students_df.columns
                else "الكل"
            )
            default_period = "مسائي" if "مسائي" in period_values else (
                period_values[0] if len(period_values) == 1 else "الكل"
            )
            st.session_state.filter_major = default_major if default_major in majors else "الكل"
            st.session_state.filter_period = default_period if default_period in periods else "الكل"
            st.session_state.scope_defaults_version = "excel-major-evening-v1"
        if st.session_state.get("filter_major") not in majors:
            st.session_state.filter_major = majors[1] if len(majors) > 1 else "الكل"
        if st.session_state.get("filter_period") not in periods:
            st.session_state.filter_period = "مسائي" if "مسائي" in periods else "الكل"

        c1, c2 = st.columns(2, gap="medium")
        with c1:
            major = st.selectbox("التخصص", majors, key="filter_major")
        with c2:
            period = st.selectbox("الفترة الدراسية", periods, key="filter_period")
        query = st.text_input(
            "بحث سريع",
            key="student_query",
            placeholder="اسم الطالب أو الرقم الأكاديمي أو رقم الهوية",
        )

        today = today_study_day()
        day_options = list(STANDARD_DAYS)
        if today not in day_options:
            day_options.append(today)
        if st.session_state.get("teams_day") not in day_options:
            st.session_state.teams_day = today if today in day_options else day_options[0]
        selected_day = st.radio("يوم المحاضرة", day_options, horizontal=True, key="teams_day")
        selected_date = next_weekday_date(selected_day)
        if selected_date is not None:
            st.caption(
                f"سيتم جمع لقاءات يوم {selected_day} الموافق {selected_date:%d-%m-%Y}."
            )

        # طلاب التخصص/الفترة أولاً ثم شعب اليوم
        base_scoped = login_ready(apply_student_scope(students_df, major, "الكل", period, query))
        day_sections = sections_available_on(merged_df, base_scoped, selected_day, "الكل")
        if day_sections:
            st.caption(
                f"الشعب التي لديها محاضرة يوم **{selected_day}**: "
                + " · ".join(day_sections)
            )
        else:
            st.caption(f"لا توجد شعب بمحاضرة يوم {selected_day} ضمن النطاق.")

        shift_options = ["الكل", "محاضرة 4–7", "محاضرة 7–10"]
        if st.session_state.get("teams_shift") not in shift_options:
            st.session_state.teams_shift = "الكل"
        selected_shift = st.selectbox("فترة المحاضرة (الدوام)", shift_options, key="teams_shift")

        available_sections = sections_available_on(
            merged_df, base_scoped, selected_day, selected_shift
        )
        if "teams_section_mode" not in st.session_state:
            previous_team_section = st.session_state.get("teams_section", "الكل")
            if previous_team_section in available_sections:
                st.session_state.teams_section_mode = "اختيار شعب"
                st.session_state.teams_sections = [previous_team_section]
            else:
                st.session_state.teams_section_mode = "كل الشعب"
                st.session_state.teams_sections = []
        st.session_state.teams_sections = [
            value
            for value in st.session_state.get("teams_sections", [])
            if value in available_sections
        ]
        team_section_mode = st.segmented_control(
            "نطاق الشعب (حسب اليوم والفترة)",
            ["كل الشعب", "اختيار شعب"],
            key="teams_section_mode",
            width="stretch",
            help="تظهر فقط الشعب التي لديها محاضرة في اليوم والفترة المحددين",
        )
        selected_section: set[str] | None = None
        if team_section_mode == "اختيار شعب":
            selected_section = set(
                st.multiselect(
                    "حدد شعبة واحدة أو أكثر",
                    available_sections,
                    key="teams_sections",
                    placeholder="ابحث واختر الشعب",
                )
            )
            if not selected_section:
                st.info("اختر شعبة واحدة على الأقل، أو غيّر النطاق إلى «كل الشعب».")
        if available_sections:
            if selected_shift != "الكل":
                st.info(
                    f"الشعب في **{selected_day}** · **{selected_shift}**: "
                    + " · ".join(available_sections)
                )
            else:
                st.info(
                    f"كل الشعب المتاحة يوم **{selected_day}**: "
                    + " · ".join(available_sections)
                )

        section = selected_section
        scoped = login_ready(apply_student_scope(students_df, major, section, period, query))
        if merged_df is None or merged_df.empty:
            st.warning("لا يوجد جدول محفوظ. افتح صفحة الجداول والتوزيع حتى يُعرف من لديه محاضرة في هذا اليوم.")
            target_students = scoped.iloc[0:0]
        else:
            day_students = login_ready(
                students_studying_on(scoped, merged_df, selected_day, selected_shift)
            )
            # الكل أو شعبة محددة: اعرض جميع الطلاب الذين لديهم محاضرة في اليوم/الفترة
            target_students = day_students.reset_index(drop=True)

        st.caption(
            "العرض يشمل جميع الطلاب. الجمع يفحص ممثلاً واحداً لكل شعبة ثم يوزّع الروابط على باقي طلاب الشعبة. "
            "الزر الشامل يفتح البروفايلات ويكمل الانضمام بعد التأكيد."
        )

        if target_students.empty:
            st.error(
                f"لا يوجد طلاب لديهم محاضرة يوم {selected_day}"
                + (f" · {selected_shift}" if selected_shift != "الكل" else "")
                + " ضمن هذا النطاق."
            )
        else:
            scope_label = (
                "كل الشعب المتاحة" if section is None else section_scope_label(section)
            )
            section_count = (
                target_students["الشعبة"].nunique() if "الشعبة" in target_students.columns else 0
            )
            if section is None:
                mode_text = (
                    f"يُعرض جميع الطلاب في الشعب المتاحة ({len(target_students)} طالباً · {section_count} شعبة). "
                    "الجمع يفحص ممثلاً واحداً لكل شعبة ثم يوزّع الروابط على الجميع."
                )
            else:
                mode_text = (
                    f"سيُعرض جميع طلاب الشعبة ({len(target_students)} طالباً) مع زر انضمام أمام كل واحد."
                )
            st.markdown(
                f"""
                <div class="callout">
                    يوم العرض: {selected_day} · {selected_shift} · {scope_label}.
                    {mode_text}
                </div>
                """,
                unsafe_allow_html=True,
            )
            render_section(
                "طلاب النطاق",
                "جميع الطلاب الذين لديهم محاضرة في اليوم والفترة المحددين — حسب الشعب الظاهرة أعلاه.",
            )
            show_table(roster_frame(target_students), 360)
            confirm = st.checkbox(
                "أؤكد أن لدي صلاحية استخدام هذه الحسابات لعرض روابط اللقاءات فقط.",
                key="confirm_teams_meetings",
            )
            collect_job = st.session_state.get("teams_collect_job")
            collect_running = bool(
                collect_job is not None
                and getattr(collect_job, "running", False)
                and not getattr(collect_job, "finished", False)
            )
            previous_teams_report = st.session_state.get("teams_meeting_report")
            previous_teams_meta = st.session_state.get("teams_collect_meta") or {}
            retry_sections: set[str] = set()
            if (
                isinstance(previous_teams_report, pd.DataFrame)
                and not previous_teams_report.empty
                and previous_teams_meta.get("day") == selected_day
                and previous_teams_meta.get("shift") == selected_shift
                and previous_teams_meta.get("scope") == scope_label
                and "الشعبة" in previous_teams_report.columns
            ):
                retry_mask = pd.Series(False, index=previous_teams_report.index)
                for column in ("حالة الدخول", "حالة الفحص"):
                    if column in previous_teams_report.columns:
                        retry_mask |= previous_teams_report[column].map(clean_value).str.contains(
                            "فشل|تعذر|تعذّر|لم يكتمل|لم يتم الفحص|أُوقف",
                            regex=True,
                        )
                retry_sections = set(
                    previous_teams_report.loc[retry_mask, "الشعبة"].map(clean_value)
                )
            col_mode_sel, col_pace_sel = st.columns([2.4, 1.4], gap="small")
            with col_mode_sel:
                teams_run_mode = st.radio(
                    "طريقة الفحص والمعالجة:",
                    [
                        "⚡ فحص فردي وتسجيل الحضور بالمنصة لجميع الطلاب (ضغط زر الانضمام ورصد 'حاضر')",
                        "🚀 استخراج الروابط السريع فقط (فحص ممثل الشعبة)",
                    ],
                    horizontal=True,
                    key="teams_collect_mode_choice",
                    help="الوضع الفردي يدخل بحساب كل طالب ويضغط على رابط الانضمام بذكاء لتسجيله حاضر فوراً في المنصة دون إجهاد السيرفر.",
                )
            with col_pace_sel:
                safe_pace = st.selectbox(
                    "الفاصل الزمني لحماية المنصة:",
                    [1.2, 1.5, 2.0, 0.8],
                    index=0,
                    format_func=lambda x: f"{x} ثانية (آمن وخفيف جداً)" if x == 1.2 else f"{x} ثانية",
                    key="teams_safe_delay_choice",
                )

            btn_cols = st.columns([1.8, 1.1, 1.6], gap="small")
            with btn_cols[0]:
                start_check = st.button(
                    "بدء فحص محاضرات التيمز",
                    type="primary",
                    disabled=not confirm or collect_running or (start_teams_collect_job is None and start_teams_attendance_job is None),
                    key="teams_collect_start",
                )
            with btn_cols[1]:
                cancel_collect = st.button(
                    "إلغاء الجمع",
                    type="secondary",
                    disabled=not collect_running,
                    key="teams_collect_cancel",
                    help="يوقف جمع اللقاءات بالكامل ويغلق المتصفح الجاري",
                )
            with btn_cols[2]:
                retry_collect = st.button(
                    f"إعادة جمع الشعب المتعذرة ({len(retry_sections)})",
                    disabled=(
                        not confirm
                        or collect_running
                        or not retry_sections
                        or start_teams_collect_job is None
                    ),
                    key="teams_collect_retry_failed",
                    help="يعيد جمع الشعب التي فشل دخولها أو فشل فحصها في آخر جمع لنفس اليوم والفترة.",
                )

            schedule_map = schedule_lookup_by_student(merged_df, selected_day, selected_shift)

            if (start_check or retry_collect) and not collect_running:
                if start_teams_collect_job is None:
                    st.error("دالة جمع اللقاءات غير متاحة — أعد تشغيل اللوحة من الطرفية.")
                else:
                    job_students = target_students
                    if retry_collect:
                        job_students = target_students[
                            target_students["الشعبة"].map(clean_value).isin(retry_sections)
                        ].reset_index(drop=True)
                        existing_team_details = st.session_state.get("teams_meeting_details")
                        st.session_state.teams_retry_backup = {
                            "report": previous_teams_report.copy(),
                            "details": existing_team_details.copy()
                            if isinstance(existing_team_details, pd.DataFrame)
                            else pd.DataFrame(),
                            "sections": retry_sections,
                        }
                    else:
                        st.session_state.teams_retry_backup = None
                        st.session_state.teams_meeting_report = pd.DataFrame()
                        st.session_state.teams_meeting_details = pd.DataFrame()
                    st.session_state.teams_meeting_details_live = pd.DataFrame()
                    is_attendance_mode = teams_run_mode.startswith("⚡") if "teams_run_mode" in locals() else True
                    if is_attendance_mode and start_teams_attendance_job is not None:
                        job = start_teams_attendance_job(
                            students_df=job_students,
                            target_day=selected_day,
                            target_shift=selected_shift,
                            schedule_map=schedule_map,
                            delay_between=float(safe_pace) if "safe_pace" in locals() else 1.2,
                        )
                        st.session_state.teams_collect_job = job
                        st.session_state.teams_collect_meta = {
                            "day": selected_day,
                            "shift": selected_shift,
                            "scope": scope_label,
                            "mode": "attendance",
                        }
                        push_op(
                            "تسجيل حضور التيمز",
                            f"بدء فحص وتسجيل حضور {len(job_students)} طالب · {selected_day}",
                        )
                    else:
                        options = build_teams_meeting_options(
                            headless=bool(st.session_state.get("run_headless", True)),
                            max_students=None,
                            page_wait_seconds=0.25,
                            target_day=selected_day,
                            target_shift=selected_shift,
                        )
                        job = start_teams_collect_job(
                            job_students,
                            options,
                            schedule_map=schedule_map,
                            enrich_fn=enrich_teams_result_with_schedule,
                        )
                        st.session_state.teams_collect_job = job
                        st.session_state.teams_collect_meta = {
                            "day": selected_day,
                            "shift": selected_shift,
                            "scope": scope_label,
                            "mode": "representative",
                        }
                        push_op(
                            "محاضرات التيمز",
                            f"بدء {'إعادة جمع' if retry_collect else 'جمع'} {len(job_students)} طالب · {selected_day}",
                        )
                    st.rerun()

            if cancel_collect and collect_job is not None:
                if hasattr(collect_job, "request_cancel"):
                    collect_job.request_cancel()
                push_op("إيقاف جمع اللقاءات", "طلب إلغاء الجمع")
                st.warning("جاري إيقاف جمع اللقاءات…")
                st.rerun()

            collect_job = st.session_state.get("teams_collect_job")
            if collect_job is not None:
                snap = collect_job.snapshot() if hasattr(collect_job, "snapshot") else {}
                running_now = bool(snap.get("running")) and not bool(snap.get("finished"))
                finished_now = bool(snap.get("finished"))
                cancelled_now = bool(snap.get("cancelled"))
                done_n = int(snap.get("done", 0) or 0)
                total_n = int(snap.get("total", 0) or 0)
                st.progress((done_n / total_n) if total_n else 0.0)
                _is_att_mode = (st.session_state.get("teams_collect_meta") or {}).get("mode") == "attendance"
                hadir_n = int(snap.get("hadir_count", 0) or 0) if _is_att_mode else 0
                if cancelled_now and running_now:
                    st.warning(
                        f"جاري الإيقاف… {done_n}/{total_n}: {snap.get('current') or ''} — {snap.get('status') or ''}"
                    )
                elif running_now:
                    if _is_att_mode:
                        st.info(
                            f"⏳ جاري تسجيل الحضور: **{snap.get('current') or ''}** — "
                            f"({done_n}/{total_n}) · حاضر حتى الآن: **{hadir_n}** · {snap.get('status') or ''}"
                        )
                    else:
                        st.info(
                            f"تم تجهيز {done_n} من {total_n}: {snap.get('current') or ''} - {snap.get('status') or ''}"
                        )
                with collect_job.lock:
                    live_report = collect_job.report
                    live_details = collect_job.details
                # في وضع الحضور: live_details = live_report (نفس الـ DataFrame)
                if _is_att_mode:
                    live_details = live_report
                if isinstance(live_details, pd.DataFrame) and not live_details.empty:
                    with st.container(border=True):
                        render_live_join_roster(
                            live_details,
                            target_day=selected_day,
                            target_shift=selected_shift,
                            key_prefix="collect_live",
                        )
                    st.session_state.teams_meeting_details_live = live_details
                    st.session_state.teams_meeting_details = live_details
                if isinstance(live_report, pd.DataFrame) and not live_report.empty:
                    if not _is_att_mode:
                        show_table(live_report, 280)
                    st.session_state.teams_meeting_report = live_report

                if snap.get("error"):
                    st.error(str(snap["error"]))

                if finished_now:
                    meta = st.session_state.get("teams_collect_meta") or {}
                    report_df = live_report if isinstance(live_report, pd.DataFrame) else pd.DataFrame()
                    details = live_details if isinstance(live_details, pd.DataFrame) else pd.DataFrame()
                    # إثراء نهائي إضافي لحالة بلا رابط (يُتجاهل في وضع الحضور)
                    _enrich_att = (meta or {}).get("mode") == "attendance"
                    if isinstance(details, pd.DataFrame) and not details.empty and not _enrich_att:
                        detail_rows = []
                        for _, drow in details.iterrows():
                            d = enrich_teams_result_with_schedule(drow.to_dict(), schedule_map)
                            has_link = bool(
                                clean_value(d.get("رابط صفحة اللقاء", ""))
                                or clean_value(d.get("رابط join.php", ""))
                                or clean_value(d.get("رابط زر الانضمام", ""))
                                or clean_value(d.get("رابط الانضمام", ""))
                            )
                            if clean_value(d.get("يوجد محاضرة بالجدول", "")) == "نعم" and not has_link:
                                if clean_value(d.get("حالة اللقاء", "")) in {
                                    "لم يتم العثور على لقاءات مطابقة",
                                    "لا يوجد رابط للقاء",
                                    "",
                                    "ملغى",
                                }:
                                    if clean_value(d.get("حالة اللقاء", "")) != "ملغى":
                                        d["حالة اللقاء"] = "يوجد محاضرة بلا رابط"
                                note = clean_value(d.get("ملاحظة الحالة", ""))
                                if "يوجد محاضرة" not in note and clean_value(d.get("حالة اللقاء", "")) != "ملغى":
                                    d["ملاحظة الحالة"] = (
                                        f"يوجد محاضرة لهذا الطالب "
                                        f"({clean_value(d.get('اليوم', ''))} · {clean_value(d.get('الدوام', ''))})، "
                                        "لكن لا يوجد رابط/زر انضمام في المنصة."
                                    )
                            detail_rows.append(d)
                        details = pd.DataFrame(detail_rows)

                    retry_backup = st.session_state.get("teams_retry_backup")
                    if isinstance(retry_backup, dict):
                        updated_sections = retry_backup.get("sections", set())
                        previous_report = retry_backup.get("report", pd.DataFrame())
                        previous_details = retry_backup.get("details", pd.DataFrame())
                        if isinstance(report_df, pd.DataFrame) and not report_df.empty:
                            previous_report = previous_report[
                                ~previous_report.get(
                                    "الشعبة",
                                    pd.Series(index=previous_report.index, dtype=str),
                                ).map(clean_value).isin(updated_sections)
                            ]
                            report_df = pd.concat([previous_report, report_df], ignore_index=True)
                        if isinstance(details, pd.DataFrame) and not details.empty:
                            previous_details = previous_details[
                                ~previous_details.get(
                                    "الشعبة",
                                    pd.Series(index=previous_details.index, dtype=str),
                                ).map(clean_value).isin(updated_sections)
                            ]
                            details = pd.concat([previous_details, details], ignore_index=True)
                        else:
                            details = previous_details
                        st.session_state.teams_retry_backup = None
                    st.session_state.teams_meeting_report = report_df
                    st.session_state.teams_meeting_details = details
                    st.session_state.teams_meeting_details_live = details
                    st.session_state.teams_report_at = datetime.now().isoformat(timespec="seconds")
                    if cancelled_now:
                        st.warning(
                            f"أُوقف جمع اللقاءات بعد {done_n} من {total_n}. النتائج الجزئية محفوظة بالأسفل."
                        )
                        push_op(
                            "إيقاف جمع اللقاءات",
                            f"{done_n}/{total_n} · {meta.get('day', selected_day)}",
                        )
                    else:
                        _fin_att_mode = (meta or {}).get("mode") == "attendance"
                        if _fin_att_mode:
                            hadir_final = int(report_df["حالة الحضور"].eq("حاضر").sum()) if "حالة الحضور" in report_df.columns else 0
                            st.success(f"✅ اكتمل تسجيل الحضور: **{hadir_final}** حاضر من **{len(report_df)}** طالب.")
                            push_op(
                                "تسجيل حضور التيمز",
                                f"{hadir_final}/{len(report_df)} حاضر · {meta.get('day', selected_day)}",
                            )
                        else:
                            st.success("اكتمل جمع اللقاءات.")
                            push_op(
                                "محاضرات التيمز",
                                f"{len(report_df)} طالب · {meta.get('day', selected_day)} / {meta.get('scope', scope_label)}",
                            )
                    st.session_state.teams_collect_job = None
                else:
                    import time as _time

                    _time.sleep(0.9)
                    st.rerun()

    with st.container(border=True):
        st.markdown("#### تعليمات للطالب")
        st.code(JOIN_INSTRUCTIONS, language="text")

    report_df = st.session_state.get("teams_meeting_report")
    details_df = st.session_state.get("teams_meeting_details")
    if not isinstance(details_df, pd.DataFrame) or details_df.empty:
        details_df = st.session_state.get("teams_meeting_details_live")
    if not isinstance(details_df, pd.DataFrame) or details_df.empty:
        details_df = getattr(report_df, "attrs", {}).get("meeting_details") if isinstance(report_df, pd.DataFrame) else None

    render_section(
        "نتيجة اللقاءات",
        "تظهر نتيجة كل طالب بعد جمع روابطه. عدم ظهور زر الانضمام لا يعني عدم وجود محاضرة في الجدول.",
    )
    has_report = isinstance(report_df, pd.DataFrame) and not report_df.empty
    has_details = isinstance(details_df, pd.DataFrame) and not details_df.empty
    if not has_report and not has_details:
        render_empty_state(
            "لا توجد نتيجة بعد",
            "شغّل الجمع من الأعلى — تظهر هنا نتيجة كل طالب فور الانتهاء منه.",
        )
        return

    st.caption(
        f"آخر جمع: {_format_report_age(st.session_state.get('teams_report_at'))}. "
        f"النطاق: {(st.session_state.get('teams_collect_meta') or {}).get('scope', 'غير محفوظ')} · "
        f"{(st.session_state.get('teams_collect_meta') or {}).get('day', 'غير محدد')} · "
        f"{(st.session_state.get('teams_collect_meta') or {}).get('shift', 'كل الفترات')}. "
        "الأعداد والحالات من آخر جمع محفوظ."
    )
    _res_att_mode = (st.session_state.get("teams_collect_meta") or {}).get("mode") == "attendance"
    if has_report:
        live_count = 0
        if "حالة اللقاء" in report_df.columns:
            live_count = int(report_df["حالة اللقاء"].astype(str).str.contains("جارية").sum())
        no_link_count = 0
        if "حالة الفحص" in report_df.columns:
            no_link_count = int(
                report_df["حالة الفحص"].astype(str).str.contains("لا يوجد رابط").sum()
            )
        failed_sections = 0
        if "الشعبة" in report_df.columns:
            failed_mask = pd.Series(False, index=report_df.index)
            for column in ("حالة الدخول", "حالة الفحص"):
                if column in report_df.columns:
                    failed_mask |= report_df[column].map(clean_value).str.contains(
                        "فشل|تعذر|تعذّر|لم يكتمل|لم يتم الفحص",
                        regex=True,
                    )
            failed_sections = report_df.loc[failed_mask, "الشعبة"].map(clean_value).nunique()
            total_sections = report_df["الشعبة"].map(clean_value).nunique()
        else:
            total_sections = 0
        _res_att_mode = (st.session_state.get("teams_collect_meta") or {}).get("mode") == "attendance"
        if _res_att_mode and "حالة الحضور" in report_df.columns:
            hadir_kpi = int(report_df["حالة الحضور"].eq("حاضر").sum())
            not_hadir_kpi = int((~report_df["حالة الحضور"].eq("حاضر")).sum())
            total_kpi = len(report_df)
            result_cols = st.columns(3, gap="small")
            with result_cols[0]:
                render_kpi("إجمالي الطلاب", total_kpi, "تم فحصهم")
            with result_cols[1]:
                render_kpi("حاضر", hadir_kpi, "سُجّل حضورهم بنجاح", "green")
            with result_cols[2]:
                render_kpi("لم يُسجَّل", not_hadir_kpi, "لم يتم تسجيل حضورهم", "red")
        else:
            result_cols = st.columns(5, gap="small")
            with result_cols[0]:
                render_kpi("الشعب", total_sections, "ضمن النطاق المحفوظ")
            with result_cols[1]:
                render_kpi("اكتمل فحصها", max(0, total_sections - failed_sections), "دخول وقراءة ناجحان")
            with result_cols[2]:
                render_kpi("لقاءات جارية", live_count, "عدد صفوف الطلاب", "gold")
            with result_cols[3]:
                render_kpi("بلا رابط", no_link_count, "مع وجود محاضرة", "red")
            with result_cols[4]:
                render_kpi("شعب متعذرة", failed_sections, "يمكن إعادة جمعها", "red")

    if not has_details:
        details_df = getattr(report_df, "attrs", {}).get("meeting_details") if has_report else None
        has_details = isinstance(details_df, pd.DataFrame) and not details_df.empty

    if has_details:
        _filter_att_mode = (st.session_state.get("teams_collect_meta") or {}).get("mode") == "attendance"
        if _filter_att_mode:
            filter_options = ["كل الطلاب", "حاضر فقط", "لم يُسجَّل الحضور"]
            meeting_filter = st.segmented_control(
                "فلترة نتائج الحضور",
                filter_options,
                default="كل الطلاب",
                key="teams_result_status_filter",
                width="stretch",
            )
            if "حالة الحضور" in details_df.columns and meeting_filter != "كل الطلاب":
                if meeting_filter == "حاضر فقط":
                    details_df = details_df[details_df["حالة الحضور"].eq("حاضر")]
                elif meeting_filter == "لم يُسجَّل الحضور":
                    details_df = details_df[~details_df["حالة الحضور"].eq("حاضر")]
                st.caption(f"يعرض الفلتر {len(details_df)} طالب.")
        else:
            meeting_filter = st.segmented_control(
                "عرض اللقاءات",
                ["كل الحالات", "الجارية فقط", "القادمة فقط", "المنتهية", "بلا رابط"],
                default="كل الحالات",
                key="teams_result_status_filter",
                width="stretch",
            )
            if "حالة اللقاء" in details_df.columns and meeting_filter != "كل الحالات":
                markers = {
                    "الجارية فقط": "جارية",
                    "القادمة فقط": "قادمة",
                    "المنتهية": "منتهية",
                    "بلا رابط": "بلا رابط",
                }
                details_df = details_df[
                    details_df["حالة اللقاء"].map(clean_value).str.contains(
                        markers[meeting_filter],
                        regex=False,
                    )
                ]
                st.caption(f"يعرض الفلتر {len(details_df)} صفًا من تفاصيل اللقاءات.")
        if details_df.empty:
            st.info("لا توجد لقاءات مطابقة للفلتر المحدد.")
        with st.container(border=True):
            st.markdown("#### الطلاب وزر الانضمام إلى اللقاء")
            st.caption(
                "الضغط يفتح بروفايل باسم الطالب فوراً ثم: دخول الجامعة → الخدمات الإلكترونية → "
                "المنصة التعليمية → محاضرة الفترة المحددة → Teams. يعمل حتى بدون رابط مجمّع مسبقاً."
            )

            join_day = clean_value(selected_day) or clean_value(st.session_state.get("teams_day", ""))
            join_shift = (
                clean_value(selected_shift)
                or clean_value(st.session_state.get("teams_shift", "الكل"))
                or "الكل"
            )

            # صفوف قابلة للانضمام: محاضرة بالجدول أو لقاء جاري — الاكتشاف داخل LMS
            launchable_rows: list[dict] = []
            seen_launch: set[str] = set()
            for _, row in details_df.iterrows():
                status = clean_value(row.get("حالة اللقاء", ""))
                academic_id = clean_value(row.get("الرقم الجامعي", ""))
                if not academic_id or academic_id in seen_launch:
                    continue
                if status == "قادمة":
                    continue
                has_lecture = clean_value(row.get("يوجد محاضرة بالجدول", "")) == "نعم" or status in {
                    "جارية",
                    "غير متاح",
                    "",
                    "يوجد محاضرة بلا رابط",
                    "منتهية",
                }
                if not has_lecture:
                    continue
                seen_launch.add(academic_id)
                launchable_rows.append(
                    {
                        "الرقم الجامعي": academic_id,
                        "اسم الطالب": clean_value(row.get("اسم الطالب", "")),
                        "رابط صفحة اللقاء": clean_value(row.get("رابط صفحة اللقاء", "")),
                        "رابط join.php": clean_value(row.get("رابط join.php", "")),
                        "حالة اللقاء": status,
                        "يوجد محاضرة بالجدول": "نعم",
                        "اليوم": clean_value(row.get("اليوم", "")) or join_day,
                        "الدوام": clean_value(row.get("الدوام", "")) or join_shift,
                    }
                )

            magic_job = st.session_state.get("magic_join_job")
            magic_running = bool(
                magic_job is not None
                and getattr(magic_job, "running", False)
                and not getattr(magic_job, "finished", False)
            )

            magic_cols = st.columns([2.0, 1.1, 1.1], gap="small")
            with magic_cols[0]:
                st.markdown(
                    f"**القابلون للفتح الآن:** {len(launchable_rows)} طالب — "
                    f"مسار المنصة الكامل · {join_day} · {join_shift}."
                )
            with magic_cols[1]:
                start_magic = st.button(
                    "الزر الشامل — انضمام تسلسلي",
                    type="primary",
                    disabled=(
                        not launchable_rows
                        or start_magic_join_job is None
                        or magic_running
                    ),
                    key="teams_magic_join_all",
                    help="يفتح بروفايل كل طالب ويسير: جامعة → خدمات → LMS → لقاء الفترة → Teams",
                )
            with magic_cols[2]:
                cancel_magic = st.button(
                    "إيقاف وإلغاء الكل",
                    type="secondary",
                    disabled=not magic_running,
                    key="teams_magic_join_cancel",
                    help="يوقف الزر الشامل بالكامل: لا طلاب جدد + إلغاء المسارات الجارية",
                )

            def _magic_panel_html(
                *,
                title: str,
                subtitle: str,
                done: int,
                total: int,
                joined: list[str],
                failed: list[str],
                current: str = "",
                stage_label: str = "",
            ) -> str:
                pct = int((done / total) * 100) if total else 0
                if current and stage_label:
                    now_html = (
                        f'<div class="magic-now">الآن: <strong>{html_escape(current)}</strong>'
                        f" — {html_escape(stage_label)}</div>"
                    )
                elif current:
                    now_html = f'<div class="magic-now">الآن: <strong>{html_escape(current)}</strong></div>'
                else:
                    now_html = ""
                joined_chips = (
                    "".join(f'<span class="magic-chip">{html_escape(n)}</span>' for n in joined)
                    if joined
                    else '<span style="color:#7b8882;">لا يوجد بعد</span>'
                )
                failed_chips = (
                    "".join(f'<span class="magic-chip warn">{html_escape(n)}</span>' for n in failed)
                    if failed
                    else '<span style="color:#7b8882;">—</span>'
                )
                return f"""
                <div class="magic-shell">
                  <h4>{html_escape(title)}</h4>
                  <div class="magic-sub">{html_escape(subtitle)}</div>
                  <div class="magic-meter"><span style="width:{pct}%;"></span></div>
                  <div class="magic-stats">
                    <div class="magic-stat"><span>التقدّم</span><b>{done}/{total}</b></div>
                    <div class="magic-stat"><span>دخلوا</span><b>{len(joined)}</b></div>
                    <div class="magic-stat"><span>تُجووزوا</span><b>{len(failed)}</b></div>
                  </div>
                  {now_html}
                  <div class="magic-lists">
                    <div class="magic-list">
                      <h5>دخلوا المحاضرة (مؤكد)</h5>
                      <div class="magic-chips">{joined_chips}</div>
                    </div>
                    <div class="magic-list">
                      <h5>تم التجاوز سريعاً</h5>
                      <div class="magic-chips">{failed_chips}</div>
                    </div>
                  </div>
                </div>
                """

            if start_magic:
                if start_magic_join_job is None:
                    st.error("دالة الانضمام الشامل غير متاحة — أعد تشغيل اللوحة.")
                else:
                    job = start_magic_join_job(
                        students_df,
                        launchable_rows,
                        target_day=join_day,
                        target_shift=join_shift,
                    )
                    st.session_state.magic_join_job = job
                    st.session_state.magic_join_state = None
                    push_op(
                        "انضمام شامل متتابع",
                        f"بدء تشغيل {len(launchable_rows)} طالب · {join_day} · {join_shift}",
                    )
                    st.rerun()

            if cancel_magic and magic_job is not None:
                if hasattr(magic_job, "request_cancel"):
                    magic_job.request_cancel()
                elif hasattr(magic_job, "cancel"):
                    magic_job.cancel.set()
                push_op("إيقاف الزر الشامل", "طلب إلغاء الكل")
                st.warning("جاري إيقاف الزر الشامل بالكامل…")
                st.rerun()

            magic_job = st.session_state.get("magic_join_job")
            if magic_job is not None:
                snap = magic_job.snapshot() if hasattr(magic_job, "snapshot") else {}
                running_now = bool(snap.get("running")) and not bool(snap.get("finished"))
                finished_now = bool(snap.get("finished"))
                cancelled_now = bool(snap.get("cancelled"))
                title = (
                    "جاري إيقاف الزر الشامل…"
                    if cancelled_now and running_now
                    else (
                        "تم إيقاف الزر الشامل"
                        if finished_now and cancelled_now
                        else (
                            "اكتمل الزر الشامل"
                            if finished_now
                            else "لوحة الزر الشامل"
                        )
                    )
                )
                subtitle = (
                    "تم إيقاف العملية بالكامل — لن يُفتح طلاب جدد وأُلغي ما كان جارياً."
                    if cancelled_now
                    else (
                        "تم إنهاء الطابور — كل نافذة منضم تبقى مفتوحة للاستماع."
                        if finished_now
                        else "اضغط «إيقاف وإلغاء الكل» لإيقاف العملية. النجاح فقط بعد تأكيد الدخول؛ أي خطأ يُتجاوز فوراً للطالب التالي."
                    )
                )
                st.markdown(
                    _magic_panel_html(
                        title=title,
                        subtitle=subtitle,
                        done=int(snap.get("done", 0) or 0),
                        total=int(snap.get("total", 0) or 0),
                        joined=list(snap.get("joined") or []),
                        failed=list(snap.get("failed") or []),
                        current=str(snap.get("current") or ""),
                        stage_label=str(snap.get("stage") or ""),
                    ),
                    unsafe_allow_html=True,
                )
                if snap.get("error"):
                    st.error(str(snap["error"]))

                if finished_now:
                    results = list(getattr(magic_job, "results", []) or [])
                    joined_final = list(snap.get("joined") or [])
                    failed_final = list(snap.get("failed") or [])
                    st.session_state.magic_join_state = {
                        "finished": True,
                        "cancelled": cancelled_now,
                        "total": int(snap.get("total", 0) or 0),
                        "done": int(snap.get("done", 0) or 0),
                        "joined": joined_final,
                        "failed": failed_final,
                        "results": results,
                    }
                    if cancelled_now:
                        st.warning(
                            f"أُوقف الزر الشامل: انضم {len(joined_final)} قبل الإيقاف "
                            f"من أصل {int(snap.get('total', 0) or 0)}."
                        )
                        push_op(
                            "إيقاف الزر الشامل",
                            f"انضم {len(joined_final)} ثم أُلغي الباقي",
                        )
                    else:
                        st.success(
                            f"انتهى الزر الشامل: انضم {len(joined_final)} من "
                            f"{int(snap.get('total', 0) or 0)}. النوافذ تبقى مفتوحة للاستماع."
                        )
                        push_op(
                            "انضمام شامل متتابع",
                            f"{len(joined_final)}/{int(snap.get('total', 0) or 0)} انضموا",
                        )
                    st.session_state.magic_join_job = None
                else:
                    import time as _time

                    _time.sleep(0.8)
                    st.rerun()
            else:
                magic_state = st.session_state.get("magic_join_state") or {}
                if magic_state.get("finished"):
                    cancelled_prev = bool(magic_state.get("cancelled"))
                    st.markdown(
                        _magic_panel_html(
                            title=(
                                "تم إيقاف الزر الشامل"
                                if cancelled_prev
                                else "نتيجة الزر الشامل"
                            ),
                            subtitle=(
                                "آخر تشغيل أُوقف يدوياً."
                                if cancelled_prev
                                else "آخر تشغيل مكتمل — النوافذ تبقى مفتوحة للاستماع."
                            ),
                            done=int(magic_state.get("done", 0) or 0),
                            total=int(magic_state.get("total", 0) or 0),
                            joined=list(magic_state.get("joined") or []),
                            failed=list(magic_state.get("failed") or []),
                        ),
                        unsafe_allow_html=True,
                    )

            for idx, row in details_df.iterrows():
                name = clean_value(row.get("اسم الطالب", ""))
                course = clean_value(row.get("اسم المادة", ""))
                status = clean_value(row.get("حالة اللقاء", ""))
                start = clean_value(row.get("وقت البداية", ""))
                page_url = clean_value(row.get("رابط صفحة اللقاء", ""))
                join_php = clean_value(row.get("رابط join.php", ""))
                teams_url = clean_value(row.get("رابط زر الانضمام", "")) or clean_value(row.get("رابط الانضمام", ""))
                # أبقِ صيغة المنصة launcher.html — لا نحوّل إلى light-meetings
                try:
                    from teams_meeting_helper import preserve_teams_join_url as _preserve_teams

                    teams_url = _preserve_teams(teams_url) or teams_url
                except Exception:
                    pass
                academic_id = clean_value(row.get("الرقم الجامعي", ""))
                note = clean_value(row.get("ملاحظة الحالة", ""))
                day_lbl = clean_value(row.get("اليوم", "")) or join_day
                shift_lbl = clean_value(row.get("الدوام", "")) or join_shift
                has_lecture = clean_value(row.get("يوجد محاضرة بالجدول", "")) == "نعم" or status in {
                    "يوجد محاضرة بلا رابط",
                    "جارية",
                    "قادمة",
                    "منتهية",
                    "غير متاح",
                }
                has_link = bool(page_url or join_php or teams_url)
                left, mid, right = st.columns([2.2, 2.2, 1.2], gap="small")
                with left:
                    st.markdown(f"**{name}**")
                    st.caption(f"{clean_value(row.get('الشعبة', ''))} · {academic_id}")
                with mid:
                    st.markdown(course or "—")
                    st.caption(f"{status or '—'} · {start or '—'} · {day_lbl or '—'} · {shift_lbl or '—'}")
                    if has_lecture and not has_link:
                        st.success("يوجد محاضرة لهذا الطالب")
                        st.caption("سيُكتشف اللقاء داخل المنصة عند فتح البروفايل.")
                    elif note:
                        st.caption(note)
                with right:
                    hadir_st = clean_value(row.get("حالة الحضور", ""))
                    hadir_tm = clean_value(row.get("وقت تسجيل الحضور", ""))
                    if hadir_st == "حاضر":
                        st.markdown(
                            f'<div style="background: rgba(16, 185, 129, 0.12); border: 1.5px solid #10b981; border-radius: 8px; padding: 4px 8px; margin-bottom: 6px; text-align: center; direction: rtl;">'
                            f'<span style="color: #065f46; font-weight: 900; font-size: 13px;">حاضر ✅</span>'
                            f'{f"<div style='font-size: 10px; color: #047857; margin-top: 1px;'>{hadir_tm}</div>" if hadir_tm else ""}'
                            f'</div>',
                            unsafe_allow_html=True,
                        )
                    elif hadir_st == "لم يتم تسجيل الحضور" or (_res_att_mode and not hadir_st):
                        st.markdown(
                            '<div style="background: rgba(239, 68, 68, 0.08); border: 1px solid rgba(239, 68, 68, 0.3); border-radius: 8px; padding: 4px 8px; margin-bottom: 6px; text-align: center; direction: rtl;">'
                            '<span style="color: #991b1b; font-weight: 800; font-size: 11px;">لم يتم تسجيل الحضور</span>'
                            '</div>',
                            unsafe_allow_html=True,
                        )
                    # مسار المنصة الكامل: يكفي وجود محاضرة بالجدول — لا يشترط رابط مجمّع
                    can_launch = bool(academic_id) and has_lecture and status != "قادمة"
                    if status == "قادمة":
                        st.button(
                            "المحاضرة قادمة",
                            disabled=True,
                            key=f"teams_upcoming_{idx}",
                        )
                    elif can_launch:
                        if st.button(
                            "الانضمام إلى اللقاء",
                            type="primary",
                            key=f"teams_join_{idx}_{academic_id}",
                        ):
                            try:
                                process_id = spawn_join_process(
                                    academic_id=academic_id,
                                    view_url=page_url,
                                    join_php_url=join_php,
                                    target_day=day_lbl or join_day,
                                    target_shift=shift_lbl or join_shift,
                                )
                                st.success(
                                    f"بدأ تشغيل متصفح {name} (العملية {process_id}). "
                                    "تُسجّل نتيجة فتح المنصة وTeams محليًا."
                                )
                                st.caption(str(TEAMS_LAUNCH_LOG))
                                push_op("انضمام تيمز", f"{name} · {course} · {shift_lbl or join_shift}")
                            except Exception as exc:
                                st.error(f"تعذر فتح الانضمام: {exc}")
                    else:
                        st.button(
                            "لا توجد محاضرة",
                            disabled=True,
                            key=f"teams_no_link_{idx}",
                        )
                        if has_lecture:
                            st.caption("يوجد محاضرة لهذا الطالب")
                st.divider()

        with st.container(border=True):
            st.markdown("#### جدول التفاصيل")
            show_table(details_df, 360)

    if has_report:
        with st.container(border=True):
            st.markdown("#### التقرير")
            show_table(report_df, 360)
            export_df = report_df.copy()
            if isinstance(details_df, pd.DataFrame) and not details_df.empty:
                export_df.attrs["meeting_details"] = details_df
            st.download_button(
                "تنزيل تقرير محاضرات التيمز",
                data=dataframe_to_excel_bytes(export_df, "محاضرات التيمز"),
                file_name="تقرير_محاضرات_التيمز.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
            )


def page_log() -> None:
    render_section("هذه الجلسة", "العمليات التي شغّلتها من اللوحة منذ فتحها.")
    ops = st.session_state.get("ops") or []
    if ops:
        show_table(pd.DataFrame(ops), 360)
    else:
        render_empty_state("لا توجد عمليات بعد", "أي سحب للجداول أو فحص للواجبات سيظهر هنا.")

    render_section("سجل الملف", "آخر الأسطر من jazan_automation.log، وفيها تفاصيل الدخول والسحب.")
    st.code(read_log_tail(), language="text")


def main() -> None:
    ensure_session()
    pending_page = st.session_state.pop("navigation_target", None)
    if pending_page in PAGES:
        st.session_state.navigation_page = pending_page
    with st.sidebar:
        st.markdown(
            f"""
            <div class="sidebar-brand">
                <div class="sidebar-brand-top">
                    {'<img src="' + LOGO_DATA_URI + '" alt="Jazan University">' if LOGO_DATA_URI else ''}
                    <div>
                        <strong>لوحة التحكم</strong>
                        <span>جامعة جازان</span>
                    </div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        page = st.radio(
            "الصفحات",
            PAGES,
            label_visibility="collapsed",
            key="navigation_page",
        )
        st.divider()
        st.markdown("### ملف الطلاب")
        uploaded = st.file_uploader("استبدال ملف ابوبكر", type=["xlsx"])
        if STUDENTS_FILE.exists() and uploaded is None:
            st.caption("الملف المستخدم الآن: ابوبكر.xlsx")
        elif uploaded is not None:
            st.caption(f"الملف المستخدم الآن: {uploaded.name}")
        st.divider()
        st.markdown("### ضبط التشغيل")
        st.toggle("تشغيل المتصفح في الخلفية", value=True, key="run_headless")
        st.caption("محاضرات التيمز: بروفايل → جامعة → خدمات → LMS → لقاء الفترة → Teams مع إبقاء النافذة.")
        driver_ready = (BASE_DIR / "chromedriver.exe").exists()
        st.caption("مشغّل Chrome جاهز." if driver_ready else "ضع chromedriver.exe بجانب اللوحة قبل السحب.")

    render_hero(page)

    try:
        students_df, source_name = load_active_students(uploaded)
    except Exception as exc:
        st.error(f"تعذر قراءة ملف الطلاب: {exc}")
        return

    if students_df is None:
        render_empty_state(
            "ارفع ملف الطلاب",
            "ضع ملف ابوبكر.xlsx بجانب اللوحة، أو ارفعه من الشريط الجانبي.",
        )
        return

    for column in students_df.columns:
        students_df[column] = students_df[column].map(clean_value)
    students_df = students_df.fillna("")

    missing = validate_columns(students_df)
    if missing:
        st.error("ملف الطلاب لا يحتوي على الأعمدة المطلوبة: " + "، ".join(missing))
        return

    if not st.session_state.get("boot_logged"):
        push_op(
            "فتح اللوحة",
            f"{source_name}: {len(students_df)} طالب، والجداول المحفوظة: {len(st.session_state.schedules)}",
        )
        st.session_state.boot_logged = True

    merged_df = ensure_merged(students_df, source_name)

    if page == "الرئيسية":
        page_home(students_df, source_name, merged_df)
    elif page == "التشيك الشامل لكل المواد":
        page_comprehensive_check(students_df, merged_df)
    elif page == "الطلاب":
        page_students(students_df)
    elif page == "الجداول والتوزيع":
        page_schedules(students_df, merged_df)
    elif page == "التحضير الأسبوعي":
        page_attendance(students_df, merged_df)
    elif page == "فحص الواجبات":
        page_assignments(students_df, merged_df)
    elif page == "فحص الاختبارات":
        page_quizzes(students_df)
    elif page == "محاضرات التيمز":
        page_teams_meetings(students_df, merged_df)
    else:
        page_log()


main()
