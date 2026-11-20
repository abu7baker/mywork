# -*- coding: utf-8 -*-
"""
تشغيل بروفايل كروم مستقل لكل طالب حتى دخول المحاضرة:
بدون صوت/فيديو → كتابة الاسم → Join now، مع إبقاء النافذة مفتوحة للاستماع.
يدعم الزر الشامل التسلسلي (طالب ثم الذي يليه) مع تقارير تقدّم.
"""
from __future__ import annotations

import argparse
import ctypes
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

import pandas as pd
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from assignment_checker import (
    LMS_MY_COURSES_URL,
    ensure_university_login,
    navigate_to_lms,
    navigate_to_lms_fast,
    student_academic_id,
    student_display_name,
)
from jazan_bot import (
    BASE_DIR,
    clean_scalar,
    force_close_driver,
    init_chrome_driver,
    load_students_from_excel,
    login_student,
    release_driver_keep_browser,
)
from student_profiles import (
    STUDENT_PROFILES_ROOT,
    ensure_student_profile_dir,
    profile_debugger_address,
    profile_is_active,
)

# نسخة محلية لتجنب ImportError عند إعادة تحميل Streamlit
try:
    from teams_meeting_helper import normalize_teams_launcher_url as _normalize_imported
except Exception:  # pragma: no cover
    _normalize_imported = None


def normalize_teams_launcher_url(url: str) -> str:
    """حوّل launcher إلى رابط ويب مباشر بدون إطلاق تطبيق Teams."""
    if _normalize_imported is not None:
        try:
            url = _normalize_imported(url)
        except Exception:
            url = clean_scalar(url)
    else:
        url = clean_scalar(url)
    if not url:
        return ""
    low = url.lower()
    if "launcher.html" in low and "url=" in low:
        try:
            qs = parse_qs(urlparse(url).query)
            inner = unquote(qs.get("url", [""])[0])
            if "meetup-join" in inner:
                path = inner.replace("/_#/l/", "/l/").replace("/#/l/", "/l/")
                if path.startswith("/l/"):
                    url = "https://teams.microsoft.com" + path
        except Exception:
            pass
    # إزالة معاملات إطلاق التطبيق التي تسبب نافذة Open Microsoft Teams
    if "teams.microsoft.com" in url.lower():
        try:
            parsed = urlparse(url)
            # أبقِ المسار المباشر للانضمام عبر الويب
            if "launcher.html" in (parsed.path or "").lower():
                qs = parse_qs(parsed.query)
                inner = unquote(qs.get("url", [""])[0])
                path = inner.replace("/_#/l/", "/l/").replace("/#/l/", "/l/")
                if path.startswith("/l/"):
                    url = "https://teams.microsoft.com" + path
        except Exception:
            pass
    return url

PROFILES_ROOT = STUDENT_PROFILES_ROOT
PROFILES_ROOT.mkdir(exist_ok=True)
TEAMS_LAUNCH_LOG = BASE_DIR / "teams_meeting_launcher.log"

CONTINUE_BROWSER_TEXTS = (
    "continue on this browser",
    "join on this browser",
    "continue in this browser",
    "use the web app instead",
    "watch on the web instead",
    "join from your browser",
    "continue without audio or video",
    "continue without using audio or video",
    "المتابعة على هذا المستعرض",
    "المتابعة في هذا المتصفح",
    "المتابعة عبر المتصفح",
    "المتابعة على هذا المتصفح",
    "المتابعة بدون استخدام الصوت أو الفيديو",
    "المتابعة بدون صوت",
    "الانضمام عبر المتصفح",
    "استخدم تطبيق الويب",
)

JOIN_NOW_TEXTS = ("join now", "انضم الآن", "الانضمام الآن")

NAME_FIELD_MARKERS = (
    "type your name",
    "enter your name",
    "display name",
    "اكتب اسمك",
    "أدخل اسمك",
    "ادخل اسمك",
    "اسم العرض",
)


def _open_url(driver, url: str) -> None:
    try:
        driver.get(url)
    except TimeoutException:
        try:
            driver.execute_script("window.stop();")
        except Exception:
            pass


def student_profile_dir(student: pd.Series) -> Path:
    return ensure_student_profile_dir(student)


def _normalize_join_php(view_url: str, join_php: str = "") -> str:
    join_php = clean_scalar(join_php)
    if join_php:
        return join_php
    view_url = clean_scalar(view_url)
    if "teammeeting/view.php" in view_url.lower():
        return view_url.replace("teammeeting/view.php", "teammeeting/join.php")
    return ""


def _click_by_texts(driver, texts: Tuple[str, ...], timeout: float = 6.0) -> bool:
    deadline = time.time() + timeout
    lowered = tuple(t.lower() for t in texts)
    while time.time() < deadline:
        candidates = driver.find_elements(
            By.CSS_SELECTOR,
            "button, a, [role='button'], input[type='button'], input[type='submit'], span, div",
        )
        for el in candidates:
            try:
                raw = " ".join(
                    [
                        clean_scalar(el.text),
                        clean_scalar(el.get_attribute("value")),
                        clean_scalar(el.get_attribute("aria-label")),
                        clean_scalar(el.get_attribute("title")),
                    ]
                ).lower()
                if not raw or len(raw) > 120:
                    continue
                if any(t in raw for t in lowered):
                    if el.is_displayed():
                        driver.execute_script(
                            "arguments[0].scrollIntoView({block:'center'}); arguments[0].click();",
                            el,
                        )
                        return True
            except Exception:
                continue
        time.sleep(0.35)
    return False


def _dismiss_av_modal(driver) -> bool:
    """إغلاق نافذة الصوت/الفيديو تلقائياً — عربي/إنجليزي + Shadow DOM + CDP."""
    # 1) نقر عميق داخل Shadow DOM (مفتوح) مع تفضيل الأزرار القصيرة
    try:
        clicked = driver.execute_script(
            """
            const needles = [
              'المتابعة بدون استخدام الصوت أو الفيديو',
              'بدون استخدام الصوت أو الفيديو',
              'continue without using audio or video',
              'continue without audio or video',
              'بدون استخدام الصوت',
              'المتابعة بدون صوت',
              'continue without audio',
              'continue without video'
            ];
            function norm(s) {
              return String(s || '').replace(/\\s+/g, ' ').trim().toLowerCase();
            }
            function scoreText(t) {
              t = norm(t);
              if (!t || t.length > 180) return -1;
              for (let i = 0; i < needles.length; i++) {
                if (t.includes(needles[i].toLowerCase())) return 1000 - i * 10 - Math.min(t.length, 200);
              }
              return -1;
            }
            function isVisible(el) {
              try {
                const r = el.getBoundingClientRect();
                if (r.width < 2 || r.height < 2) return false;
                const st = window.getComputedStyle(el);
                if (!st || st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
                return true;
              } catch (e) { return true; }
            }
            function walk(root, out) {
              if (!root) return;
              let nodes = [];
              try {
                nodes = Array.from(root.querySelectorAll('button, [role="button"], a, input[type="button"], input[type="submit"], div, span'));
              } catch (e) {}
              for (const el of nodes) {
                out.push(el);
                try { if (el.shadowRoot) walk(el.shadowRoot, out); } catch (e) {}
              }
            }
            const all = [];
            walk(document, all);
            try {
              for (const f of Array.from(document.querySelectorAll('iframe'))) {
                try {
                  const doc = f.contentDocument;
                  if (doc) walk(doc, all);
                } catch (e) {}
              }
            } catch (e) {}
            let best = null, bestScore = -1;
            for (const el of all) {
              let t = '';
              try {
                t = (el.innerText || el.textContent || el.getAttribute('aria-label') || el.getAttribute('title') || '');
              } catch (e) { continue; }
              const sc = scoreText(t);
              if (sc < 0) continue;
              const tag = (el.tagName || '').toLowerCase();
              const role = (el.getAttribute && el.getAttribute('role')) || '';
              const bonus = (tag === 'button' || role === 'button') ? 50 : 0;
              const total = sc + bonus;
              if (total > bestScore && isVisible(el)) {
                bestScore = total;
                best = el;
              }
            }
            if (!best) return false;
            try {
              best.scrollIntoView({block:'center', inline:'center'});
              best.focus();
              best.click();
              return true;
            } catch (e) {
              try {
                best.dispatchEvent(new MouseEvent('click', {bubbles:true, cancelable:true, view:window}));
                return true;
              } catch (e2) { return false; }
            }
            """
        )
        if clicked:
            time.sleep(0.7)
            return True
    except Exception:
        pass

    # 2) XPath مباشر (عربي أولاً كما في لقطة الشاشة)
    xpaths = [
        "//button[contains(normalize-space(.), 'المتابعة بدون استخدام الصوت أو الفيديو')]",
        "//*[@role='button'][contains(normalize-space(.), 'المتابعة بدون استخدام الصوت أو الفيديو')]",
        "//button[contains(., 'بدون استخدام الصوت أو الفيديو')]",
        "//*[@role='button'][contains(., 'بدون استخدام الصوت أو الفيديو')]",
        "//button[contains(., 'Continue without audio or video')]",
        "//button[contains(., 'Continue without using audio or video')]",
        "//*[@role='button'][contains(., 'Continue without audio or video')]",
        "//*[contains(normalize-space(.), 'المتابعة بدون استخدام الصوت أو الفيديو') and (self::button or @role='button')]",
    ]
    for xp in xpaths:
        try:
            for el in driver.find_elements(By.XPATH, xp):
                try:
                    if not el.is_displayed():
                        continue
                except Exception:
                    continue
                try:
                    driver.execute_script(
                        """
                        const el = arguments[0];
                        el.scrollIntoView({block:'center'});
                        el.focus();
                        el.click();
                        """,
                        el,
                    )
                    time.sleep(0.7)
                    return True
                except Exception:
                    try:
                        el.click()
                        time.sleep(0.7)
                        return True
                    except Exception:
                        continue
        except Exception:
            continue

    # 3) CDP Accessibility — يخترق طبقات Teams/Fluent أحياناً عندما يفشل DOM
    try:
        driver.execute_cdp_cmd("Accessibility.enable", {})
        tree = driver.execute_cdp_cmd("Accessibility.getFullAXTree", {})
        nodes = tree.get("nodes") or []
        needles = (
            "المتابعة بدون استخدام الصوت أو الفيديو",
            "بدون استخدام الصوت أو الفيديو",
            "continue without audio or video",
            "continue without using audio or video",
        )
        target_backend = None
        for node in nodes:
            name = ""
            try:
                name = ((node.get("name") or {}).get("value") or "") if isinstance(node.get("name"), dict) else str(node.get("name") or "")
            except Exception:
                name = str(node.get("name") or "")
            low = name.lower().strip()
            if not low or len(low) > 180:
                continue
            if any(n.lower() in low for n in needles):
                role = str(node.get("role") or {}).get("value") if isinstance(node.get("role"), dict) else str(node.get("role") or "")
                if "button" in str(role).lower() or any(n.lower() == low for n in needles):
                    target_backend = node.get("backendDOMNodeId")
                    if target_backend:
                        break
        if target_backend:
            resolved = driver.execute_cdp_cmd(
                "DOM.resolveNode",
                {"backendNodeId": int(target_backend)},
            )
            object_id = ((resolved or {}).get("object") or {}).get("objectId")
            if object_id:
                driver.execute_cdp_cmd(
                    "Runtime.callFunctionOn",
                    {
                        "objectId": object_id,
                        "functionDeclaration": "function(){ this.scrollIntoView({block:'center'}); this.click(); }",
                    },
                )
                time.sleep(0.7)
                return True
    except Exception:
        pass

    # 4) نقر إحداثيات عبر CDP على أول عنصر مطابق ظاهر
    try:
        box = driver.execute_script(
            """
            const needles = [
              'المتابعة بدون استخدام الصوت أو الفيديو',
              'بدون استخدام الصوت أو الفيديو',
              'continue without audio or video',
              'continue without using audio or video'
            ];
            function norm(s){ return String(s||'').replace(/\\s+/g,' ').trim().toLowerCase(); }
            function walk(root, out){
              if(!root) return;
              let nodes=[];
              try{ nodes=Array.from(root.querySelectorAll('button,[role="button"],a,div,span')); }catch(e){}
              for(const el of nodes){
                out.push(el);
                try{ if(el.shadowRoot) walk(el.shadowRoot,out); }catch(e){}
              }
            }
            const all=[]; walk(document, all);
            for(const el of all){
              const t = norm(el.innerText || el.textContent || el.getAttribute('aria-label') || '');
              if(!t || t.length > 180) continue;
              if(!needles.some(n => t.includes(n.toLowerCase()))) continue;
              const r = el.getBoundingClientRect();
              if(r.width < 4 || r.height < 4) continue;
              return {x: r.left + r.width/2, y: r.top + r.height/2};
            }
            return null;
            """
        )
        if box and isinstance(box, dict) and box.get("x") is not None:
            x, y = float(box["x"]), float(box["y"])
            for typ in ("mousePressed", "mouseReleased"):
                driver.execute_cdp_cmd(
                    "Input.dispatchMouseEvent",
                    {
                        "type": typ,
                        "x": x,
                        "y": y,
                        "button": "left",
                        "clickCount": 1,
                    },
                )
            time.sleep(0.7)
            return True
    except Exception:
        pass

    # 5) لوحة مفاتيح: Tab حتى يُركَّز الزر ثم Enter
    if _av_modal_visible(driver):
        try:
            from selenium.webdriver.common.keys import Keys
            from selenium.webdriver.common.action_chains import ActionChains

            body = driver.find_element(By.TAG_NAME, "body")
            body.click()
            for _ in range(14):
                ActionChains(driver).send_keys(Keys.TAB).perform()
                time.sleep(0.08)
                focused_ok = False
                try:
                    focused_ok = bool(
                        driver.execute_script(
                            """
                            const el = document.activeElement;
                            if (!el) return false;
                            const t = ((el.innerText || el.textContent || el.getAttribute('aria-label') || '') + '').toLowerCase();
                            return t.includes('بدون استخدام الصوت')
                                || t.includes('continue without audio')
                                || t.includes('continue without using audio');
                            """
                        )
                    )
                except Exception:
                    focused_ok = False
                if focused_ok:
                    ActionChains(driver).send_keys(Keys.ENTER).perform()
                    time.sleep(0.7)
                    return True
            # Enter مباشرة إن كان التركيز افتراضياً على الزر الأساسي
            ActionChains(driver).send_keys(Keys.ENTER).perform()
            time.sleep(0.5)
        except Exception:
            pass

    return _click_by_texts(
        driver,
        (
            "المتابعة بدون استخدام الصوت أو الفيديو",
            "بدون استخدام الصوت أو الفيديو",
            "Continue without audio or video",
            "Continue without using audio or video",
            "المتابعة بدون صوت",
        ),
        timeout=2.5,
    )


