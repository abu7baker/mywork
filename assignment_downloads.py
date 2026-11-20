# -*- coding: utf-8 -*-
"""Download Moodle assignment attachments and organize per-section student copies."""
from __future__ import annotations

import email.message
import hashlib
import http.cookiejar
import re
import shutil
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlunparse
from urllib.request import (
    HTTPRedirectHandler,
    HTTPCookieProcessor,
    Request,
    build_opener,
)

import pandas as pd

from assignment_checker import navigate_to_lms, navigate_to_lms_fast
from jazan_bot import force_close_driver, init_chrome_driver, login_student


PLATFORM_HOST = "platform.jazanu.edu.sa"
MAX_ATTACHMENT_BYTES = 250 * 1024 * 1024


def _text(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(value).strip()


def _attachment_items(value: object) -> list[tuple[str, str]]:
    items = []
    for line in _text(value).splitlines():
        label, separator, url = line.partition("|")
        if not separator:
            url = line
            label = Path(urlparse(url).path).name or "مرفق"
        label, url = label.strip() or "مرفق", url.strip()
        if url:
            items.append((label, url))
    return items


def build_assignment_download_groups(details_df: pd.DataFrame) -> list[dict[str, Any]]:
    if details_df is None or details_df.empty:
        return []
    grouped: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for _, row in details_df.iterrows():
        if not _text(row.get("حالة الفحص", "")).startswith("غير مسلّم"):
            continue
        section = _text(row.get("الشعبة", ""))
        subject = _text(row.get("اسم المادة", "")) or "مادة غير محددة"
        assignment = _text(row.get("اسم الواجب", "")) or "واجب"
        assignment_url = _text(row.get("رابط الواجب", ""))
        key = (section, subject, assignment, assignment_url)
        group = grouped.setdefault(
            key,
            {
                "section": section,
                "subject": subject,
                "assignment": assignment,
                "representative_id": _text(row.get("الرقم الجامعي", "")),
                "attachments": {},
            },
        )
        for label, url in _attachment_items(row.get("رابط التحميل", "")):
            group["attachments"].setdefault(url, label)

    result = []
    for key, group in grouped.items():
        group["key"] = hashlib.sha256(repr(key).encode("utf-8")).hexdigest()[:16]
        attachment_count = len(group["attachments"])
        group["has_attachments"] = bool(attachment_count)
        attachment_label = (
            f"{attachment_count} مرفق" if attachment_count else "لا يوجد مرفق"
        )
        group["label"] = (
            f"شعبة {group['section']} · {group['subject']} · {group['assignment']} "
            f"({attachment_label})"
        )
        group["attachments"] = [
            (label, url) for url, label in group["attachments"].items()
        ]
        result.append(group)
    return result


def safe_path_component(value: object, fallback: str) -> str:
    text = str(value or "").strip()
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    if not text:
        text = fallback
    text = text[:100].rstrip(" .")
    if text.upper() in {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{index}" for index in range(1, 10)),
        *(f"LPT{index}" for index in range(1, 10)),
    }:
        text = f"_{text}"
    return text or fallback


def assignment_package_root(
    root: Path,
    section: object,
    subject: object,
    assignment: object,
) -> Path:
    return (
        Path(root)
        / safe_path_component(f"شعبة {section}", "شعبة غير محددة")
        / safe_path_component(subject, "مادة غير محددة")
        / "الواجبات"
        / safe_path_component(assignment, "واجب")
    )


def _validate_attachment_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if (
        parsed.scheme != "https"
        or parsed.hostname != PLATFORM_HOST
        or not any(
            token in parsed.path.lower()
            for token in ("pluginfile.php", "/mod/resource/view.php", "/mod/folder/view.php")
        )
    ):
        raise ValueError("رابط المرفق غير صالح أو ليس من منصة الجامعة.")
    if "pluginfile.php" in parsed.path.lower():
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        query["forcedownload"] = "1"
        return urlunparse(parsed._replace(query=urlencode(query)))
    return url


def _cookie_jar_from_driver(driver: Any) -> http.cookiejar.CookieJar:
    jar = http.cookiejar.CookieJar()
    for item in driver.get_cookies():
        name = str(item.get("name", ""))
        value = str(item.get("value", ""))
        domain = str(item.get("domain", ""))
        if not name or not domain:
            continue
        expires = item.get("expiry")
        jar.set_cookie(
            http.cookiejar.Cookie(
                version=0,
                name=name,
                value=value,
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=True,
                domain_initial_dot=domain.startswith("."),
                path=item.get("path") or "/",
                path_specified=True,
                secure=bool(item.get("secure")),
                expires=int(expires) if expires else None,
                discard=not bool(expires),
                comment=None,
                comment_url=None,
                rest={"HttpOnly": bool(item.get("httpOnly"))},
                rfc2109=False,
            )
        )
    return jar


class _PlatformRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlparse(newurl)
        if target.scheme != "https" or target.hostname != PLATFORM_HOST:
            raise HTTPError(newurl, code, "رفض التحويل خارج نطاق منصة الجامعة", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _response_filename(headers, url: str) -> str:
    disposition = headers.get("Content-Disposition", "")
    message = email.message.Message()
    if disposition:
        message["content-disposition"] = disposition
        filename = message.get_filename()
        if filename:
            return safe_path_component(Path(unquote(filename)).name, "مرفق")
    fallback = Path(unquote(urlparse(url).path)).name
    return safe_path_component(fallback, "مرفق")


def _unique_path(directory: Path, filename: str) -> Path:
    candidate = directory / filename
    stem, suffix = candidate.stem, candidate.suffix
    index = 2
    while candidate.exists():
        candidate = directory / f"{stem} ({index}){suffix}"
        index += 1
    return candidate


def _open_authenticated_opener(student: pd.Series) -> tuple[Any, Any]:
    driver = init_chrome_driver(headless=True, fast=True, disable_images=True)
    try:
        driver.set_page_load_timeout(25)
        ready = bool(navigate_to_lms_fast(driver) or navigate_to_lms(driver))
        if not ready:
            ready = bool(
                (login_student(driver, student, fast=True) or login_student(driver, student, fast=False))
                and (navigate_to_lms_fast(driver) or navigate_to_lms(driver))
            )
        if not ready:
            raise RuntimeError("تعذر تسجيل الدخول إلى المنصة بحساب ممثل الشعبة.")
        cookie_jar = _cookie_jar_from_driver(driver)
        opener = build_opener(HTTPCookieProcessor(cookie_jar), _PlatformRedirectHandler())
        return driver, opener
    except Exception:
        force_close_driver(driver)
        raise


def _download_with_opener(opener: Any, attachment_url: str, shared_dir: Path) -> Path:
    url = _validate_attachment_url(attachment_url)
    temp_path: Path | None = None
    try:
        request = Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://platform.jazanu.edu.sa/lms/",
            },
        )
        with opener.open(request, timeout=45) as response:
            final_url = urlparse(response.geturl())
            if final_url.scheme != "https" or final_url.hostname != PLATFORM_HOST:
                raise RuntimeError("أعادت المنصة توجيه التنزيل إلى نطاق غير مسموح.")
            content_type = response.headers.get_content_type().lower()
            if content_type == "text/html":
                raise RuntimeError("لم يُرجع الرابط ملفًا؛ قد تكون جلسة المنصة منتهية أو المرفق غير متاح.")
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) > MAX_ATTACHMENT_BYTES:
                raise RuntimeError("حجم مرفق الواجب يتجاوز الحد المسموح لتنزيله.")

            shared_dir.mkdir(parents=True, exist_ok=True)
            filename = _response_filename(response.headers, response.geturl())
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=shared_dir,
                prefix=".download-",
                suffix=".tmp",
                delete=False,
            ) as temp_file:
                temp_path = Path(temp_file.name)
                size = 0
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_ATTACHMENT_BYTES:
                        raise RuntimeError("حجم مرفق الواجب يتجاوز الحد المسموح لتنزيله.")
                    temp_file.write(chunk)

        if not temp_path or temp_path.stat().st_size == 0:
            raise RuntimeError("الملف الذي أُعيد من المنصة فارغ.")
        destination = _unique_path(shared_dir, filename)
        temp_path.replace(destination)
        temp_path = None
        return destination
    except HTTPError as exc:
        raise RuntimeError(f"رفضت المنصة تنزيل المرفق (HTTP {exc.code}).") from exc
    except URLError as exc:
        raise RuntimeError(f"تعذر الاتصال بتنزيل مرفق الواجب: {exc.reason}") from exc
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def copy_assignment_to_students(
    shared_files: list[Path],
    package_root: Path,
    students: list[dict[str, str]],
) -> list[Path]:
    student_root = package_root / "الطلاب"
    student_root.mkdir(parents=True, exist_ok=True)
    name_counts = Counter(safe_path_component(row.get("name"), "طالب") for row in students)
    copied: list[Path] = []
    for student in students:
        student_name = safe_path_component(student.get("name"), "طالب")
        academic_id = safe_path_component(student.get("academic_id"), "بدون رقم")
        if name_counts[student_name] > 1:
            student_name = f"{student_name} ({academic_id})"
        student_dir = student_root / student_name
        solution_dir = student_dir / "الحل"
        solution_dir.mkdir(parents=True, exist_ok=True)
        for shared_file in shared_files:
            target = solution_dir / shared_file.name
            if target.exists():
                continue
            shutil.copy2(shared_file, target)
            copied.append(target)
    return copied


