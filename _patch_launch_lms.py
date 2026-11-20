# -*- coding: utf-8 -*-
from pathlib import Path

p = Path(r"D:\العمل\teams_profile_launcher.py")
text = p.read_text(encoding="utf-8")
start = text.find("def launch_student_via_lms_shift(")
end = text.find("\ndef spawn_join_process(", start)
assert start != -1 and end != -1, (start, end)

new_fn = r'''def launch_student_via_lms_shift(
    student: pd.Series,
    target_day: str = "",
    target_shift: str = "الكل",
    view_url: str = "",
    join_php_url: str = "",
    keep_open: bool = True,
    fast: bool = True,
    on_stage: Optional[Callable[[str], None]] = None,
    cancel_event: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    بروفايل باسم الطالب → دخول الجامعة → الخدمات الإلكترونية → المنصة التعليمية
    → اكتشاف محاضرة الفترة المحددة → زر الانضمام داخل LMS → Teams (اسم + Join now).
    عند الفشل تبقى النافذة مفتوحة (إلا عند الإلغاء الصريح).
    """
    from datetime import datetime

    from teams_meeting_helper import (
        collect_teammeeting_links,
        enrich_meeting_schedule_fields,
        meeting_matches_filters,
    )

    def _emit(stage: str) -> None:
        if on_stage:
            try:
                on_stage(stage)
            except Exception:
                pass

    def _cancelled() -> bool:
        return cancel_event is not None and bool(getattr(cancel_event, "is_set", lambda: False)())

    def _abort_cancelled(driver_obj, result_obj: Dict[str, Any]) -> Dict[str, Any]:
        result_obj["ok"] = False
        result_obj["joined"] = False
        result_obj["cancelled"] = True
        result_obj["stage"] = "cancelled"
        result_obj["message"] = "أُوقفت العملية بواسطة المستخدم"
        force_close_driver(driver_obj)
        result_obj["driver"] = None
        return result_obj

    def _fail_keep_open(
        driver_obj,
        result_obj: Dict[str, Any],
        *,
        stage: str,
        message: str,
    ) -> Dict[str, Any]:
        """فشل المسار دون إغلاق المتصفح — يبقى البروفايل للطالب."""
        result_obj["ok"] = False
        result_obj["joined"] = False
        result_obj["stage"] = stage
        result_obj["message"] = message
        if driver_obj is not None:
            try:
                result_obj["url"] = clean_scalar(driver_obj.current_url)
            except Exception:
                pass
            if keep_open:
                _finish_keep_open(driver_obj)
            else:
                force_close_driver(driver_obj)
        result_obj["driver"] = None
        return result_obj

    result: Dict[str, Any] = {
        "ok": False,
        "joined": False,
        "student": student_display_name(student),
        "academic_id": student_academic_id(student),
        "profile": str(student_profile_dir(student)),
        "stage": "init",
        "url": "",
        "message": "",
        "driver": None,
    }
    target_day = clean_scalar(target_day)
    target_shift = clean_scalar(target_shift) or "الكل"
    view_url = clean_scalar(view_url)
    join_php_url = clean_scalar(join_php_url)
    known_view = view_url
    known_join = join_php_url or _normalize_join_php(view_url, "")

    if _cancelled():
        result["stage"] = "cancelled"
        result["message"] = "أُوقفت العملية بواسطة المستخدم"
        return result

    driver = None
    try:
        profile = student_profile_dir(student)
        result["profile"] = str(profile)
        student_name = student_display_name(student)
        result["stage"] = "profile"
        _emit("profile")
        if _cancelled():
            return _abort_cancelled(driver, result)
        driver = _create_join_chrome(profile, student_name=student_name)
        _install_protocol_guards(driver)
        _complete_chrome_profile_setup(driver, student_name, timeout=2.0)
        if _cancelled():
            return _abort_cancelled(driver, result)

        result["stage"] = "login"
        _emit("login")
        logged_in = False
        try:
            logged_in = login_student(driver, student, fast=True)
        except Exception:
            logged_in = False
        if not logged_in:
            try:
                logged_in = login_student(driver, student, fast=False)
            except Exception as exc:
                return _fail_keep_open(
                    driver,
                    result,
                    stage="error",
                    message=f"فشل تسجيل الدخول: {exc.__class__.__name__}",
                )
        if not logged_in:
            return _fail_keep_open(
                driver,
                result,
                stage="error",
                message="فشل تسجيل الدخول للمنصة الجامعية",
            )
        if _cancelled():
            return _abort_cancelled(driver, result)

        # أشّر وصول LMS مبكراً ليبدأ الطالب التالي فوراً في الزر الشامل
        result["stage"] = "lms"
        _emit("lms")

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
            return _fail_keep_open(
                driver,
                result,
                stage="error",
                message="تعذر فتح المنصة التعليمية عبر الخدمات الإلكترونية",
            )
        if _cancelled():
            return _abort_cancelled(driver, result)

        discovered_view = known_view
        discovered_join = known_join

        # إن وُجد رابط مجمّع مسبقاً — تخطَّ إعادة الاكتشاف لتسريع الدخول
        if not (discovered_view or discovered_join):
            result["stage"] = "discover"
            _emit("join")
            _open_url(driver, LMS_MY_COURSES_URL)
            time.sleep(0.25)
            meetings = collect_teammeeting_links(driver)
            if not meetings:
                _open_url(driver, LMS_MY_COURSES_URL)
                time.sleep(0.4)
                meetings = collect_teammeeting_links(driver)

            meetings = [enrich_meeting_schedule_fields(m) for m in meetings]
            now = datetime.now()
            ref_date = None
            if target_day and target_day != "الكل":
                arabic_days = {
                    0: "الاثنين",
                    1: "الثلاثاء",
                    2: "الاربعاء",
                    3: "الخميس",
                    4: "الجمعة",
                    5: "السبت",
                    6: "الاحد",
                }
                if arabic_days.get(now.weekday(), "") == target_day:
                    ref_date = now

            filtered = [
                m
                for m in meetings
                if meeting_matches_filters(m, target_day, target_shift, reference_date=ref_date)
            ]
            if not filtered and target_shift and target_shift != "الكل":
                filtered = [
                    m
                    for m in meetings
                    if meeting_matches_filters(m, "الكل", target_shift, reference_date=None)
                ]
            if not filtered:
                filtered = list(meetings)

            def _priority(m: Dict[str, str]) -> tuple:
                dt = m.get("_parsed_dt")
                if isinstance(dt, datetime):
                    return (0, abs((dt - now).total_seconds()))
                return (1, 0.0)

            filtered.sort(key=_priority)
            chosen = filtered[0] if filtered else None
            discovered_view = clean_scalar((chosen or {}).get("رابط صفحة اللقاء", ""))
            discovered_join = _normalize_join_php(discovered_view, "") if discovered_view else ""

        if not discovered_view and not discovered_join:
            return _fail_keep_open(
                driver,
                result,
                stage="no_meeting",
                message=(
                    "لم يُعثر على لقاء في المنصة"
                    + (f" لفترة {target_shift}" if target_shift and target_shift != "الكل" else "")
                    + (f" يوم {target_day}" if target_day and target_day != "الكل" else "")
                ),
            )

        if _cancelled():
            return _abort_cancelled(driver, result)

        result["stage"] = "join"
        _emit("join")
        url = _open_meeting_join(driver, discovered_view, discovered_join)
        if "login" in url.lower() and "jazanu.edu.sa" in url.lower():
            try:
                navigate_to_lms_fast(driver)
            except Exception:
                pass
            url = _open_meeting_join(driver, discovered_view, discovered_join)
        result["url"] = _bypass_teams_launcher(driver) or url

        if _cancelled():
            return _abort_cancelled(driver, result)

        result["stage"] = "prejoin"
        _emit("prejoin")
        prejoin_timeout = 14.0 if fast else 40.0
        reached = wait_for_prejoin_name_screen(
            driver, timeout=prejoin_timeout, cancel_event=cancel_event
        )
        if _cancelled():
            return _abort_cancelled(driver, result)
        if not reached:
            return _fail_keep_open(
                driver,
                result,
                stage="prejoin_failed",
                message="تعذر الوصول لشاشة الاسم في Teams — النافذة بقيت مفتوحة",
            )

        join_info = _complete_student_join(
            driver,
            student_name,
            timeout=16.0 if fast else 50.0,
            cancel_event=cancel_event,
            confirm_timeout=7.0 if fast else 12.0,
        )
        if join_info.get("cancelled") or _cancelled():
            return _abort_cancelled(driver, result)
        result["url"] = clean_scalar(driver.current_url)
        if join_info.get("joined") and join_info.get("name_filled"):
            result["ok"] = True
            result["joined"] = True
            result["stage"] = "in_meeting"
            result["message"] = join_info.get("message", "") or "دخل المحاضرة عبر مسار المنصة."
            _emit("in_meeting")
            if keep_open:
                _finish_keep_open(driver)
            else:
                force_close_driver(driver)
            result["driver"] = None
            return result

        return _fail_keep_open(
            driver,
            result,
            stage="skipped",
            message=join_info.get("message")
            or "تعذر إكمال الانضمام في Teams — النافذة بقيت مفتوحة",
        )
    except Exception as exc:
        if _cancelled():
            return _abort_cancelled(driver, result)
        return _fail_keep_open(
            driver,
            result,
            stage="error",
            message=f"{exc.__class__.__name__}: {exc}",
        )


'''

p.write_text(text[:start] + new_fn + text[end + 1 :], encoding="utf-8")
print("OK", end - start, "->", len(new_fn))