def _av_modal_visible(driver) -> bool:
    try:
        body = clean_scalar(driver.find_element(By.TAG_NAME, "body").text)
    except Exception:
        body = ""
    try:
        js_hit = driver.execute_script(
            """
            function pageText(root) {
              let s = '';
              try { s += (root.body && (root.body.innerText || root.body.textContent) || ''); } catch(e){}
              try {
                const all = root.querySelectorAll('*');
                for (const el of all) {
                  try { if (el.shadowRoot) s += ' ' + pageText({body: el.shadowRoot}); } catch(e){}
                }
              } catch(e){}
              return s;
            }
            const s = pageText(document).toLowerCase();
            return s.includes('بدون استخدام الصوت')
                || s.includes('continue without audio')
                || s.includes('are you sure you don')
                || s.includes('هل أنت لا تريد بالفعل الصوت')
                || s.includes('هل انت لا تريد بالفعل الصوت')
                || s.includes("don't want audio or video");
            """
        )
        if js_hit:
            return True
    except Exception:
        pass
    low = body.lower()
    markers = (
        "continue without audio or video",
        "continue without using audio or video",
        "are you sure you don't want audio or video",
        "المتابعة بدون استخدام الصوت أو الفيديو",
        "بدون استخدام الصوت أو الفيديو",
        "هل أنت لا تريد بالفعل الصوت",
        "هل انت لا تريد بالفعل الصوت",
        "don't want audio or video",
    )
    return any(m in body or m in low for m in markers)


def _clear_av_until_name_ready(
    driver,
    timeout: float = 55.0,
    cancel_event: Optional[Any] = None,
) -> bool:
    """
    اضغط «بدون صوت/فيديو» بقوة حتى تختفي النافذة تماماً قبل كتابة الاسم.
    """
    def _cancelled() -> bool:
        return cancel_event is not None and bool(getattr(cancel_event, "is_set", lambda: False)())

    deadline = time.time() + timeout
    stagnant = 0
    while time.time() < deadline:
        if _cancelled():
            return False
        visible = _av_modal_visible(driver)
        if visible:
            _dismiss_av_modal(driver)
            time.sleep(0.2)
            _dismiss_av_modal(driver)
            time.sleep(0.35)
            stagnant = 0
            continue
        name_el = _find_name_input(driver)
        if name_el is not None and not _av_modal_visible(driver):
            return True
        stagnant += 1
        if stagnant >= 3:
            _dismiss_av_modal(driver)
            stagnant = 0
        time.sleep(0.3)
    for _ in range(4):
        if _cancelled():
            return False
        _dismiss_av_modal(driver)
        time.sleep(0.3)
        if not _av_modal_visible(driver) and _find_name_input(driver) is not None:
            return True
    return (not _av_modal_visible(driver)) and (_find_name_input(driver) is not None)


def _looks_like_in_meeting(driver) -> bool:
    """هل ظهرت علامات داخل المحاضرة (بعد تجاوز شاشة الاسم)؟"""
    try:
        return bool(
            driver.execute_script(
                """
                const body = ((document.body && (document.body.innerText || document.body.textContent)) || '').toLowerCase();
                const leaveMarks = [
                  'leave', 'hang up', 'hangup', 'end call', 'end meeting',
                  'مغادرة', 'مغادره', 'إنهاء المكالمة', 'انهاء المكالمة', 'اترك'
                ];
                const prejoinMarks = [
                  'join now', 'الانضمام الآن', 'انضم الآن',
                  'type your name', 'اكتب اسمك', 'أدخل اسماً', 'ادخل اسما'
                ];
                const stillPrejoin = prejoinMarks.some(m => body.includes(m))
                  || !!document.querySelector("input[data-tid='prejoin-display-name-input']");
                if (stillPrejoin) return false;
                const nodes = Array.from(document.querySelectorAll('button,[role="button"],[aria-label],div,span'));
                for (const el of nodes) {
                  const t = ((el.getAttribute('aria-label') || el.innerText || el.textContent || '') + '')
                    .replace(/\\s+/g,' ').trim().toLowerCase();
                  if (!t || t.length > 60) continue;
                  if (leaveMarks.some(m => t.includes(m))) return true;
                }
                // عناصر شائعة لواجهة المكالمة
                if (document.querySelector('[data-tid*="call"],[data-tid*="hang"],[data-tid*="leave"],[aria-label*="Leave"],[aria-label*="مغادرة"]')) {
                  return true;
                }
                const url = (location.href || '').toLowerCase();
                if (url.includes('light-meetings') && !stillPrejoin && (url.includes('/calling') || url.includes('meetup-join'))) {
                  return true;
                }
                return false;
                """
            )
        )
    except Exception:
        return False


def _confirm_in_meeting(
    driver,
    timeout: float = 10.0,
    cancel_event: Optional[Any] = None,
) -> bool:
    """انتظر تأكيد الدخول الفعلي للمحاضرة بعد الضغط على Join now."""
    def _cancelled() -> bool:
        return cancel_event is not None and bool(getattr(cancel_event, "is_set", lambda: False)())

    deadline = time.time() + max(3.0, timeout)
    while time.time() < deadline:
        if _cancelled():
            return False
        if _av_modal_visible(driver):
            _dismiss_av_modal(driver)
            time.sleep(0.25)
            continue
        if _looks_like_in_meeting(driver):
            return True
        # إن اختفت خانة الاسم وزر الانضمام غالباً دخل أو وصل للانتظار
        try:
            name_el = _find_name_input(driver)
            body = clean_scalar(driver.find_element(By.TAG_NAME, "body").text).lower()
            join_visible = any(
                t in body for t in ("join now", "الانضمام الآن", "انضم الآن")
            )
            if name_el is None and not join_visible and _teams_host_ok(clean_scalar(driver.current_url)):
                # علامة ضعيفة: أعد الفحص مرة أخرى بسرعة قبل القبول
                time.sleep(0.6)
                if _looks_like_in_meeting(driver) or (
                    _find_name_input(driver) is None
                    and "join now" not in clean_scalar(driver.find_element(By.TAG_NAME, "body").text).lower()
                ):
                    return True
        except Exception:
            pass
        time.sleep(0.35)
    return _looks_like_in_meeting(driver)


def _fill_prejoin_display_name(driver, student_name: str) -> bool:
    """اكتب اسم الطالب في خانة Type your name / اكتب اسمك."""
    name = clean_scalar(student_name)
    if not name:
        return False
    el = _find_name_input(driver)
    if el is None:
        return False
    try:
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
        el.click()
        try:
            el.clear()
        except Exception:
            pass
        # امسح أي قيمة سابقة عبر لوحة المفاتيح + JS
        try:
            from selenium.webdriver.common.keys import Keys

            el.send_keys(Keys.CONTROL, "a")
            el.send_keys(Keys.BACKSPACE)
        except Exception:
            pass
        el.send_keys(name)
        driver.execute_script(
            """
            const el = arguments[0], val = arguments[1];
            el.focus();
            el.value = val;
            el.dispatchEvent(new Event('input', {bubbles:true}));
            el.dispatchEvent(new Event('change', {bubbles:true}));
            """,
            el,
            name,
        )
        time.sleep(0.4)
        return True
    except Exception:
        try:
            return bool(
                driver.execute_script(
                    """
                    const val = arguments[0];
                    const sels = [
                      "input[data-tid='prejoin-display-name-input']",
                      "input[placeholder*='name' i]",
                      "input[type='text']"
                    ];
                    let el = null;
                    for (const s of sels) {
                      try { el = document.querySelector(s); if (el) break; } catch(e){}
                    }
                    if (!el) return false;
                    el.focus();
                    el.value = val;
                    el.dispatchEvent(new Event('input', {bubbles:true}));
                    el.dispatchEvent(new Event('change', {bubbles:true}));
                    return true;
                    """,
                    name,
                )
            )
        except Exception:
            return False