def download_assignment_package(
    representative: pd.Series | None,
    attachments: list[tuple[str, str]],
    root: Path,
    section: str,
    subject: str,
    assignment: str,
    students: list[dict[str, str]],
) -> dict[str, Any]:
    package_root = assignment_package_root(root, section, subject, assignment)
    shared_dir = package_root / "نسخة مشتركة"
    shared_files: list[Path] = []
    failures: list[str] = []
    driver = None
    if attachments:
        if representative is None:
            raise ValueError("لا يوجد ممثل للشعبة لديه بيانات دخول لتنزيل المرفقات.")
        try:
            driver, opener = _open_authenticated_opener(representative)
            for label, url in attachments:
                try:
                    shared_files.append(_download_with_opener(opener, url, shared_dir))
                except Exception as exc:
                    failures.append(f"{label}: {exc}")
        except Exception as exc:
            failures.append(f"تعذر تجهيز جلسة التنزيل: {exc}")
        finally:
            if driver is not None:
                force_close_driver(driver)
    else:
        shared_dir.mkdir(parents=True, exist_ok=True)
    copied_files = copy_assignment_to_students(shared_files, package_root, students)
    return {
        "package_root": package_root,
        "shared_files": shared_files,
        "copied_files": copied_files,
        "failures": failures,
    }
