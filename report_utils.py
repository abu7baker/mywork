# -*- coding: utf-8 -*-
"""Utilities for combining section-level report results."""
from __future__ import annotations

import pandas as pd


def _clean_value(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def _concat_without_attrs(frames: list[pd.DataFrame]) -> pd.DataFrame:
    clean_frames = []
    for frame in frames:
        clean_frame = frame.copy()
        clean_frame.attrs = {}
        clean_frames.append(clean_frame)
    return pd.concat(clean_frames, ignore_index=True)


def merge_section_reports(
    previous: pd.DataFrame,
    update: pd.DataFrame,
    details_attribute: str,
    section_column: str = "الشعبة",
) -> pd.DataFrame:
    if previous is None or previous.empty:
        return update.copy()
    if update is None or update.empty:
        return previous.copy()

    updated_sections = set(update.get(section_column, pd.Series(dtype=str)).map(_clean_value))
    section_values = previous.get(
        section_column,
        pd.Series(index=previous.index, dtype=str),
    ).map(_clean_value)
    kept_report = previous[~section_values.isin(updated_sections)]
    merged = _concat_without_attrs([kept_report, update])

    old_details = previous.attrs.get(details_attribute)
    new_details = update.attrs.get(details_attribute)
    if isinstance(old_details, pd.DataFrame) and isinstance(new_details, pd.DataFrame):
        if not old_details.empty and section_column in old_details.columns:
            old_section_values = old_details[section_column].map(_clean_value)
            old_details = old_details[~old_section_values.isin(updated_sections)]
        merged.attrs[details_attribute] = _concat_without_attrs([old_details, new_details])
    elif isinstance(new_details, pd.DataFrame):
        merged.attrs[details_attribute] = new_details.copy()
    return merged


def _student_key(record: pd.Series | dict[str, object]) -> tuple[str, str]:
    section = _clean_value(record.get("الشعبة", ""))
    identity = next(
        (
            _clean_value(record.get(column, ""))
            for column in (
                "الرقم الجامعي",
                "الرقم الاكاديمي",
                "رقم الهوية",
                "اسم الطالب",
            )
            if _clean_value(record.get(column, ""))
        ),
        "",
    )
    return section, identity


def merge_student_reports(
    previous: pd.DataFrame,
    update: pd.DataFrame,
    details_attribute: str,
) -> pd.DataFrame:
    if previous is None or previous.empty:
        return update.copy()
    if update is None or update.empty:
        return previous.copy()

    updated_students = {
        _student_key(row)
        for _, row in update.iterrows()
    }
    kept_report = previous[
        ~previous.apply(lambda row: _student_key(row) in updated_students, axis=1)
    ]
    merged = _concat_without_attrs([kept_report, update])

    old_details = previous.attrs.get(details_attribute)
    new_details = update.attrs.get(details_attribute)
    if isinstance(old_details, pd.DataFrame) and isinstance(new_details, pd.DataFrame):
        if not old_details.empty:
            old_details = old_details[
                ~old_details.apply(
                    lambda row: _student_key(row) in updated_students,
                    axis=1,
                )
            ]
        merged.attrs[details_attribute] = _concat_without_attrs([old_details, new_details])
    elif isinstance(new_details, pd.DataFrame):
        merged.attrs[details_attribute] = new_details.copy()
    return merged