def _click_join_now(driver) -> bool:
    """اضغط Join now / الانضمام الآن لدخول المحاضرة."""
    # لا تضغط أزرار المتابعة/بدون صوت بالخطأ
    texts = (
        "join now",
        "الانضمام الآن",
        "انضم الآن",
        "انضمام الآن",
    )
    try:
        clicked = driver.execute_script(
            """
            const want = arguments[0];
            const nodes = Array.from(document.querySelectorAll('button, [role="button"], a, input[type="button"], input[type="submit"]'));
            for (const el of nodes) {
              const t = ((el.innerText || el.textContent || el.value || el.getAttribute('aria-label') || '') + '')
                .replace(/\\s+/g,' ').trim().toLowerCase();
              if (!t || t.length > 40) continue;
              if (want.some(w => t === w || t.includes(w))) {
                // تجنّب أزرار الصوت/المتصفح
                if (t.includes('audio') || t.includes('video') || t.includes('browser') || t.includes('صوت') || t.includes('مستعرض')) continue;
                el.scrollIntoView({block:'center'});
                el.click();
                return true;
              }
            }
            return false;
            """,
            list(texts),
        )
        if clicked:
            time.sleep(1.2)
            return True
    except Exception:
        pass
    return _click_by_texts(driver, ("Join now", "الانضمام الآن", "انضم الآن"), timeout=4.0)


def _complete_student_join(
    driver,
    student_name: str,
    timeout: float = 70.0,
    cancel_event: Optional[Any] = None,
    confirm_timeout: float = 10.0,
) -> Dict[str, Any]:
    """
    أغلق نافذة الصوت → اكتب الاسم → Join now → أكّد الدخول الفعلي للمحاضرة.
    joined=True فقط بعد التأكيد، وليس بمجرد نقر الزر.
    """
    def _cancelled() -> bool:
        return cancel_event is not None and bool(getattr(cancel_event, "is_set", lambda: False)())

    out: Dict[str, Any] = {
        "av_cleared": False,
        "name_filled": False,
        "join_clicked": False,
        "joined": False,
        "cancelled": False,
        "message": "",
    }
    if _cancelled():
        out["cancelled"] = True
        out["message"] = "أُوقفت العملية بواسطة المستخدم"
        return out

    # مرحلة 1: إزالة نافذة الصوت/الفيديو (ميزانية قصيرة ضمن المهلة الكلية)
    av_budget = min(max(8.0, timeout * 0.45), timeout)
    out["av_cleared"] = _clear_av_until_name_ready(
        driver, timeout=av_budget, cancel_event=cancel_event
    )
    for _ in range(4):
        if _cancelled():
            out["cancelled"] = True
            out["message"] = "أُوقفت العملية بواسطة المستخدم"
            return out
        if not _av_modal_visible(driver):
            break
        _dismiss_av_modal(driver)
        time.sleep(0.35)

    deadline = time.time() + timeout
    while time.time() < deadline:
        if _cancelled():
            out["cancelled"] = True
            out["message"] = "أُوقفت العملية بواسطة المستخدم"
            return out

        if _av_modal_visible(driver):
            _dismiss_av_modal(driver)
            time.sleep(0.3)
            continue

        if not out["name_filled"]:
            out["name_filled"] = _fill_prejoin_display_name(driver, student_name)
            time.sleep(0.35)
            if _av_modal_visible(driver):
                out["name_filled"] = False
                _dismiss_av_modal(driver)
            continue

        if out["name_filled"] and not out["join_clicked"]:
            if _av_modal_visible(driver):
                _dismiss_av_modal(driver)
                time.sleep(0.3)
                continue
            out["join_clicked"] = _click_join_now(driver)
            if out["join_clicked"]:
                time.sleep(0.8)
                if _av_modal_visible(driver):
                    _dismiss_av_modal(driver)
                    time.sleep(0.3)
                    out["join_clicked"] = _click_join_now(driver) or out["join_clicked"]
                # تأكيد الدخول الفعلي
                remaining = max(3.0, min(confirm_timeout, deadline - time.time()))
                out["joined"] = _confirm_in_meeting(
                    driver, timeout=remaining, cancel_event=cancel_event
                )
                break
        time.sleep(0.25)

    if out["joined"]:
        out["message"] = (
            f"دخل المحاضرة بعد كتابة الاسم ({clean_scalar(student_name)}) وضغط الانضمام. "
            "النافذة مفتوحة للاستماع — أغلقها يدوياً عند الانتهاء."
        )
    elif out["join_clicked"] and out["name_filled"]:
        out["message"] = (
            "كُتب الاسم وضُغط الانضمام، لكن تعذر تأكيد الدخول — تم التجاوز."
        )
    elif out["name_filled"]:
        out["message"] = (
            "كُتب الاسم، لكن تعذر Join now — تم التجاوز للطالب التالي."
        )
    elif _av_modal_visible(driver):
        out["message"] = (
            "نافذة الصوت/الفيديو لم تُغلق — تم التجاوز السريع."
        )
    else:
        out["message"] = (
            "تعذر كتابة الاسم أو إكمال الانضمام — تم التجاوز السريع."
        )
    return out


def _force_browser_continue(driver) -> bool:
    """اضغط صراحة زر المتابعة على المستعرض في صفحة launcher العربية/الإنجليزية."""
    xpaths = [
        "//button[contains(., 'المتابعة على هذا المستعرض')]",
        "//a[contains(., 'المتابعة على هذا المستعرض')]",
        "//*[self::button or self::a or @role='button'][contains(., 'المتابعة على هذا المستعرض')]",
        "//button[contains(., 'Continue on this browser')]",
        "//a[contains(., 'Continue on this browser')]",
        "//*[self::button or self::a or @role='button'][contains(translate(., 'CONTINUESBROWSER', 'continuesbrowser'), 'continue on this browser')]",
    ]
    for xp in xpaths:
        try:
            for el in driver.find_elements(By.XPATH, xp):
                if el.is_displayed():
                    driver.execute_script(
                        "arguments[0].scrollIntoView({block:'center'}); arguments[0].click();",
                        el,
                    )
                    time.sleep(1.5)
                    return True
        except Exception:
            continue
    return _click_by_texts(driver, CONTINUE_BROWSER_TEXTS, timeout=3.0)


