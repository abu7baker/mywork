# -*- coding: utf-8 -*-
"""
Luxury RTL Results View for Jazan University Dashboard.
Provides modern, card-based, ultra-organized visual presentation
inspired by top-tier enterprise platforms.
"""
from __future__ import annotations

import html
import io
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st


LUXURY_CSS = """
<style>
/* 1. Global RTL Enforcement */
.comp-wrapper {
    direction: rtl !important;
    text-align: right !important;
    font-family: 'Tajawal', sans-serif !important;
}

/* 2. Stat / KPI Cards */
.kpi-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 16px;
    margin-bottom: 24px;
    direction: rtl;
}

.kpi-card {
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 16px;
    padding: 18px 20px;
    box-shadow: 0 4px 14px rgba(0, 0, 0, 0.03);
    transition: transform 0.2s ease, box-shadow 0.2s ease;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    direction: rtl;
    text-align: right;
}

.kpi-card:hover {
    transform: translateY(-2px);
    box-shadow: 0 8px 20px rgba(0, 0, 0, 0.06);
}

.kpi-title {
    font-size: 13px;
    font-weight: 700;
    color: #64748b;
    margin-bottom: 8px;
    display: flex;
    align-items: center;
    gap: 8px;
}

.kpi-value {
    font-size: 26px;
    font-weight: 900;
    color: #0f172a;
    line-height: 1.2;
}

.kpi-sub {
    font-size: 12px;
    font-weight: 700;
    margin-top: 6px;
}

.kpi-sub.success { color: #10b981; }
.kpi-sub.warning { color: #f59e0b; }
.kpi-sub.danger { color: #ef4444; }
.kpi-sub.info { color: #3b82f6; }

/* 3. Live HUD Box */
.hud-box {
    background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
    border-radius: 18px;
    padding: 22px 24px;
    color: #ffffff;
    box-shadow: 0 10px 25px rgba(15, 23, 42, 0.2);
    margin-bottom: 24px;
    direction: rtl;
    text-align: right;
}

.hud-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 16px;
    flex-wrap: wrap;
    gap: 12px;
}

.hud-title {
    font-size: 17px;
    font-weight: 900;
    display: flex;
    align-items: center;
    gap: 10px;
}

.hud-progress-wrap {
    background: rgba(255, 255, 255, 0.12);
    border-radius: 12px;
    height: 12px;
    overflow: hidden;
    margin-bottom: 14px;
    position: relative;
}

.hud-progress-bar {
    height: 100%;
    background: linear-gradient(90deg, #10b981, #3b82f6);
    border-radius: 12px;
    transition: width 0.3s ease;
}

.hud-stats-row {
    display: flex;
    gap: 20px;
    flex-wrap: wrap;
    font-size: 13px;
    font-weight: 700;
    color: #94a3b8;
}

.hud-stat-item b {
    color: #ffffff;
    font-weight: 900;
    margin-inline-start: 4px;
}

/* Scrollable HUD List */
.hud-scroll-list::-webkit-scrollbar {
    width: 6px;
}
.hud-scroll-list::-webkit-scrollbar-track {
    background: rgba(255, 255, 255, 0.05);
    border-radius: 8px;
}
.hud-scroll-list::-webkit-scrollbar-thumb {
    background: rgba(56, 189, 248, 0.4);
    border-radius: 8px;
}
.hud-scroll-list::-webkit-scrollbar-thumb:hover {
    background: rgba(56, 189, 248, 0.8);
}

/* 4. Student Luxury Cards */
.student-card {
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 16px;
    padding: 20px;
    margin-bottom: 16px;
    box-shadow: 0 2px 10px rgba(0, 0, 0, 0.02);
    transition: all 0.2s ease;
    direction: rtl;
    text-align: right;
}

.student-card:hover {
    box-shadow: 0 6px 18px rgba(0, 0, 0, 0.06);
    border-color: #cbd5e1;
}

.student-card.has-pending {
    border-inline-start: 5px solid #f59e0b;
}

.student-card.all-done {
    border-inline-start: 5px solid #10b981;
}

.student-card.has-error {
    border-inline-start: 5px solid #ef4444;
}

.card-top {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
    margin-bottom: 14px;
    padding-bottom: 12px;
    border-bottom: 1px solid #f1f5f9;
}

.student-ident {
    display: flex;
    align-items: center;
    gap: 12px;
}

.student-avatar {
    width: 44px;
    height: 44px;
    border-radius: 12px;
    background: linear-gradient(135deg, #0b4f43 0%, #073f35 100%);
    color: #ffffff;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 17px;
    font-weight: 900;
    flex-shrink: 0;
}

.student-avatar.quiz-avatar {
    background: linear-gradient(135deg, #4f0b4b 0%, #3f073b 100%);
}

.student-avatar.assign-avatar {
    background: linear-gradient(135deg, #0b2c4f 0%, #071f3f 100%);
}

.student-names {
    display: flex;
    flex-direction: column;
}

.student-name {
    font-size: 16px;
    font-weight: 900;
    color: #0f172a;
    line-height: 1.3;
}

.student-meta {
    font-size: 12px;
    font-weight: 700;
    color: #64748b;
    display: flex;
    gap: 10px;
    margin-top: 3px;
    flex-wrap: wrap;
}

.card-pill-row {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    margin-bottom: 12px;
}

.pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 12px;
    border-radius: 20px;
    font-size: 12px;
    font-weight: 800;
}

.pill-green {
    background: #ecfdf5;
    color: #059669;
    border: 1px solid #a7f3d0;
}

.pill-amber {
    background: #fffbeb;
    color: #d97706;
    border: 1px solid #fde68a;
}

.pill-red {
    background: #fef2f2;
    color: #dc2626;
    border: 1px solid #fecaca;
}

.pill-purple {
    background: #f5f3ff;
    color: #7c3aed;
    border: 1px solid #ddd6fe;
}

.pill-blue {
    background: #eff6ff;
    color: #2563eb;
    border: 1px solid #bfdbfe;
}

.pill-gray {
    background: #f8fafc;
    color: #475569;
    border: 1px solid #e2e8f0;
}

.pill-teal {
    background: #f0fdfa;
    color: #0d9488;
    border: 1px solid #99f6e4;
}

/* Activity Items */
.activity-box {
    margin-top: 10px;
    padding: 10px 14px;
    border-radius: 10px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
    font-size: 13px;
    font-weight: 700;
}

.activity-pending {
    background: #fffbeb;
    border: 1px solid #fde68a;
    color: #92400e;
}

.activity-submitted {
    background: #ecfdf5;
    border: 1px solid #a7f3d0;
    color: #065f46;
}

.activity-quiz {
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    color: #334155;
}

.action-link-btn {
    background: #0f172a;
    color: #ffffff !important;
    text-decoration: none;
    padding: 5px 14px;
    border-radius: 8px;
    font-size: 12px;
    font-weight: 800;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    transition: background 0.2s ease;
}

.action-link-btn:hover {
    background: #334155;
}

/* 5. Custom Table RTL */
.clean-table-wrap {
    overflow-x: auto;
    direction: rtl;
    border-radius: 14px;
    border: 1px solid #e2e8f0;
    background: #ffffff;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.02);
}

.clean-table {
    width: 100%;
    border-collapse: collapse;
    direction: rtl;
    text-align: right;
    font-size: 13.5px;
    font-family: 'Tajawal', sans-serif;
}

.clean-table th {
    background: #f8fafc;
    color: #334155;
    font-weight: 900;
    padding: 12px 16px;
    border-bottom: 2px solid #e2e8f0;
    white-space: nowrap;
    text-align: right;
}

.clean-table td {
    padding: 12px 16px;
    border-bottom: 1px solid #f1f5f9;
    color: #1e293b;
    font-weight: 600;
    text-align: right;
    vertical-align: middle;
}

.clean-table tr:hover td {
    background: #f8fafc;
}

/* 6. Section divider */
.luxury-section-header {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 14px 0 10px;
    border-bottom: 2px solid #e2e8f0;
    margin-bottom: 16px;
    direction: rtl;
}

.luxury-section-header .lsh-icon {
    font-size: 20px;
}

.luxury-section-header .lsh-title {
    font-size: 17px;
    font-weight: 900;
    color: #0f172a;
}

.luxury-section-header .lsh-badge {
    background: #f1f5f9;
    color: #475569;
    border-radius: 20px;
    padding: 2px 10px;
    font-size: 12px;
    font-weight: 800;
    margin-inline-start: auto;
}

/* 7. Summary row strip */
.summary-strip {
    background: linear-gradient(135deg, #f8fafc 0%, #f1f5f9 100%);
    border: 1px solid #e2e8f0;
    border-radius: 12px;
    padding: 14px 18px;
    direction: rtl;
    text-align: right;
    margin-bottom: 16px;
    font-size: 13px;
    color: #334155;
    font-weight: 700;
    display: flex;
    gap: 16px;
    flex-wrap: wrap;
    align-items: center;
}

.summary-strip .strip-item b {
    color: #0f172a;
    font-weight: 900;
    margin-inline-start: 4px;
}
</style>
"""


