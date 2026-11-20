# -*- coding: utf-8 -*-
"""Student selection and truthful coverage reporting for assessment scans."""
from __future__ import annotations

from collections import defaultdict, deque
from typing import Any, Mapping

import pandas as pd


SCAN_SELECTION_REPRESENTATIVE = "ممثل واحد لكل شعبة"
SCAN_SELECTION_ALL = "جميع الطلاب"
SCAN_SELECTION_ENDPOINTS = "الأول والأخير من كل شعبة"
SCAN_SELECTION_MODES = (
    SCAN_SELECTION_REPRESENTATIVE,
    SCAN_SELECTION_ALL,
    SCAN_SELECTION_ENDPOINTS,
)


def _clean(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def student_record_key(record: Mapping[str, Any] | pd.Series) -> tuple[str, str]:
    section = _clean(record.get("الشعبة", ""))
    identifier = next(
        (
            _clean(record.get(column, ""))
            for column in (
                "الرقم الجامعي",
                "الرقم الاكاديمي",
                "رقم الهوية",
                "اسم الطالب",
            )
            if _clean(record.get(column, ""))
        ),
        "",
    )
    return section, identifier


def select_students_for_scan(
    students: pd.DataFrame,
    selection_mode: str,
) -> pd.DataFrame:
    if students.empty or "الشعبة" not in students.columns:
        return students.copy().reset_index(drop=True)
    if selection_mode == SCAN_SELECTION_ALL:
        return students.copy().reset_index(drop=True)

    has_major = "التخصص" in students.columns
    positions_by_section: dict[tuple, list[int]] = defaultdict(list)
    for position in range(len(students)):
        row = students.iloc[position]
        section = _clean(row.get("الشعبة", ""))
        major = _clean(row.get("التخصص", "")) if has_major else ""
        key = (section, major) if has_major else (section,)
        positions_by_section[key].append(position)

    def group_sort_key(key: tuple) -> tuple:
        section = key[0]
        sec_sort = (0, int(section)) if section.isdigit() else (1, section)
        return (sec_sort, key[1]) if len(key) > 1 else (sec_sort,)

    selected_positions: list[int] = []
    for group_key in sorted(positions_by_section, key=group_sort_key):
        positions = positions_by_section[group_key]
        selected_positions.append(positions[0])
        if selection_mode == SCAN_SELECTION_ENDPOINTS and positions[-1] != positions[0]:
            selected_positions.append(positions[-1])

    return students.iloc[selected_positions].copy().reset_index(drop=True)


def section_scan_plan(
    students: pd.DataFrame,
    selection_mode: str,
) -> list[tuple[str, pd.DataFrame, pd.DataFrame]]:
    """Return (section, full section roster, ordered accounts to actually inspect)."""
    if students.empty or "الشعبة" not in students.columns:
        return []

    has_major = "التخصص" in students.columns
    positions_by_section: dict[tuple, list[int]] = defaultdict(list)
    for position in range(len(students)):
        row = students.iloc[position]
        section = _clean(row.get("الشعبة", ""))
        major = _clean(row.get("التخصص", "")) if has_major else ""
        key = (section, major) if has_major else (section,)
        positions_by_section[key].append(position)

    def group_sort_key(key: tuple) -> tuple:
        section = key[0]
        sec_sort = (0, int(section)) if section.isdigit() else (1, section)
        return (sec_sort, key[1]) if len(key) > 1 else (sec_sort,)

    plan = []
    for group_key in sorted(positions_by_section, key=group_sort_key):
        section = group_key[0]
        positions = positions_by_section[group_key]
        section_students = students.iloc[positions].copy().reset_index(drop=True)
        if selection_mode == SCAN_SELECTION_ENDPOINTS:
            scan_positions = [0]
            if len(positions) > 1:
                scan_positions.append(len(positions) - 1)
        elif selection_mode == SCAN_SELECTION_REPRESENTATIVE:
            scan_positions = [0]
        else:
            scan_positions = list(range(len(positions)))
        scan_students = section_students.iloc[scan_positions].copy().reset_index(drop=True)
        plan.append((section, section_students, scan_students))
    return plan


def build_scan_coverage_report(
    roster: pd.DataFrame,
    scan_report: pd.DataFrame,
    selection_mode: str,
) -> pd.DataFrame:
    columns = [
        "اسم الطالب",
        "الرقم الجامعي",
        "الشعبة",
        "حالة الدخول",
        "حالة الفحص",
    ]
    if roster.empty:
        return pd.DataFrame(columns=columns)

    results_by_key: dict[tuple[str, str], deque[dict[str, Any]]] = defaultdict(deque)
    for _, result in scan_report.iterrows():
        results_by_key[student_record_key(result)].append(result.to_dict())

    rows: list[dict[str, str]] = []
    for _, student in roster.iterrows():
        key = student_record_key(student)
        if results_by_key[key]:
            result = results_by_key[key].popleft()
            rows.append(
                {
                    "اسم الطالب": _clean(student.get("اسم الطالب", "")),
                    "الرقم الجامعي": _clean(student.get("الرقم الجامعي", "")),
                    "الشعبة": _clean(student.get("الشعبة", "")),
                    "حالة الدخول": _clean(result.get("حالة الدخول", "")),
                    "حالة الفحص": _clean(result.get("حالة الفحص", "")),
                }
            )
            continue

        has_login_id = any(
            _clean(student.get(column, ""))
            for column in ("البريد الإلكتروني", "رقم الهوية", "الرقم الجامعي", "الرقم الاكاديمي")
        )
        has_password = bool(_clean(student.get("كلمة المرور", "")))
        not_scanned_reason = (
            "لم يُفحص: بيانات الدخول غير مكتملة"
            if not has_login_id or not has_password
            else f"لم يُفحص ضمن خيار «{selection_mode}»"
        )
        rows.append(
            {
                "اسم الطالب": _clean(student.get("اسم الطالب", "")),
                "الرقم الجامعي": _clean(student.get("الرقم الجامعي", "")),
                "الشعبة": _clean(student.get("الشعبة", "")),
                "حالة الدخول": "لم يُفحص",
                "حالة الفحص": not_scanned_reason,
            }
        )

    return pd.DataFrame(rows, columns=columns)