def _switch_to_newest_window(driver, before_handles: List[str], timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        handles = list(driver.window_handles)
        new_ones = [h for h in handles if h not in before_handles]
        if new_ones:
            driver.switch_to.window(new_ones[-1])
            return True
        time.sleep(0.25)
    return False


def _is_teams_prejoin_context(driver) -> bool:
    """تأكد أننا في Teams وليس صفحة دخول الجامعة/LMS/Microsoft."""
    url = clean_scalar(getattr(driver, "current_url", "")).lower()
    host = urlparse(url).netloc.lower()
    if "login.microsoftonline.com" in host or "login.live.com" in host:
        return False
    if host.endswith("teams.microsoft.com") or host.endswith("teams.live.com"):
        return True
    if "jazanu.edu.sa" in url and "login" in url:
        return False
    try:
        body = clean_scalar(driver.find_element(By.TAG_NAME, "body").text).lower()
    except Exception:
        body = ""
    if "اسم المستخدم" in body and "كلمة المرور" in body:
        return False
    return any(m in body for m in NAME_FIELD_MARKERS) or any(j in body for j in JOIN_NOW_TEXTS)


def _teams_host_ok(url: str) -> bool:
    low = clean_scalar(url).lower()
    host = urlparse(low).netloc
    if "login.microsoftonline.com" in host or "login.live.com" in host:
        return False
    return host.endswith("teams.microsoft.com") or host.endswith("teams.live.com")


GUEST_JOIN_TEXTS = (
    "join without signing in",
    "continue without signing in",
    "join as a guest",
    "continue as a guest",
    "use a guest account",
    "الانضمام بدون تسجيل الدخول",
    "المتابعة بدون تسجيل الدخول",
    "الانضمام كزائر",
    "المتابعة كزائر",
)

_LAST_TEAMS_JOIN_URL = ""


def _remember_teams_url(url: str) -> None:
    """احفظ آخر رابط Teams يحتوي context كامل لاستخدامه عند التعافي من Microsoft login."""
    global _LAST_TEAMS_JOIN_URL
    info = _extract_meeting_context(url)
    if info.get("conversation") and info.get("tid") and info.get("oid"):
        _LAST_TEAMS_JOIN_URL = clean_scalar(url)
    elif "launcher.html" in clean_scalar(url).lower() and "meetup-join" in clean_scalar(url).lower():
        _LAST_TEAMS_JOIN_URL = clean_scalar(url)


def _extract_meetup_join_path(url: str) -> str:
    """استخرج مسار meetup-join من رابط launcher أو oauth أو teams."""
    raw = clean_scalar(url)
    if not raw:
        return ""
    # داخل state في oauth غالباً: ...|https://teams.microsoft.com/v2/?meetingjoin=true#/l/meetup-join/...
    if "meetup-join" in raw.lower():
        try:
            unquoted = unquote(unquote(raw))
            m = re.search(
                r"(/l/meetup-join/[^&\s\"']+)",
                unquoted.replace("/_#/l/", "/l/").replace("/#/l/", "/l/"),
                flags=re.I,
            )
            if m:
                return m.group(1).split("?")[0]
            m2 = re.search(
                r"(19:meeting_[^@\s\"']+@thread\.v2)",
                unquoted,
                flags=re.I,
            )
            if m2:
                return f"/l/meetup-join/{m2.group(1)}/0"
        except Exception:
            pass
    try:
        parsed = urlparse(raw)
        if "launcher.html" in (parsed.path or "").lower():
            qs = parse_qs(parsed.query)
            inner = unquote(qs.get("url", [""])[0])
            return _extract_meetup_join_path("https://teams.microsoft.com" + inner if inner.startswith("/") else inner)
    except Exception:
        pass
    return ""


def _extract_meeting_context(url: str) -> Dict[str, str]:
    """استخرج Tid/Oid ومعرّف المحادثة من رابط Teams/launcher/oauth."""
    info: Dict[str, str] = {"path": "", "tid": "", "oid": "", "conversation": ""}
    raw = clean_scalar(url)
    if not raw:
        return info
    try:
        unquoted = unquote(unquote(raw))
    except Exception:
        unquoted = raw
    path = _extract_meetup_join_path(raw)
    info["path"] = path
    conv_m = re.search(r"(19:meeting_[^@/\s\"'?]+@thread\.v2)", unquoted, flags=re.I)
    if conv_m:
        info["conversation"] = conv_m.group(1)
    ctx_m = re.search(r"context=([^&\"']+)", unquoted)
    if ctx_m:
        try:
            import json

            ctx_raw = unquote(unquote(ctx_m.group(1)))
            ctx = json.loads(ctx_raw)
            info["tid"] = clean_scalar(ctx.get("Tid") or ctx.get("tid"))
            info["oid"] = clean_scalar(ctx.get("Oid") or ctx.get("oid"))
        except Exception:
            tid_m = re.search(r'"Tid"\s*:\s*"([^"]+)"', unquoted)
            oid_m = re.search(r'"Oid"\s*:\s*"([^"]+)"', unquoted)
            if tid_m:
                info["tid"] = tid_m.group(1)
            if oid_m:
                info["oid"] = oid_m.group(1)
    if not info["tid"]:
        tid_m = re.search(r'"Tid"%3A%22([^%]+)%22', raw) or re.search(r"Tid%22%3A%22([^%]+)%22", raw)
        if tid_m:
            info["tid"] = unquote(tid_m.group(1))
    if not info["oid"]:
        oid_m = re.search(r'"Oid"%3A%22([^%]+)%22', raw) or re.search(r"Oid%22%3A%22([^%]+)%22", raw)
        if oid_m:
            info["oid"] = unquote(oid_m.group(1))
    return info


def _to_platform_launcher_url(url: str, deeplink_id: str = "") -> str:
    """
    ابنِ رابط الانضمام بنفس صيغة المنصة حرفياً:
    https://teams.microsoft.com/dl/launcher/launcher.html?url=...&type=meetup-join&...
    """
    import json
    import uuid
    from urllib.parse import quote, urlencode

    url = clean_scalar(url)
    if not url:
        return ""
    low = url.lower()
    # صيغة المنصة مكتملة — أعدها كما هي
    if (
        "launcher.html" in low
        and "type=meetup-join" in low
        and "directdl=true" in low
        and "mslaunch=true" in low
    ):
        return url

    info = _extract_meeting_context(url)
    conversation = clean_scalar(info.get("conversation") or "")
    tid = clean_scalar(info.get("tid") or "")
    oid = clean_scalar(info.get("oid") or "")
    if not conversation:
        # لا نقدر نعيد البناء — إن كان launcher أعده، وإلا أعد الأصل
        if "launcher.html" in low:
            return url
        return ""

    # نفس الترميز المزدوج الذي تستخدمه المنصة: context مرة، ثم url كاملة مرة
    if tid and oid:
        ctx = json.dumps({"Tid": tid, "Oid": oid}, separators=(",", ":"))
        inner = f"/_#/l/meetup-join/{conversation}/0?context={quote(ctx, safe='')}&anon=true"
    else:
        inner = f"/_#/l/meetup-join/{conversation}/0?anon=true"

    deeplink = clean_scalar(deeplink_id) or str(uuid.uuid4())
    query = urlencode(
        {
            "url": inner,
            "type": "meetup-join",
            "deeplinkId": deeplink,
            "directDl": "true",
            "msLaunch": "true",
            "enableMobilePage": "true",
            "suppressPrompt": "true",
        },
        quote_via=quote,
        safe="",
    )
    return f"https://teams.microsoft.com/dl/launcher/launcher.html?{query}"


def _to_anonymous_light_url(url: str) -> str:
    """توافق خلفي: يعيد صيغة launcher.html للمنصة (لم نعد نحوّل إلى light-meetings)."""
    rebuilt = _to_platform_launcher_url(url)
    if rebuilt:
        return rebuilt
    # احتياط: أبقِ الرابط إن كان launcher أو meetup-join
    low = clean_scalar(url).lower()
    if "launcher.html" in low or "meetup-join" in low:
        return clean_scalar(url)
    return _to_web_teams_url(url)


def _recover_from_microsoft_login(driver) -> bool:
    """إن ظهرت شاشة Microsoft login: حاول الضيف أو أعد التوجيه لصيغة launcher المنصة."""
    current = clean_scalar(driver.current_url)
    low = current.lower()
    if "login.microsoftonline.com" not in low and "login.live.com" not in low:
        return False
    if _click_by_texts(driver, GUEST_JOIN_TEXTS, timeout=3.0):
        time.sleep(1.5)
        return True
    # فضّل آخر رابط launcher محفوظ (يحوي Tid/Oid) على رابط oauth الناقص
    source = _LAST_TEAMS_JOIN_URL or current
    platform = _to_platform_launcher_url(source) or _to_anonymous_light_url(source)
    if platform and "login.microsoftonline.com" not in platform.lower():
        _open_url(driver, platform)
        time.sleep(2.0)
        _press_escape_cancel(times=3, pause=0.2)
        _force_browser_continue(driver)
        return True
    return False


def _looks_like_login_name_field(meta: str) -> bool:
    meta = (meta or "").lower()
    reject = (
        "user",
        "username",
        "مستخدم",
        "password",
        "مرور",
        "email",
        "بريد",
        "national",
        "هوية",
        "login",
    )
    return any(r in meta for r in reject)


def _find_name_input(driver):
    if not _is_teams_prejoin_context(driver):
        return None
    selectors = [
        "input[data-tid='prejoin-display-name-input']",
        "input[placeholder*='Type your name' i]",
        "input[placeholder*='Enter your name' i]",
        "input[aria-label*='Type your name' i]",
        "input[placeholder*='اكتب اسمك']",
        "input[placeholder*='أدخل اسمك']",
        "input[aria-label*='اسم العرض']",
        "input[type='text']",
    ]
    for css in selectors:
        try:
            for el in driver.find_elements(By.CSS_SELECTOR, css):
                if not el.is_displayed():
                    continue
                meta = " ".join(
                    [
                        clean_scalar(el.get_attribute("placeholder")),
                        clean_scalar(el.get_attribute("aria-label")),
                        clean_scalar(el.get_attribute("data-tid")),
                        clean_scalar(el.get_attribute("name")),
                        clean_scalar(el.get_attribute("id")),
                    ]
                ).lower()
                if _looks_like_login_name_field(meta):
                    continue
                if css == "input[type='text']":
                    if any(m in meta for m in ("type your name", "enter your name", "display", "اكتب اسمك", "أدخل اسمك", "اسم العرض")):
                        return el
                    body = clean_scalar(driver.find_element(By.TAG_NAME, "body").text).lower()
                    if any(m in body for m in NAME_FIELD_MARKERS) or any(j in body for j in JOIN_NOW_TEXTS):
                        return el
                else:
                    return el
        except Exception:
            continue
    # Teams غالباً يستخدم Shadow DOM
    try:
        el = driver.execute_script(
            """
            function findDeep(root) {
              const sels = [
                "input[data-tid='prejoin-display-name-input']",
                "input[placeholder*='Type your name' i]",
                "input[placeholder*='Enter your name' i]",
                "input[aria-label*='name' i]",
                "input[placeholder*='اكتب اسمك']",
                "input[placeholder*='أدخل اسمك']"
              ];
              for (const s of sels) {
                try {
                  const hit = root.querySelector(s);
                  if (hit) return hit;
                } catch (e) {}
              }
              for (const node of root.querySelectorAll('*')) {
                if (node.shadowRoot) {
                  const found = findDeep(node.shadowRoot);
                  if (found) return found;
                }
              }
              return null;
            }
            return findDeep(document);
            """
        )
        if el is not None:
            return el
    except Exception:
        pass
    return None


def _press_escape_cancel(times: int = 4, pause: float = 0.25) -> None:
    """إلغاء نافذة Open Microsoft Teams النظامية (Escape = Cancel)."""
    if not sys.platform.startswith("win"):
        return
    try:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        VK_ESCAPE = 0x1B
        KEYEVENTF_KEYUP = 0x0002
        for _ in range(times):
            user32.keybd_event(VK_ESCAPE, 0, 0, 0)
            time.sleep(0.05)
            user32.keybd_event(VK_ESCAPE, 0, KEYEVENTF_KEYUP, 0)
            time.sleep(pause)
    except Exception:
        pass


def _focus_chrome_window(driver) -> None:
    try:
        driver.switch_to.window(driver.current_window_handle)
        driver.execute_script("window.focus();")
    except Exception:
        pass


def _to_web_teams_url(url: str) -> str:
    """أبقِ صيغة المنصة launcher.html إن وُجدت؛ وإلا أعد بناءها."""
    url = clean_scalar(url)
    if not url:
        return ""
    rebuilt = _to_platform_launcher_url(url)
    if rebuilt:
        return rebuilt
    return normalize_teams_launcher_url(url)


def _bypass_teams_launcher(driver) -> str:
    """
    أغلق نافذة فتح التطبيق (Cancel عبر Escape)،
    ثم اضغط «المتابعة على هذا المستعرض» (نفس سلوك المنصة مع launcher.html)،
    وإن فشل أعد فتح رابط launcher بصيغة المنصة.
    """
    _focus_chrome_window(driver)
    _press_escape_cancel(times=5, pause=0.2)
    time.sleep(0.4)

    # أولاً: ابقَ على launcher واضغط المتابعة على المستعرض
    for _ in range(4):
        cur = clean_scalar(driver.current_url).lower()
        if "login.microsoftonline.com" in cur:
            break
        _press_escape_cancel(times=2, pause=0.1)
        clicked = _force_browser_continue(driver)
        if _click_by_texts(driver, GUEST_JOIN_TEXTS, timeout=0.8):
            clicked = True
        time.sleep(0.55 if clicked else 0.25)
        cur = clean_scalar(driver.current_url).lower()
        if "launcher.html" not in cur and _teams_host_ok(cur):
            _dismiss_av_modal(driver)
            return clean_scalar(driver.current_url)
        if "launcher.html" not in cur and "microsoft.com" in cur:
            break

    current = clean_scalar(driver.current_url)
    low = current.lower()
    # إن بقينا على launcher / login / light-meetings: ابنِ صيغة المنصة
    if (
        "launcher.html" in low
        or "login.microsoftonline.com" in low
        or "/l/meetup-join/" in low
        or "light-meetings" in low
    ):
        source = _LAST_TEAMS_JOIN_URL or current
        direct = _to_platform_launcher_url(source) or _to_platform_launcher_url(current)
        if direct and direct != current and "login.microsoftonline.com" not in direct.lower():
            _open_url(driver, direct)
            time.sleep(1.0)
            _press_escape_cancel(times=2, pause=0.15)
            _force_browser_continue(driver)

    if "login.microsoftonline.com" in clean_scalar(driver.current_url).lower():
        _recover_from_microsoft_login(driver)

    for _ in range(4):
        _press_escape_cancel(times=2, pause=0.15)
        _force_browser_continue(driver)
        _click_by_texts(driver, GUEST_JOIN_TEXTS, timeout=1.2)
        cur = clean_scalar(driver.current_url).lower()
        if "login.microsoftonline.com" in cur:
            if _recover_from_microsoft_login(driver):
                time.sleep(1.0)
                continue
        if _teams_host_ok(cur) and "launcher.html" not in cur:
            break
        time.sleep(0.4)

    _dismiss_av_modal(driver)
    return clean_scalar(driver.current_url)


def _install_protocol_guards(driver) -> None:
    """منع روابط msteams: + فتح Shadow DOM + نقر تلقائي لنافذة بدون صوت/فيديو."""
    try:
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {
                "source": """
                (function() {
                  try {
                    const origAttach = Element.prototype.attachShadow;
                    Element.prototype.attachShadow = function(init) {
                      const next = Object.assign({}, init || {}, { mode: 'open' });
                      return origAttach.call(this, next);
                    };
                  } catch (e) {}

                  const block = (u) => String(u || '').toLowerCase().startsWith('msteams');
                  const origOpen = window.open;
                  window.open = function(url, ...rest) {
                    if (block(url)) return null;
                    return origOpen.call(window, url, ...rest);
                  };
                  document.addEventListener('click', function(e) {
                    const a = e.target && e.target.closest ? e.target.closest('a') : null;
                    if (a && block(a.href)) {
                      e.preventDefault();
                      e.stopPropagation();
                    }
                  }, true);

                  const avTexts = [
                    'المتابعة بدون استخدام الصوت أو الفيديو',
                    'بدون استخدام الصوت أو الفيديو',
                    'بدون استخدام الصوت',
                    'Continue without audio or video',
                    'Continue without using audio or video',
                    'continue without audio'
                  ];
                  const browserTexts = [
                    'المتابعة على هذا المستعرض', 'Continue on this browser',
                    'Join on this browser', 'المتابعة في هذا المتصفح',
                    'Join without signing in', 'الانضمام بدون تسجيل الدخول',
                    'المتابعة كزائر', 'Continue as a guest'
                  ];

                  function walk(root, acc) {
                    if (!root) return;
                    let nodes = [];
                    try {
                      nodes = Array.from(root.querySelectorAll('button,a,[role="button"],div,span,input'));
                    } catch(e) {}
                    for (const el of nodes) {
                      acc.push(el);
                      try { if (el.shadowRoot) walk(el.shadowRoot, acc); } catch(e) {}
                    }
                  }
                  function matchAny(t, list) {
                    const low = String(t || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                    if (!low || low.length > 180) return false;
                    return list.some(x => low.includes(String(x).toLowerCase()));
                  }
                  function clickEl(el) {
                    try {
                      el.scrollIntoView({block:'center'});
                      el.focus();
                      el.click();
                      return true;
                    } catch (e) {
                      try {
                        el.dispatchEvent(new MouseEvent('click', {bubbles:true, cancelable:true, view:window}));
                        return true;
                      } catch (e2) { return false; }
                    }
                  }
                  const tryClick = () => {
                    try {
                      const nodes = [];
                      walk(document, nodes);
                      let best = null, bestLen = 1e9;
                      for (const el of nodes) {
                        const t = ((el.innerText || el.textContent || el.getAttribute('aria-label') || '') + '');
                        if (!matchAny(t, avTexts)) continue;
                        if (t.trim().length < bestLen) {
                          bestLen = t.trim().length;
                          best = el;
                        }
                      }
                      if (best) { clickEl(best); return; }
                      for (const el of nodes) {
                        const t = ((el.innerText || el.textContent || el.getAttribute('aria-label') || '') + '');
                        if (matchAny(t, browserTexts)) clickEl(el);
                      }
                    } catch (e) {}
                  };
                  setInterval(tryClick, 280);
                  const obs = new MutationObserver(() => tryClick());
                  const startObs = () => {
                    try {
                      obs.observe(document.documentElement || document.body, {
                        childList: true, subtree: true, characterData: true
                      });
                    } catch (e) {}
                    tryClick();
                  };
                  if (document.readyState === 'loading') {
                    document.addEventListener('DOMContentLoaded', startObs);
                  } else {
                    startObs();
                  }
                })();
                """
            },
        )
    except Exception:
        pass
    try:
        driver.execute_script(
            """
            try {
              const origAttach = Element.prototype.attachShadow;
              Element.prototype.attachShadow = function(init) {
                const next = Object.assign({}, init || {}, { mode: 'open' });
                return origAttach.call(this, next);
              };
            } catch (e) {}
            """
        )
    except Exception:
        pass