def clean_html(raw_html: str) -> str:
    """Removes leading and trailing indentation from every line so Markdown parsers never treat HTML as indented code blocks."""
    return "\n".join(line.strip() for line in raw_html.splitlines() if line.strip())


def render_live_hud_html(
    current: int,
    total: int,
    last_student_name: str,
    last_section: str,
    last_time: float,
    start_time: float,
    recent_students: List[Dict[str, Any]],
    hud_title: str = "⚡ جاري الفحص الشامل لكافة المقررات الدراسية",
    badge_label: str = "مباشر بدون متصفح",
) -> str:
    """Generates the luxury live progress HUD in HTML."""
    pct = int((current / total) * 100) if total else 0
    elapsed = time.time() - start_time
    avg_speed = elapsed / current if current > 0 else 0
    rem_seconds = avg_speed * (total - current)
    rem_min = int(rem_seconds // 60)
    rem_sec = int(rem_seconds % 60)

    # Build recent cards snippet (all students checked so far, newest first)
    recent_cards = []
    for r in reversed(recent_students):
        name = html.escape(str(r.get("اسم الطالب", "")))
        sec = html.escape(str(r.get("الشعبة", "")))
        t_sec = r.get("زمن الفحص (ثانية)", 0)
        n_sub = r.get("عدد الواجبات المسلّمة", 0)
        n_pend = r.get("واجبات تحتاج إلى تسليم", r.get("عدد الواجبات المعلقة", 0))
        n_quiz = r.get("اختبارات منجزة", 0)

        recent_cards.append(
            f"""
            <div style="background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.12); border-radius: 12px; padding: 10px 14px; margin-top: 8px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap;">
                <div>
                    <span style="font-weight: 900; font-size: 14px; color: #fff;">{name}</span>
                    <span style="font-size: 11px; color: #94a3b8; margin-inline-start: 8px;">شعبة {sec}</span>
                </div>
                <div style="display: flex; gap: 6px; align-items: center; font-size: 11.5px; font-weight: 800;">
                    <span style="background: rgba(16,185,129,0.2); color: #34d399; padding: 2px 8px; border-radius: 12px;">✅ {n_sub} مسلّم</span>
                    {"<span style='background: rgba(245,158,11,0.2); color: #fbbf24; padding: 2px 8px; border-radius: 12px;'>⚠️ " + str(n_pend) + " يحتاج إلى تسليم</span>" if n_pend > 0 else ""}
                    <span style="background: rgba(124,58,237,0.2); color: #a78bfa; padding: 2px 8px; border-radius: 12px;">🎯 {n_quiz} كويز</span>
                    <span style="color: #cbd5e1; font-size: 11px;">⏱️ {t_sec}ث</span>
                </div>
            </div>
            """
        )

    recent_html = "".join(recent_cards)

    return clean_html(f"""
    <div class="hud-box">
        <div class="hud-header">
            <div class="hud-title">
                <span>{hud_title}</span>
                <span style="background: rgba(16,185,129,0.2); color: #34d399; border: 1px solid rgba(16,185,129,0.4); padding: 3px 12px; border-radius: 20px; font-size: 12px;">{badge_label}</span>
            </div>
            <div style="font-size: 18px; font-weight: 900; color: #38bdf8;">
                {pct}% ({current} من أصل {total} طالب)
            </div>
        </div>

        <div class="hud-progress-wrap">
            <div class="hud-progress-bar" style="width: {pct}%;"></div>
        </div>

        <div class="hud-stats-row">
            <div class="hud-stat-item">المنجز: <b>{current} طالب</b></div>
            <div class="hud-stat-item">المتبقي: <b>{total - current} طالب</b></div>
            <div class="hud-stat-item">الوقت المنقضي: <b>{int(elapsed // 60)}د {int(elapsed % 60)}ث</b></div>
            <div class="hud-stat-item">الوقت المتبقي تقديرياً: <b>{rem_min}د {rem_sec}ث</b></div>
            <div class="hud-stat-item">السرعة: <b>{avg_speed:.1f}ث / طالب</b></div>
        </div>

        <div style="margin-top: 14px; display: flex; justify-content: space-between; align-items: center;">
            <span style="font-size: 12.5px; color: #94a3b8; font-weight: 800;">
                قائمة الطلاب المفحوصين ({current} طالب) — مرّر للأسفل لرؤية الجميع:
            </span>
            <span style="font-size: 11px; color: #38bdf8; background: rgba(56,189,248,0.12); border: 1px solid rgba(56,189,248,0.3); padding: 2px 10px; border-radius: 12px; font-weight: 800;">
                📜 تمرير للأسفل (Scroll)
            </span>
        </div>
        <div class="hud-scroll-list" style="max-height: 270px; overflow-y: auto; overflow-x: hidden; padding-inline-end: 6px; margin-top: 8px;">
            {recent_html}
        </div>
    </div>
    """)


def render_live_hud_simple(
    current: int,
    total: int,
    start_time: float,
    recent_students: List[Dict[str, Any]],
    hud_title: str = "⚡ جاري الفحص",
    badge_label: str = "قيد التنفيذ",
) -> str:
    """Simple HUD without assignment/quiz counts — for assignment or quiz page scanning."""
    pct = int((current / total) * 100) if total else 0
    elapsed = time.time() - start_time
    avg_speed = elapsed / current if current > 0 else 0
    rem_seconds = avg_speed * (total - current)
    rem_min = int(rem_seconds // 60)
    rem_sec = int(rem_seconds % 60)

    recent_cards = []
    for r in reversed(recent_students):
        name = html.escape(str(r.get("اسم الطالب", "")))
        sec = html.escape(str(r.get("الشعبة", "")))
        t_sec = r.get("زمن الفحص (ثانية)", "")
        status = html.escape(str(r.get("حالة الفحص", r.get("حالة الدخول", ""))))
        is_ok = "نجح" in status or "✅" in status or "لا يوجد" in status
        is_pending = "واجب" in status or "معلق" in status or "متاح" in status or "تسليم" in status
        badge_color = "#34d399" if is_ok else ("#fbbf24" if is_pending else "#94a3b8")
        badge_bg = "rgba(16,185,129,0.2)" if is_ok else ("rgba(245,158,11,0.2)" if is_pending else "rgba(148,163,184,0.15)")
        status_icon = "✅" if is_ok else ("⚠️" if is_pending else "🔄")

        recent_cards.append(
            f"""
            <div style="background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.1); border-radius: 10px; padding: 9px 14px; margin-top: 7px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap;">
                <div>
                    <span style="font-weight: 900; font-size: 13.5px; color: #fff;">{name}</span>
                    <span style="font-size: 11px; color: #94a3b8; margin-inline-start: 8px;">شعبة {sec}</span>
                </div>
                <div style="display: flex; gap: 6px; align-items: center; font-size: 11.5px; font-weight: 800;">
                    <span style="background: {badge_bg}; color: {badge_color}; padding: 2px 10px; border-radius: 12px;">{status_icon} {status}</span>
                    <span style="color: #cbd5e1; font-size: 11px;">⏱️ {t_sec}ث</span>
                </div>
            </div>
            """
        )

    recent_html = "".join(recent_cards)

    return clean_html(f"""
    <div class="hud-box">
        <div class="hud-header">
            <div class="hud-title">
                <span>{hud_title}</span>
                <span style="background: rgba(59,130,246,0.2); color: #60a5fa; border: 1px solid rgba(59,130,246,0.4); padding: 3px 12px; border-radius: 20px; font-size: 12px;">{badge_label}</span>
            </div>
            <div style="font-size: 18px; font-weight: 900; color: #38bdf8;">
                {pct}% &nbsp; ({current} / {total})
            </div>
        </div>

        <div class="hud-progress-wrap">
            <div class="hud-progress-bar" style="width: {pct}%;"></div>
        </div>

        <div class="hud-stats-row">
            <div class="hud-stat-item">المنجز: <b>{current} طالب</b></div>
            <div class="hud-stat-item">المتبقي: <b>{total - current}</b></div>
            <div class="hud-stat-item">الوقت المنقضي: <b>{int(elapsed // 60)}د {int(elapsed % 60)}ث</b></div>
            <div class="hud-stat-item">متبقي تقديرياً: <b>{rem_min}د {rem_sec}ث</b></div>
            <div class="hud-stat-item">السرعة: <b>{avg_speed:.1f}ث/طالب</b></div>
        </div>

        <div style="margin-top: 14px; display: flex; justify-content: space-between; align-items: center;">
            <span style="font-size: 12.5px; color: #94a3b8; font-weight: 800;">
                قائمة الطلاب المفحوصين ({current} طالب) — مرّر للأسفل لرؤية الجميع:
            </span>
            <span style="font-size: 11px; color: #38bdf8; background: rgba(56,189,248,0.12); border: 1px solid rgba(56,189,248,0.3); padding: 2px 10px; border-radius: 12px; font-weight: 800;">
                📜 تمرير للأسفل (Scroll)
            </span>
        </div>
        <div class="hud-scroll-list" style="max-height: 270px; overflow-y: auto; overflow-x: hidden; padding-inline-end: 6px; margin-top: 8px;">
            {recent_html}
        </div>
    </div>
    """)


def render_student_card_top(row: pd.Series | Dict[str, Any], idx: int) -> str:
    """Renders the luxury header, identification, badges, and pills for a student card."""
    name = html.escape(str(row.get("اسم الطالب", "طالب")))
    acad_id = html.escape(str(row.get("الرقم الجامعي", "")))
    nat_id = html.escape(str(row.get("رقم الهوية", "")))
    sec = html.escape(str(row.get("الشعبة", "")))
    major = html.escape(str(row.get("التخصص", "")))
    elapsed = row.get("زمن الفحص (ثانية)", 0)

    n_sub = int(row.get("عدد الواجبات المسلّمة", 0))
    n_pend = int(row.get("واجبات تحتاج إلى تسليم", row.get("عدد الواجبات المعلقة", 0)) or 0)
    n_quiz_fin = int(row.get("اختبارات منجزة", 0))
    n_quiz_avail = int(row.get("اختبارات متاحة", 0))

    has_pending = n_pend > 0 or n_quiz_avail > 0

    return clean_html(f"""
    <div style="direction: rtl; text-align: right; width: 100%;">
        <div class="card-top" style="margin-bottom: 12px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;">
            <div class="student-ident">
                <div class="student-avatar">{idx}</div>
                <div class="student-names">
                    <span class="student-name">{name}</span>
                    <div class="student-meta">
                        <span>🆔 الهوية: <b>{nat_id}</b></span>
                        <span>🎓 الجامعي: <b>{acad_id}</b></span>
                        <span>📌 شعبة: <b>{sec}</b></span>
                        <span>📚 التخصص: <b>{major}</b></span>
                    </div>
                </div>
            </div>
            <div style="display: flex; align-items: center; gap: 8px;">
                <span class="pill pill-gray">⏱️ {elapsed} ثانية</span>
                <span class="pill {'pill-green' if not has_pending else 'pill-amber'}">
                    {'🟢 مكتمل تماماً' if not has_pending else '⚠️ لديه واجبات تحتاج إلى تسليم'}
                </span>
            </div>
        </div>

        <div class="card-pill-row" style="margin-bottom: 4px;">
            <span class="pill pill-green">🟢 {n_sub} واجب مسلّم</span>
            {"<span class='pill pill-amber'>⚠️ " + str(n_pend) + " يحتاج إلى تسليم</span>" if n_pend > 0 else ""}
            <span class="pill pill-purple">🎯 {n_quiz_fin} كويز منجز</span>
            {"<span class='pill pill-amber'>🔥 " + str(n_quiz_avail) + " كويز متاح</span>" if n_quiz_avail > 0 else ""}
        </div>
    </div>
    """)


def render_student_luxury_card(row: pd.Series | Dict[str, Any], idx: int) -> str:
    """Renders a single student in a full-fledged luxury card (Comprehensive Check)."""
    name = html.escape(str(row.get("اسم الطالب", "طالب")))
    acad_id = html.escape(str(row.get("الرقم الجامعي", "")))
    nat_id = html.escape(str(row.get("رقم الهوية", "")))
    sec = html.escape(str(row.get("الشعبة", "")))
    major = html.escape(str(row.get("التخصص", "")))
    elapsed = row.get("زمن الفحص (ثانية)", 0)

    n_sub = int(row.get("عدد الواجبات المسلّمة", 0))
    n_pend = int(row.get("واجبات تحتاج إلى تسليم", row.get("عدد الواجبات المعلقة", 0)) or 0)
    n_quiz_fin = int(row.get("اختبارات منجزة", 0))
    n_quiz_avail = int(row.get("اختبارات متاحة", 0))

    has_pending = n_pend > 0 or n_quiz_avail > 0
    card_state_class = "has-pending" if has_pending else "all-done"

    assign_rows = row.get("_assignment_rows") or []
    quiz_rows = row.get("_quiz_rows") or []

    # Build Pending Activities HTML
    pending_items_html = []
    for a in assign_rows:
        if not a.get("is_submitted") and clean_val(a.get("حالة التسليم")) != "مسلّمة للتقييم":
            title = html.escape(str(a.get("اسم الواجب", "")))
            cname = html.escape(str(a.get("اسم المادة", "")))
            due = html.escape(str(a.get("تاريخ الاستحقاق", "")))
            url = a.get("رابط الواجب") or a.get("url") or "#"
            pending_items_html.append(
                f"""
                <div class="activity-box activity-pending">
                    <div>
                        <span style="font-weight: 800; color: #b45309;">⚠️ واجب يحتاج إلى تسليم: {title}</span>
                        <div style="font-size: 11px; color: #78350f; margin-top: 2px;">📘 {cname} | موعد التسليم: {due}</div>
                    </div>
                    <div>
                        <a href="{url}" target="_blank" class="action-link-btn" style="background: #d97706;">إضافة تسليم 🚀</a>
                    </div>
                </div>
                """
            )

    for q in quiz_rows:
        if (
            clean_val(q.get("إمكانية المحاولة")) == "نعم"
            and clean_val(q.get("حالة الطالب")) not in {"منجز", "مكتمل", "محاولة مكتملة"}
            and clean_val(q.get("حالة المحاولة")) in {"لم تبدأ محاولة", "لم تبدأ المحاولة", "محاولة غير مكتملة"}
            and not q.get("has_grade")
            and q.get("completed_attempts", 0) == 0
        ):
            title = html.escape(str(q.get("اسم الاختبار", "")))
            cname = html.escape(str(q.get("اسم المادة", "")))
            closes = html.escape(str(q.get("وقت الإغلاق", "")))
            url = q.get("رابط الاختبار") or q.get("url") or "#"
            pending_items_html.append(
                f"""
                <div class="activity-box activity-pending" style="background: #fdf4ff; border-color: #f0abfc; color: #86198f;">
                    <div>
                        <span style="font-weight: 800; color: #86198f;">🎯 كويز متاح للحل: {title}</span>
                        <div style="font-size: 11px; color: #701a75; margin-top: 2px;">📘 {cname} | يغلق: {closes}</div>
                    </div>
                    <div>
                        <a href="{url}" target="_blank" class="action-link-btn" style="background: #9333ea;">بدء الكويز ✍️</a>
                    </div>
                </div>
                """
            )

    pending_section = "".join(pending_items_html) if pending_items_html else (
        """<div style="font-size: 12.5px; color: #10b981; font-weight: 800; margin-top: 8px;">
            ✨ ممتاز! كافة الواجبات والاختبارات منجزة بنجاح وبدون أي واجبات تحتاج إلى تسليم.
        </div>"""
    )

    return clean_html(f"""
    <div class="student-card {card_state_class}">
        <div class="card-top">
            <div class="student-ident">
                <div class="student-avatar">{idx}</div>
                <div class="student-names">
                    <span class="student-name">{name}</span>
                    <div class="student-meta">
                        <span>🆔 الهوية: <b>{nat_id}</b></span>
                        <span>🎓 الجامعي: <b>{acad_id}</b></span>
                        <span>📌 شعبة: <b>{sec}</b></span>
                        <span>📚 التخصص: <b>{major}</b></span>
                    </div>
                </div>
            </div>
            <div style="display: flex; align-items: center; gap: 8px;">
                <span class="pill pill-gray">⏱️ {elapsed} ثانية</span>
                <span class="pill {'pill-green' if not has_pending else 'pill-amber'}">
                    {'🟢 مكتمل تماماً' if not has_pending else '⚠️ لديه واجبات تحتاج إلى تسليم'}
                </span>
            </div>
        </div>

        <div class="card-pill-row">
            <span class="pill pill-green">🟢 {n_sub} واجب مسلّم</span>
            {"<span class='pill pill-amber'>⚠️ " + str(n_pend) + " يحتاج إلى تسليم</span>" if n_pend > 0 else ""}
            <span class="pill pill-purple">🎯 {n_quiz_fin} كويز منجز</span>
            {"<span class='pill pill-amber'>🔥 " + str(n_quiz_avail) + " كويز متاح</span>" if n_quiz_avail > 0 else ""}
        </div>

        <div style="border-top: 1px dashed #e2e8f0; padding-top: 10px; margin-top: 8px;">
            {pending_section}
        </div>
    </div>
    """)


def render_assignment_result_card(row: pd.Series | Dict[str, Any], idx: int) -> str:
    """Renders a luxury card for assignment check result page."""
    name = html.escape(str(row.get("اسم الطالب", "طالب")))
    acad_id = html.escape(str(row.get("الرقم الجامعي", "")))
    nat_id = html.escape(str(row.get("رقم الهوية", "")))
    sec = html.escape(str(row.get("الشعبة", "")))
    login_st = clean_val(row.get("حالة الدخول", ""))
    check_st = clean_val(row.get("حالة الفحص", ""))
    has_assign = clean_val(row.get("يوجد واجبات", "")) == "نعم"
    result_label = clean_val(row.get("نتيجة الطالب", ""))
    elapsed = clean_val(row.get("زمن الفحص (ثانية)", ""))

    # Determine card class
    if "فشل" in login_st or "تعذر" in login_st or "لم يكتمل" in login_st:
        card_class = "has-error"
        status_pill = "<span class='pill pill-red'>❌ تعذر الفحص</span>"
    elif has_assign:
        card_class = "has-pending"
        status_pill = "<span class='pill pill-amber'>⚠️ يحتاج متابعة</span>"
    else:
        card_class = "all-done"
        status_pill = "<span class='pill pill-green'>✅ لا يوجد تسليم مطلوب</span>"

    login_badge_color = "#10b981" if "نجح" in login_st or login_st == "" else ("#f59e0b" if "لم يُفحص" in login_st else "#ef4444")
    login_badge_bg = "rgba(16,185,129,0.1)" if "نجح" in login_st or login_st == "" else ("rgba(245,158,11,0.1)" if "لم يُفحص" in login_st else "rgba(239,68,68,0.1)")

    return clean_html(f"""
    <div class="student-card {card_class}">
        <div class="card-top">
            <div class="student-ident">
                <div class="student-avatar assign-avatar">{idx}</div>
                <div class="student-names">
                    <span class="student-name">{name}</span>
                    <div class="student-meta">
                        <span>🆔 الهوية: <b>{nat_id}</b></span>
                        <span>🎓 الجامعي: <b>{acad_id}</b></span>
                        <span>📌 شعبة: <b>{sec}</b></span>
                    </div>
                </div>
            </div>
            <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
                {f'<span class="pill pill-gray">⏱️ {elapsed}ث</span>' if elapsed else ""}
                {status_pill}
            </div>
        </div>
        <div class="card-pill-row">
            <span style="display:inline-flex; align-items:center; gap:5px; padding:4px 12px; border-radius:20px; font-size:12px; font-weight:800; background:{login_badge_bg}; color:{login_badge_color}; border:1px solid {login_badge_color}22;">
                🔐 {login_st if login_st else "نجح الدخول"}
            </span>
            {f'<span class="pill pill-blue">📋 {check_st}</span>' if check_st and check_st != login_st else ""}
        </div>
    </div>
    """)


def render_quiz_result_card(row: pd.Series | Dict[str, Any], idx: int) -> str:
    """Renders a luxury card for quiz check result page."""
    name = html.escape(str(row.get("اسم الطالب", "طالب")))
    acad_id = html.escape(str(row.get("الرقم الجامعي", "")))
    nat_id = html.escape(str(row.get("رقم الهوية", "")))
    sec = html.escape(str(row.get("الشعبة", "")))
    login_st = clean_val(row.get("حالة الدخول", ""))
    check_st = clean_val(row.get("حالة الفحص", ""))
    n_avail = int(row.get("اختبارات متاحة", 0) or 0)
    n_done = int(row.get("اختبارات مكتملة", 0) or 0)
    elapsed = clean_val(row.get("زمن الفحص (ثانية)", ""))

    if "فشل" in login_st or "تعذر" in login_st or "لم يكتمل" in login_st:
        card_class = "has-error"
        status_pill = "<span class='pill pill-red'>❌ تعذر الفحص</span>"
    elif n_avail > 0:
        card_class = "has-pending"
        status_pill = f"<span class='pill pill-amber'>🔥 {n_avail} كويز متاح</span>"
    else:
        card_class = "all-done"
        status_pill = "<span class='pill pill-green'>✅ لا توجد كويزات متاحة</span>"

    login_badge_color = "#10b981" if "نجح" in login_st or login_st == "" else ("#f59e0b" if "لم يُفحص" in login_st else "#ef4444")
    login_badge_bg = "rgba(16,185,129,0.1)" if "نجح" in login_st or login_st == "" else ("rgba(245,158,11,0.1)" if "لم يُفحص" in login_st else "rgba(239,68,68,0.1)")

    return clean_html(f"""
    <div class="student-card {card_class}">
        <div class="card-top">
            <div class="student-ident">
                <div class="student-avatar quiz-avatar">{idx}</div>
                <div class="student-names">
                    <span class="student-name">{name}</span>
                    <div class="student-meta">
                        <span>🆔 الهوية: <b>{nat_id}</b></span>
                        <span>🎓 الجامعي: <b>{acad_id}</b></span>
                        <span>📌 شعبة: <b>{sec}</b></span>
                    </div>
                </div>
            </div>
            <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
                {f'<span class="pill pill-gray">⏱️ {elapsed}ث</span>' if elapsed else ""}
                {status_pill}
                {f'<span class="pill pill-teal">✔️ {n_done} مكتمل</span>' if n_done > 0 else ""}
            </div>
        </div>
        <div class="card-pill-row">
            <span style="display:inline-flex; align-items:center; gap:5px; padding:4px 12px; border-radius:20px; font-size:12px; font-weight:800; background:{login_badge_bg}; color:{login_badge_color}; border:1px solid {login_badge_color}22;">
                🔐 {login_st if login_st else "نجح الدخول"}
            </span>
            {f'<span class="pill pill-blue">📋 {check_st}</span>' if check_st and check_st != login_st else ""}
        </div>
    </div>
    """)


def render_detail_table(df: pd.DataFrame, columns: list[str]) -> str:
    """Renders a luxury clean RTL HTML table from a DataFrame with selected columns."""
    avail_cols = [c for c in columns if c in df.columns]
    if not avail_cols:
        return ""
    table_html_code = df[avail_cols].to_html(
        index=False, classes="clean-table", border=0, escape=True
    )
    return clean_html(f'<div class="clean-table-wrap">{table_html_code}</div>')


def render_kpi_grid_html(stats: list[dict]) -> str:
    """
    Renders a row of KPI cards as HTML.
    Each dict: {icon, title, value, sub, sub_class}
    sub_class: success | warning | danger | info
    """
    cards = []
    for s in stats:
        icon = html.escape(str(s.get("icon", "")))
        title = html.escape(str(s.get("title", "")))
        value = html.escape(str(s.get("value", "0")))
        sub = html.escape(str(s.get("sub", "")))
        sub_cls = s.get("sub_class", "info")
        cards.append(f"""
        <div class="kpi-card">
            <div class="kpi-title">{icon} {title}</div>
            <div class="kpi-value">{value}</div>
            <div class="kpi-sub {sub_cls}">{sub}</div>
        </div>
        """)
    return clean_html(f'<div class="kpi-grid">{"".join(cards)}</div>')


def clean_val(val: Any) -> str:
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except Exception:
        pass
    if isinstance(val, float) and val.is_integer():
        return str(int(val)).strip()
    return str(val).strip()