def wait_for_prejoin_name_screen(
    driver,
    timeout: float = 55.0,
    cancel_event: Optional[Any] = None,
) -> bool:
    """الوصول لشاشة كتابة الاسم دون الضغط على Join now — بأسرع ما يمكن."""
    deadline = time.time() + timeout
    light_seen_at = None
    reloaded = False
    while time.time() < deadline:
        if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
            return False
        current = clean_scalar(driver.current_url)
        low = current.lower()
        if "jazanu.edu.sa" in low and "login" in low:
            time.sleep(0.35)
            continue
        if "login.microsoftonline.com" in low or "login.live.com" in low:
            _recover_from_microsoft_login(driver)
            time.sleep(0.5)
            continue
        if "launcher.html" in low or "هل ترغب في فتح" in (driver.title or ""):
            _bypass_teams_launcher(driver)
            continue

        if "light-meetings" in low:
            if light_seen_at is None:
                light_seen_at = time.time()
            elif not reloaded and time.time() - light_seen_at > 8.0:
                try:
                    driver.refresh()
                except Exception:
                    pass
                reloaded = True
                light_seen_at = time.time()
                time.sleep(1.0)

        _force_browser_continue(driver)
        _dismiss_av_modal(driver)

        try:
            body = clean_scalar(driver.find_element(By.TAG_NAME, "body").text).lower()
        except Exception:
            body = ""
        if "اسم المستخدم" in body and "كلمة المرور" in body and "teams." not in low:
            time.sleep(0.35)
            continue
        if (
            "don't want audio or video" in body
            or "بدون استخدام الصوت أو الفيديو" in body
            or "are you sure you don't want" in body
            or "continue without audio" in body
        ):
            _dismiss_av_modal(driver)
            time.sleep(0.4)

        name_el = _find_name_input(driver)
        if name_el is not None:
            # لا تعتبر الشاشة جاهزة وفي نافذة الصوت ظاهرة فوقها
            if _av_modal_visible(driver):
                _dismiss_av_modal(driver)
                time.sleep(0.35)
                if _av_modal_visible(driver):
                    continue
            return True
        if _is_teams_prejoin_context(driver) and (
            any(j in body for j in JOIN_NOW_TEXTS) or "الانضمام الآن" in body
        ):
            if _av_modal_visible(driver):
                _dismiss_av_modal(driver)
                time.sleep(0.35)
                if _av_modal_visible(driver):
                    continue
            return True
        if "المتابعة على هذا المستعرض" in body or "continue on this browser" in body:
            _force_browser_continue(driver)
            time.sleep(0.4)
            continue
        time.sleep(0.35)
    _dismiss_av_modal(driver)
    return _find_name_input(driver) is not None


def _open_meeting_join(driver, view_url: str, join_php: str) -> str:
    """من صفحة اللقاء إلى تبويب Teams بأسرع مسار (فضّل join.php مباشرة)."""
    view_url = clean_scalar(view_url)
    join_php = _normalize_join_php(view_url, join_php)

    # مسار سريع: افتح join.php مباشرة إن توفر
    if join_php:
        before = list(driver.window_handles)
        try:
            driver.execute_script("window.open(arguments[0], '_blank');", join_php)
            _switch_to_newest_window(driver, before, timeout=6.0)
        except Exception:
            _open_url(driver, join_php)
        time.sleep(0.35)
    elif view_url:
        _open_url(driver, view_url)
        time.sleep(0.45)
        before = list(driver.window_handles)
        clicked = _click_by_texts(
            driver,
            (
                "الانضمام إلى اللقاء",
                "انضم إلى اللقاء",
                "انضمام إلى اللقاء",
                "join meeting",
                "join the meeting",
            ),
            timeout=2.2,
        )
        if clicked:
            _switch_to_newest_window(driver, before, timeout=6.0)

    deadline = time.time() + 14
    while time.time() < deadline:
        url = clean_scalar(driver.current_url)
        low = url.lower()
        if "meetup-join" in low or "launcher.html" in low or "light-meetings" in low:
            _remember_teams_url(url)
        if "login.microsoftonline.com" in low:
            _recover_from_microsoft_login(driver)
            time.sleep(0.25)
            continue
        if "launcher.html" in low:
            # أبقِ/أعد صيغة المنصة — لا نحوّل إلى light-meetings
            platform = _to_platform_launcher_url(url)
            if platform:
                _remember_teams_url(platform)
                if platform != url:
                    _open_url(driver, platform)
                    time.sleep(0.45)
            _bypass_teams_launcher(driver)
            break
        if any(x in low for x in ("teams.microsoft.com", "teams.live.com", "meetup-join", "light-meetings")):
            platform = _to_platform_launcher_url(url)
            if platform and "launcher.html" in platform.lower():
                _remember_teams_url(platform)
                _open_url(driver, platform)
                time.sleep(0.45)
            _bypass_teams_launcher(driver)
            _dismiss_av_modal(driver)
            break
        time.sleep(0.2)
    return clean_scalar(driver.current_url)


def _complete_chrome_profile_setup(driver, student_name: str, timeout: float = 2.5) -> bool:
    """إن ظهرت شاشة تسمية بروفايل كروم: اكتب اسم الطالب واضغط تم — مهلة قصيرة لعدم تأخير الانضمام."""
    name = clean_scalar(student_name)
    if not name:
        return False
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            body = clean_scalar(driver.find_element(By.TAG_NAME, "body").text)
        except Exception:
            body = ""
        markers = (
            "يُرجى إضافة اسم",
            "يرجى إضافة اسم",
            "إضافة اسم أو تصنيف",
            "Set up your new Chrome profile",
            "name your profile",
            "Name this Chrome profile",
            "إضافة اسم لهذا الملف",
        )
        if not any(m in body for m in markers):
            return False

        filled = False
        for css in ("input[type='text']", "input"):
            try:
                for el in driver.find_elements(By.CSS_SELECTOR, css):
                    if not el.is_displayed():
                        continue
                    try:
                        el.clear()
                    except Exception:
                        pass
                    el.send_keys(name)
                    filled = True
                    break
            except Exception:
                continue
            if filled:
                break
        if not filled:
            try:
                driver.execute_script(
                    """
                    const inputs = Array.from(document.querySelectorAll('input'));
                    const el = inputs.find(i => i.offsetParent !== null) || inputs[0];
                    if (!el) return false;
                    el.focus();
                    el.value = arguments[0];
                    el.dispatchEvent(new Event('input', {bubbles:true}));
                    el.dispatchEvent(new Event('change', {bubbles:true}));
                    return true;
                    """,
                    name,
                )
                filled = True
            except Exception:
                pass

        clicked = _click_by_texts(driver, ("تم", "Done", "Finish", "Save"), timeout=2.0)
        if not clicked:
            for xp in ("//button[contains(., 'تم')]", "//button[contains(., 'Done')]"):
                try:
                    for el in driver.find_elements(By.XPATH, xp):
                        if el.is_displayed():
                            driver.execute_script("arguments[0].click();", el)
                            clicked = True
                            break
                except Exception:
                    continue
                if clicked:
                    break
        if filled and clicked:
            time.sleep(1.2)
            return True
        time.sleep(0.5)
    return False


def _create_join_chrome(profile: Path, student_name: str = ""):
    """Create or reuse the student's persistent Chrome profile."""
    import inspect
    import logging

    # إخفاء تحذيرات urllib3 المتكررة أثناء الجلسة
    logging.getLogger("urllib3.connectionpool").setLevel(logging.ERROR)

    try:
        from jazan_bot import _ensure_protocol_block_preferences

        _ensure_protocol_block_preferences(profile, profile_display_name=student_name)
    except Exception:
        pass

    reuse_profile = profile_is_active(profile)
    debugger_address = profile_debugger_address(profile) if reuse_profile else None
    if reuse_profile and not debugger_address:
        raise RuntimeError("بروفايل Chrome مفتوح لكن تعذّر الاتصال بمتصفحه.")
    params = set(inspect.signature(init_chrome_driver).parameters)
    if reuse_profile and "debugger_address" not in params:
        raise RuntimeError("إصدار مشغل Chrome الحالي لا يدعم إعادة استخدام البروفايل المفتوح.")
    if not reuse_profile and "user_data_dir" not in params:
        raise RuntimeError("إصدار مشغل Chrome الحالي لا يدعم بروفايل الطالب المشترك.")
    kwargs: Dict[str, Any] = {"headless": False, "fast": True}
    if reuse_profile:
        kwargs["debugger_address"] = debugger_address
    else:
        kwargs["user_data_dir"] = profile
    if "allow_edge_fallback" in params:
        kwargs["allow_edge_fallback"] = False
    if "block_av" in params:
        kwargs["block_av"] = True
    if "disable_images" in params:
        kwargs["disable_images"] = False
    if "profile_display_name" in params:
        kwargs["profile_display_name"] = student_name
    if "detach" in params:
        kwargs["detach"] = True
    driver = init_chrome_driver(**kwargs)
    if reuse_profile:
        try:
            driver.switch_to.new_window("tab")
            driver.execute_cdp_cmd("Page.bringToFront", {})
            driver.maximize_window()
        except Exception as exc:
            raise RuntimeError(f"تعذر فتح تبويب لقاء جديد في Chrome المفتوح: {exc}") from exc
    return _configure_join_driver(driver)


def _configure_join_driver(driver):
    try:
        driver.set_page_load_timeout(45)
        driver.set_script_timeout(40)
        driver.command_executor.client_config.timeout = 90
    except Exception:
        pass
    return driver


def _finish_keep_open(driver) -> None:
    """اترك بروفايل الطالب مفتوحاً — لا تغلقه إلا إذا أغلقه الطالب يدوياً."""
    release_driver_keep_browser(driver)


def launch_student_to_prejoin(
    student: pd.Series,
    view_url: str,
    join_php_url: str = "",
    teams_url: str = "",
    keep_open: bool = True,
    fast: bool = True,
    on_stage: Optional[Callable[[str], None]] = None,
    cancel_event: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    بروفايل باسم الطالب → جامعة → LMS → صفحة اللقاء → زر الانضمام
    → Teams → بدون صوت/فيديو → كتابة الاسم → Join now.
    on_stage يُستدعى عند: profile / login / lms / join / prejoin / in_meeting
    """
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
        result_obj["message"] = "أُوقفت العملية بواسطة المستخدم — تم إيقاف الزر الشامل"
        # عند الإلغاء نغلق المتصفح الجاري كأنه إيقاف يدوي للعملية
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
    view_url = clean_scalar(view_url)
    join_php_url = clean_scalar(join_php_url)
    if not view_url and not join_php_url:
        teams_fallback = _to_web_teams_url(teams_url)
        if not teams_fallback:
            result["message"] = "لا يوجد رابط صفحة اللقاء"
            return result
        view_url = teams_fallback

    if _cancelled():
        result["stage"] = "cancelled"
        result["message"] = "أُوقفت العملية بواسطة المستخدم — تم إيقاف الزر الشامل"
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
        _complete_chrome_profile_setup(driver, student_name)
        if _cancelled():
            return _abort_cancelled(driver, result)

        needs_platform = (
            "jazanu.edu.sa" in view_url.lower()
            or "teammeeting" in view_url.lower()
            or bool(join_php_url)
        )
        if needs_platform:
            result["stage"] = "login"
            _emit("login")
            if _cancelled():
                return _abort_cancelled(driver, result)
            logged_in = False
            try:
                logged_in = ensure_university_login(driver, student, fast=bool(fast))
            except Exception:
                logged_in = False
            if not logged_in:
                time.sleep(0.4)
                try:
                    logged_in = ensure_university_login(driver, student, fast=False)
                except Exception as exc:
                    result["message"] = f"فشل تسجيل الدخول: {exc.__class__.__name__} — النافذة بقيت مفتوحة."
                    result["stage"] = "error"
                    if keep_open:
                        _finish_keep_open(driver)
                    else:
                        force_close_driver(driver)
                    result["driver"] = None
                    return result
            if not logged_in:
                result["message"] = "فشل تسجيل الدخول — النافذة بقيت مفتوحة."
                result["stage"] = "error"
                if keep_open:
                    _finish_keep_open(driver)
                else:
                    force_close_driver(driver)
                result["driver"] = None
                return result
            if _cancelled():
                return _abort_cancelled(driver, result)

            # إشارة مبكرة لبدء الطالب التالي في الزر الشامل
            result["stage"] = "session_check"
            lms_ok = False
            for attempt in range(2 if fast else 3):
                if _cancelled():
                    return _abort_cancelled(driver, result)
                try:
                    lms_ok = bool(navigate_to_lms_fast(driver) if fast else navigate_to_lms(driver))
                except Exception:
                    lms_ok = False
                if lms_ok:
                    break
                time.sleep(0.4)
                try:
                    login_student(driver, student, fast=False)
                except Exception:
                    pass
                time.sleep(0.35)
            if not lms_ok:
                result["message"] = "فشل الدخول لمنصة LMS — النافذة بقيت مفتوحة."
                result["url"] = clean_scalar(driver.current_url)
                result["stage"] = "error"
                if keep_open:
                    _finish_keep_open(driver)
                else:
                    force_close_driver(driver)
                result["driver"] = None
                return result

            if _cancelled():
                return _abort_cancelled(driver, result)

            result["stage"] = "join"
            _emit("join")
            if not join_php_url:
                join_php_url = _normalize_join_php(view_url, "")
            url = _open_meeting_join(driver, view_url, join_php_url)
            if "login" in url.lower() and "jazanu.edu.sa" in url.lower():
                try:
                    navigate_to_lms_fast(driver)
                except Exception:
                    pass
                url = _open_meeting_join(driver, view_url, join_php_url)
            result["url"] = _bypass_teams_launcher(driver) or url
        else:
            result["stage"] = "teams_open"
            _emit("join")
            if _cancelled():
                return _abort_cancelled(driver, result)
            _open_url(driver, view_url)
            time.sleep(0.6)
            result["url"] = _bypass_teams_launcher(driver)

        if _cancelled():
            return _abort_cancelled(driver, result)

        result["stage"] = "prejoin"
        _emit("prejoin")
        prejoin_timeout = 18.0 if fast else 50.0
        reached = wait_for_prejoin_name_screen(
            driver, timeout=prejoin_timeout, cancel_event=cancel_event
        )
        if _cancelled():
            return _abort_cancelled(driver, result)

        # فشل سريع: لا تشغّل دورة انضمام طويلة إن لم تُفتح شاشة الاسم
        if not reached:
            result["joined"] = False
            result["ok"] = False
            result["stage"] = "prejoin_failed"
            result["url"] = clean_scalar(driver.current_url)
            result["message"] = (
                "تعذر الوصول لشاشة الاسم — النافذة بقيت مفتوحة للطالب التالي."
            )
            if keep_open:
                _finish_keep_open(driver)
            else:
                force_close_driver(driver)
            result["driver"] = None
            return result

        join_timeout = 18.0 if fast else 55.0
        confirm_timeout = 8.0 if fast else 12.0
        join_info = _complete_student_join(
            driver,
            student_name,
            timeout=join_timeout,
            cancel_event=cancel_event,
            confirm_timeout=confirm_timeout,
        )
        if join_info.get("cancelled") or _cancelled():
            return _abort_cancelled(driver, result)
        result["url"] = clean_scalar(driver.current_url)
        if join_info.get("joined") and join_info.get("name_filled"):
            result["ok"] = True
            result["joined"] = True
            result["stage"] = "in_meeting"
            result["message"] = join_info.get("message", "") or "دخل المحاضرة."
            _emit("in_meeting")
            if keep_open:
                _finish_keep_open(driver)
            else:
                force_close_driver(driver)
            result["driver"] = None
            return result

        # لم يُؤكَّد الدخول — تجاوز سريع واترك النافذة مفتوحة
        result["ok"] = False
        result["joined"] = False
        result["stage"] = "skipped"
        result["message"] = join_info.get("message") or (
            "تعذر إكمال الاسم/الانضمام/التأكيد — النافذة بقيت مفتوحة."
        )
        if keep_open:
            _finish_keep_open(driver)
        else:
            force_close_driver(driver)
        result["driver"] = None
        return result
    except Exception as exc:
        if _cancelled():
            return _abort_cancelled(driver, result)
        result["ok"] = False
        result["joined"] = False
        result["stage"] = "error"
        result["message"] = f"{exc.__class__.__name__}: {exc} — النافذة بقيت مفتوحة."
        if keep_open:
            _finish_keep_open(driver)
        else:
            force_close_driver(driver)
        result["driver"] = None
        return result


def launch_student_via_lms_shift(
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
        next_weekday_date,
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
        university_ok = False
        try:
            university_ok = bool(ensure_university_login(driver, student, fast=True))
        except Exception:
            university_ok = False
        if not university_ok:
            try:
                university_ok = bool(ensure_university_login(driver, student, fast=False))
            except Exception:
                university_ok = False

        if not university_ok:
            return _fail_keep_open(
                driver,
                result,
                stage="error",
                message="تعذر تسجيل الدخول إلى جامعة جازان من صفحة /login.",
            )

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
                message=(
                    "تم التحقق من جلسة جامعة جازان لكن تعذّر فتح المنصة التعليمية عبر الخدمات الإلكترونية "
                    f"(الموقع الحالي: {clean_scalar(driver.current_url)})"
                ),
            )
        result["stage"] = "lms"
        _emit("lms")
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
            ref_date = next_weekday_date(target_day, now)

            filtered = [
                m
                for m in meetings
                if meeting_matches_filters(m, target_day, target_shift, reference_date=ref_date)
            ]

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
                    "لم يُعثر على لقاء يطابق اليوم والفترة المحددين في المنصة"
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


def spawn_join_process(
    academic_id: str,
    view_url: str = "",
    join_php_url: str = "",
    teams_url: str = "",
    target_day: str = "",
    target_shift: str = "الكل",
) -> int:
    """تشغيل الانضمام في عملية منفصلة عبر مسار المنصة الكامل (النافذة تبقى للطالب)."""
    import logging
    import subprocess

    logging.getLogger("urllib3.connectionpool").setLevel(logging.ERROR)

    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--academic-id",
        clean_scalar(academic_id),
    ]
    if clean_scalar(target_day):
        cmd.extend(["--target-day", clean_scalar(target_day)])
    if clean_scalar(target_shift):
        cmd.extend(["--target-shift", clean_scalar(target_shift)])
    # روابط مجمّعة اختيارية — احتياط إن فشل الاكتشاف داخل LMS
    if clean_scalar(view_url):
        cmd.extend(["--view-url", clean_scalar(view_url)])
    if clean_scalar(join_php_url):
        cmd.extend(["--join-php", clean_scalar(join_php_url)])
    _ = teams_url  # لا نمرّر رابط Teams المختصر حتى لا يتخطى المنصة
    kwargs: Dict[str, Any] = {"cwd": str(BASE_DIR)}
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    with TEAMS_LAUNCH_LOG.open("ab") as launch_log:
        launch_log.write(
            f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] بدء تشغيل لقاء Teams.\n".encode(
                "utf-8"
            )
        )
        launch_log.flush()
        process = subprocess.Popen(
            cmd,
            stdout=launch_log,
            stderr=subprocess.STDOUT,
            **kwargs,
        )
    return int(process.pid)


def spawn_join_all(
    rows: List[Dict[str, str]],
    stagger_seconds: float = 1.2,
    target_day: str = "",
    target_shift: str = "الكل",
) -> int:
    """
    توافق خلفي: يطلق العمليات متتابعة بفاصل قصير (بدون انتظار اكتمال الانضمام).
    للتشغيل التسلسلي مع تقدّم حي استخدم run_magic_join_sequential.
    """
    launched = 0
    seen: set[str] = set()
    for row in rows:
        academic_id = clean_scalar(row.get("الرقم الجامعي", ""))
        page_url = clean_scalar(row.get("رابط صفحة اللقاء", ""))
        join_php = clean_scalar(row.get("رابط join.php", ""))
        status = clean_scalar(row.get("حالة اللقاء", ""))
        day = clean_scalar(row.get("اليوم", "")) or clean_scalar(target_day)
        shift = clean_scalar(row.get("الدوام", "")) or clean_scalar(target_shift) or "الكل"
        if not academic_id or academic_id in seen:
            continue
        if status == "قادمة":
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
        time.sleep(max(0.4, stagger_seconds))
    return launched


def run_magic_join_sequential(
    students_df: pd.DataFrame,
    rows: List[Dict[str, str]],
    progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    cancel_event: Optional[Any] = None,
    target_day: str = "",
    target_shift: str = "الكل",
) -> List[Dict[str, Any]]:
    """
    الزر الشامل المتوازي جزئياً عبر مسار المنصة الكامل:
    بروفايل → دخول → خدمات → LMS → اكتشاف لقاء الفترة → Teams.
    ابدأ بالطالب 1؛ عند وصوله للمنصة التعليمية ابدأ الطالب 2 فوراً.
    """
    import threading
    from queue import Empty, Queue

    def _cancelled() -> bool:
        return cancel_event is not None and bool(getattr(cancel_event, "is_set", lambda: False)())

    seen: set[str] = set()
    queue_rows: List[Dict[str, str]] = []
    default_day = clean_scalar(target_day)
    default_shift = clean_scalar(target_shift) or "الكل"
    for row in rows:
        academic_id = clean_scalar(row.get("الرقم الجامعي", ""))
        if not academic_id or academic_id in seen:
            continue
        status = clean_scalar(row.get("حالة اللقاء", ""))
        if status == "قادمة":
            continue
        has_lecture = clean_scalar(row.get("يوجد محاضرة بالجدول", "")) in {
            "نعم",
            "1",
            "true",
            "True",
        } or status in {"جارية", "غير متاح", "", "يوجد محاضرة بلا رابط"}
        page_url = clean_scalar(row.get("رابط صفحة اللقاء", ""))
        join_php = clean_scalar(row.get("رابط join.php", ""))
        # يكفي وجود محاضرة بالجدول أو رابط — الاكتشاف يتم داخل LMS
        if not has_lecture and not (page_url or join_php):
            continue
        seen.add(academic_id)
        queue_rows.append(
            {
                "الرقم الجامعي": academic_id,
                "اسم الطالب": clean_scalar(row.get("اسم الطالب", "")),
                "رابط صفحة اللقاء": page_url,
                "رابط join.php": join_php,
                "حالة اللقاء": status,
                "اليوم": clean_scalar(row.get("اليوم", "")) or default_day,
                "الدوام": clean_scalar(row.get("الدوام", "")) or default_shift,
            }
        )

    total = len(queue_rows)
    if total == 0:
        return []

    results: List[Optional[Dict[str, Any]]] = [None] * total
    results_lock = threading.Lock()
    start_lock = threading.Lock()
    next_to_start = [0]
    threads: List[threading.Thread] = []
    event_q: Queue = Queue()

    def _push(ev: Dict[str, Any]) -> None:
        event_q.put(ev)

    def _joined_count() -> int:
        with results_lock:
            return sum(1 for r in results if r and r.get("joined"))

    def _start_next() -> None:
        if _cancelled():
            return
        with start_lock:
            if next_to_start[0] >= total:
                return
            index = next_to_start[0]
            next_to_start[0] += 1
        t = threading.Thread(target=_worker, args=(index,), daemon=True)
        threads.append(t)
        t.start()

    def _worker(index: int) -> None:
        row = queue_rows[index]
        academic_id = row["الرقم الجامعي"]
        name = row["اسم الطالب"] or academic_id
        lms_signaled = False

        if _cancelled():
            entry = {
                "ok": False,
                "joined": False,
                "cancelled": True,
                "student": name,
                "academic_id": academic_id,
                "stage": "cancelled",
                "url": "",
                "message": "أُوقفت العملية بواسطة المستخدم",
                "profile": "",
            }
            with results_lock:
                results[index] = entry
            _push(
                {
                    "index": index,
                    "total": total,
                    "phase": "cancelled",
                    "name": name,
                    "academic_id": academic_id,
                    "joined": False,
                    "message": entry["message"],
                    "joined_count": _joined_count(),
                }
            )
            return

        def on_stage(stage: str) -> None:
            nonlocal lms_signaled
            _push(
                {
                    "index": index,
                    "total": total,
                    "phase": stage,
                    "name": name,
                    "academic_id": academic_id,
                    "joined_count": _joined_count(),
                }
            )
            if stage == "lms" and not lms_signaled:
                lms_signaled = True
                if not _cancelled():
                    _start_next()

        _push(
            {
                "index": index,
                "total": total,
                "phase": "start",
                "name": name,
                "academic_id": academic_id,
                "joined_count": _joined_count(),
            }
        )
        try:
            raw = launch_from_dashboard_row(
                students_df,
                academic_id=academic_id,
                view_url=row.get("رابط صفحة اللقاء", ""),
                join_php_url=row.get("رابط join.php", ""),
                target_day=row.get("اليوم", "") or default_day,
                target_shift=row.get("الدوام", "") or default_shift,
                keep_open=True,
                fast=True,
                on_stage=on_stage,
                cancel_event=cancel_event,
            )
            entry = {
                "ok": bool(raw.get("ok")) and bool(raw.get("joined")),
                "joined": bool(raw.get("joined")),
                "cancelled": bool(raw.get("cancelled"))
                or clean_scalar(raw.get("stage", "")) == "cancelled",
                "student": clean_scalar(raw.get("student", "")) or name,
                "academic_id": academic_id,
                "stage": clean_scalar(raw.get("stage", "")),
                "url": clean_scalar(raw.get("url", "")),
                "message": clean_scalar(raw.get("message", "")),
                "profile": clean_scalar(raw.get("profile", "")),
            }
        except Exception as exc:
            entry = {
                "ok": False,
                "joined": False,
                "cancelled": _cancelled(),
                "student": name,
                "academic_id": academic_id,
                "stage": "cancelled" if _cancelled() else "error",
                "url": "",
                "message": (
                    "أُوقفت العملية بواسطة المستخدم"
                    if _cancelled()
                    else f"{exc.__class__.__name__}: {exc} — تم التجاوز السريع."
                ),
                "profile": "",
            }
        if not lms_signaled and not _cancelled():
            _start_next()
        with results_lock:
            results[index] = entry
        stage = clean_scalar(entry.get("stage", ""))
        if entry.get("cancelled"):
            phase = "cancelled"
        elif entry.get("joined"):
            phase = "done"
        elif stage in {"skipped", "prejoin_failed", "error", "no_meeting"}:
            phase = stage if stage != "no_meeting" else "skipped"
        else:
            phase = "skipped" if not entry.get("ok") else "done"
        _push(
            {
                "index": index,
                "total": total,
                "phase": phase,
                "name": entry["student"],
                "academic_id": academic_id,
                "ok": entry["ok"],
                "joined": entry["joined"],
                "message": entry["message"],
                "joined_count": _joined_count(),
                "result": entry,
            }
        )

    if not _cancelled():
        _start_next()

    while True:
        drained = False
        while True:
            try:
                ev = event_q.get_nowait()
                drained = True
                if progress_callback:
                    try:
                        progress_callback(ev)
                    except Exception:
                        pass
            except Empty:
                break
        alive = any(t.is_alive() for t in list(threads))
        if not alive and not drained:
            while True:
                try:
                    ev = event_q.get_nowait()
                    if progress_callback:
                        try:
                            progress_callback(ev)
                        except Exception:
                            pass
                except Empty:
                    break
            break
        time.sleep(0.15)

    with results_lock:
        for i, row in enumerate(queue_rows):
            if results[i] is None:
                name = row["اسم الطالب"] or row["الرقم الجامعي"]
                results[i] = {
                    "ok": False,
                    "joined": False,
                    "cancelled": True,
                    "student": name,
                    "academic_id": row["الرقم الجامعي"],
                    "stage": "cancelled",
                    "url": "",
                    "message": "أُوقفت العملية بواسطة المستخدم قبل البدء",
                    "profile": "",
                }

    if _cancelled() and progress_callback:
        try:
            progress_callback(
                {
                    "index": total,
                    "total": total,
                    "phase": "stopped",
                    "name": "",
                    "message": "تم إيقاف الزر الشامل بالكامل",
                    "joined_count": sum(1 for r in results if r and r.get("joined")),
                }
            )
        except Exception:
            pass

    return [r for r in results if r is not None]


class MagicJoinJob:
    """حالة تشغيل الزر الشامل في الخلفية مع دعم الإلغاء."""

    def __init__(self) -> None:
        import threading

        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.running = False
        self.finished = False
        self.cancelled = False
        self.total = 0
        self.done = 0
        self.joined: List[str] = []
        self.failed: List[str] = []
        self.current = ""
        self.stage = ""
        self.results: List[Dict[str, Any]] = []
        self.error = ""

    def request_cancel(self) -> None:
        self.cancel.set()
        with self.lock:
            self.cancelled = True
            self.stage = "جاري الإيقاف…"

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "running": self.running,
                "finished": self.finished,
                "cancelled": self.cancelled,
                "total": self.total,
                "done": self.done,
                "joined": list(self.joined),
                "failed": list(self.failed),
                "current": self.current,
                "stage": self.stage,
                "error": self.error,
            }


def start_magic_join_job(
    students_df: pd.DataFrame,
    rows: List[Dict[str, str]],
    target_day: str = "",
    target_shift: str = "الكل",
) -> "MagicJoinJob":
    """تشغيل الزر الشامل في خيط خلفية مع إمكانية الإلغاء من الواجهة."""
    import threading

    job = MagicJoinJob()
    job.total = len(rows)
    job.running = True

    stage_ar = {
        "start": "بدء فتح البروفايل",
        "profile": "تهيئة بروفايل كروم",
        "login": "تسجيل الدخول للمنصة",
        "lms": "وصل للمنصة التعليمية — بدء الطالب التالي",
        "discover": "اكتشاف محاضرة الفترة",
        "join": "فتح اللقاء والانتقال إلى Teams",
        "prejoin": "شاشة الاسم والانضمام",
        "in_meeting": "دخل المحاضرة (مؤكد)",
        "done": "اكتمل هذا الطالب",
        "cancelled": "أُلغي",
        "stopped": "تم إيقاف العملية",
        "skipped": "تعذر التأكيد — تم التجاوز",
        "prejoin_failed": "تعذر شاشة الاسم — تم التجاوز",
        "no_meeting": "لم يُعثر على لقاء للفترة",
        "error": "خطأ — تم التجاوز السريع",
    }

    def _runner() -> None:
        try:

            def on_progress(event: Dict[str, Any]) -> None:
                phase = str(event.get("phase", ""))
                name = clean_scalar(event.get("name", ""))
                msg = clean_scalar(event.get("message", ""))
                with job.lock:
                    if name:
                        job.current = name
                    label = stage_ar.get(phase, phase or "…")
                    if phase in {"done", "cancelled", "skipped", "prejoin_failed", "error", "no_meeting"} and msg:
                        job.stage = msg[:90]
                    else:
                        job.stage = label
                    if phase in {"done", "cancelled", "skipped", "prejoin_failed", "error", "no_meeting"}:
                        job.done = max(job.done, int(event.get("index", 0)) + 1)
                        if event.get("joined"):
                            if name and name not in job.joined:
                                job.joined.append(name)
                            job.failed = [x for x in job.failed if x != name]
                        else:
                            if name and name not in job.failed and name not in job.joined:
                                job.failed.append(name)
                    elif phase == "in_meeting":
                        if name and name not in job.joined:
                            job.joined.append(name)
                        job.stage = stage_ar["in_meeting"]
                    elif phase == "stopped":
                        job.cancelled = True
                        job.stage = stage_ar["stopped"]

            results = run_magic_join_sequential(
                students_df,
                rows,
                progress_callback=on_progress,
                cancel_event=job.cancel,
                target_day=target_day,
                target_shift=target_shift,
            )
            with job.lock:
                job.results = results
                job.done = len(results)
                job.joined = [
                    clean_scalar(r.get("student", ""))
                    for r in results
                    if r.get("joined") and clean_scalar(r.get("student", ""))
                ]
                job.failed = [
                    clean_scalar(r.get("student", ""))
                    for r in results
                    if (not r.get("joined")) and clean_scalar(r.get("student", ""))
                ]
                job.cancelled = bool(job.cancel.is_set()) or any(
                    r.get("cancelled") for r in results
                )
                job.finished = True
                job.running = False
                job.current = ""
                job.stage = "تم الإيقاف" if job.cancelled else "اكتمل"
        except Exception as exc:
            with job.lock:
                job.error = f"{exc.__class__.__name__}: {exc}"
                job.finished = True
                job.running = False
                job.stage = "خطأ"

    threading.Thread(target=_runner, daemon=True).start()
    return job


def find_student_by_ids(students_df: pd.DataFrame, academic_id: str = "", national_id: str = "") -> Optional[pd.Series]:
    academic_id = clean_scalar(academic_id)
    national_id = clean_scalar(national_id)
    if academic_id:
        for column in ("الرقم الجامعي", "الرقم الاكاديمي"):
            if column in students_df.columns:
                hit = students_df[students_df[column].map(clean_scalar) == academic_id]
                if not hit.empty:
                    return hit.iloc[0]
    if national_id and "رقم الهوية" in students_df.columns:
        hit = students_df[students_df["رقم الهوية"].map(clean_scalar) == national_id]
        if not hit.empty:
            return hit.iloc[0]
    return None


def launch_from_dashboard_row(
    students_df: pd.DataFrame,
    academic_id: str,
    view_url: str = "",
    join_php_url: str = "",
    teams_url: str = "",
    target_day: str = "",
    target_shift: str = "الكل",
    keep_open: bool = True,
    fast: bool = True,
    on_stage: Optional[Callable[[str], None]] = None,
    cancel_event: Optional[Any] = None,
) -> Dict[str, Any]:
    student = find_student_by_ids(students_df, academic_id=academic_id)
    if student is None:
        return {
            "ok": False,
            "joined": False,
            "student": "",
            "academic_id": academic_id,
            "profile": "",
            "stage": "lookup",
            "url": "",
            "message": "لم يُعثر على بيانات الطالب في ملف ابوبكر",
            "driver": None,
        }
    # المسار الافتراضي: اكتشاف اللقاء داخل LMS حسب اليوم/الفترة
    if clean_scalar(target_day) or clean_scalar(target_shift):
        return launch_student_via_lms_shift(
            student,
            target_day=target_day,
            target_shift=target_shift or "الكل",
            view_url=view_url,
            join_php_url=join_php_url,
            keep_open=keep_open,
            fast=fast,
            on_stage=on_stage,
            cancel_event=cancel_event,
        )
    # توافق خلفي: روابط مباشرة إن لم يُمرَّر يوم/فترة
    return launch_student_to_prejoin(
        student,
        view_url=view_url,
        join_php_url=join_php_url,
        teams_url=teams_url,
        keep_open=keep_open,
        fast=fast,
        on_stage=on_stage,
        cancel_event=cancel_event,
    )


def _cli_section8_first() -> int:
    students = load_students_from_excel(BASE_DIR / "ابوبكر.xlsx")
    section = students[students["الشعبة"].map(clean_scalar) == "8"].reset_index(drop=True)
    if section.empty:
        print("FAIL: no students in section 8")
        return 2
    student = section.iloc[0]
    print("STUDENT", student_display_name(student), student_academic_id(student))

    from datetime import datetime

    from assignment_checker import LMS_MY_COURSES_URL
    from teams_meeting_helper import collect_teammeeting_links, meeting_matches_filters

    weekday_map = {
        0: "الاثنين",
        1: "الثلاثاء",
        2: "الاربعاء",
        3: "الخميس",
        4: "الجمعة",
        5: "السبت",
        6: "الاحد",
    }
    target_day = weekday_map[datetime.now().weekday()]
    today_str = datetime.now().strftime("%Y-%m-%d")

    # اكتشاف اللقاء بمتصفح مؤقت ثم الانضمام عبر المسار الكامل + بروفايل باسم الطالب
    discover = None
    try:
        discover = init_chrome_driver(headless=False, fast=True, block_av=True, disable_images=False)
        try:
            discover.set_page_load_timeout(60)
            discover.set_script_timeout(45)
            discover.command_executor.client_config.timeout = 90
        except Exception:
            pass
        if not login_student(discover, student, fast=False):
            print("FAIL: login discover")
            force_close_driver(discover)
            return 6
        print("LOGIN ok")
        if not navigate_to_lms(discover):
            print("FAIL: lms")
            force_close_driver(discover)
            return 7
        print("LMS ok")
        _open_url(discover, LMS_MY_COURSES_URL)
        time.sleep(1.2)
        meetings = collect_teammeeting_links(discover)
        print("MEETINGS_FOUND", len(meetings))
        filtered = [m for m in meetings if meeting_matches_filters(m, target_day, "الكل")] or meetings
        if not filtered:
            print("FAIL: no meetings")
            force_close_driver(discover)
            return 3
        candidate = filtered[0]
        for m in filtered:
            title = clean_scalar(m.get("عنوان اللقاء", ""))
            if today_str in title:
                candidate = m
                if "19:00" in title:
                    break
        view_url = clean_scalar(candidate.get("رابط صفحة اللقاء", ""))
        print("TARGET", candidate.get("اسم المادة"), candidate.get("عنوان اللقاء"), view_url)
        if not view_url:
            print("FAIL: no view url")
            force_close_driver(discover)
            return 4
    finally:
        force_close_driver(discover)

    result = launch_student_to_prejoin(student, view_url=view_url, keep_open=True)
    driver = result.get("driver")
    final_url = clean_scalar(result.get("url", ""))
    name_el = _find_name_input(driver) if driver is not None else None
    ok = bool(result.get("ok")) or name_el is not None
    message = clean_scalar(result.get("message", ""))
    profile = clean_scalar(result.get("profile", ""))
    print("LAUNCH ok=", ok, "stage=", result.get("stage"), "url=", final_url)
    print("MSG", message)
    print("PROFILE", profile)
    out = BASE_DIR / "debug_logs" / "section8_prejoin_proof.txt"
    out.parent.mkdir(exist_ok=True)
    shot = BASE_DIR / "debug_logs" / "section8_prejoin_proof.png"
    if driver is not None:
        try:
            driver.save_screenshot(str(shot))
            print("SCREENSHOT", shot)
        except Exception as exc:
            print("SCREENSHOT_FAIL", exc)
    out.write_text(
        "\n".join(
            [
                f"student={student_display_name(student)}",
                f"academic_id={student_academic_id(student)}",
                f"ok={ok}",
                f"stage={result.get('stage')}",
                f"course={clean_scalar(candidate.get('اسم المادة', ''))}",
                f"title={clean_scalar(candidate.get('عنوان اللقاء', ''))}",
                f"view_url={view_url}",
                f"url={final_url}",
                f"profile={profile}",
                f"message={message}",
                f"name_input={'yes' if name_el is not None else 'no'}",
            ]
        ),
        encoding="utf-8",
    )
    print("SAVED", out)
    print("BROWSER_LEFT_OPEN_UNTIL_USER_CLOSES")
    if driver is not None:
        _finish_keep_open(driver)
    return 0 if ok else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Teams pre-join profile launcher")
    parser.add_argument("--section8-first", action="store_true", help="Prove first student in section 8")
    parser.add_argument("--academic-id", default="")
    parser.add_argument("--view-url", default="")
    parser.add_argument("--join-php", default="")
    parser.add_argument("--teams-url", default="")
    parser.add_argument("--target-day", default="")
    parser.add_argument("--target-shift", default="الكل")
    args = parser.parse_args(argv)

    if args.section8_first:
        return _cli_section8_first()

    if not args.academic_id:
        parser.error("provide --section8-first or --academic-id")
    # يكفي academic-id مع يوم/فترة لاكتشاف اللقاء داخل LMS
    if not (args.view_url or args.teams_url or args.join_php or args.target_day or args.target_shift):
        parser.error("provide --target-day/--target-shift or --view-url/--join-php/--teams-url")

    students = load_students_from_excel(BASE_DIR / "ابوبكر.xlsx")
    result = launch_from_dashboard_row(
        students,
        academic_id=args.academic_id,
        view_url=args.view_url,
        join_php_url=args.join_php,
        teams_url=args.teams_url,
        target_day=args.target_day,
        target_shift=args.target_shift or "الكل",
        keep_open=True,
    )
    print(result["ok"], result["stage"], result["url"], result["message"])
    # النافذة تبقى مفتوحة عبر detach — لا نغلقها ولا ننتظر ثم نخرج فيُغلق المتصفح
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    if sys.platform.startswith("win"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    # تقليل ضجيج Retry عند إغلاق جلسات مؤقتة
    import logging

    logging.getLogger("urllib3.connectionpool").setLevel(logging.ERROR)
    logging.getLogger("selenium.webdriver.remote.remote_connection").setLevel(logging.ERROR)
    raise SystemExit(main())
