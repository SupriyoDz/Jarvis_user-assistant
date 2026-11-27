"""Opaque-box E2E tests for F4–F11 (Core Actions & VoiceService).

Covers Tiers 1 & 2 (80 tests total: 5 Tier 1 + 5 Tier 2 per feature):
- F4: greeting (`wish_me` / `ActionRegistry.execute("greeting", ...)`)
- F5: time (`get_current_time` / `ActionRegistry.execute("time", ...)`)
- F6: wikipedia (`search_wikipedia` / `ActionRegistry.execute("wikipedia", ...)`)
- F7: google_search (`search_google` / `ActionRegistry.execute("google_search", ...)`)
- F8: web links & YouTube (`youtube`, `play_youtube`, `spotify`, `instagram`)
- F9: whatsapp (`send_whatsapp_message` / `ActionRegistry.execute("whatsapp", ...)`)
- F10: email (`send_email` / `ActionRegistry.execute("email", ...)`)
- F11: VoiceService (`speak`, `listen`, lazy init, hardware error handling)
"""

from __future__ import annotations

from datetime import datetime
from email.message import EmailMessage
import json
from pathlib import Path
import re
import smtplib
import subprocess
import sys
import tempfile
from typing import Any, Dict, Optional
import unittest
from unittest.mock import patch

import requests

from tests_e2e.helpers import (
    DUMMY_EMAIL,
    DUMMY_PHONE,
    DUMMY_RECIPIENT_EMAIL,
    DUMMY_SMTP_PASSWORD,
    FakePyWhatKit,
    FakePyWhatKitLoader,
    FakeSMTPConnection,
    FakeSMTPFactory,
    FakeSTTAdapter,
    FakeSTTFactory,
    FakeTTSEngine,
    FakeTTSFactory,
    FakeVoiceInfo,
    FakeWebBrowser,
    FakeWikipedia,
    FixedClock,
    PROJECT_ROOT,
    PYTHON_EXE,
    build_test_config,
    clean_env_vars,
    require_attr,
    require_module,
)


def _build_registry(
    *,
    env_values: Optional[Dict[str, str]] = None,
    webbrowser_open: Optional[FakeWebBrowser] = None,
    wikipedia_mod: Optional[FakeWikipedia] = None,
    pywhatkit_loader: Optional[FakePyWhatKitLoader] = None,
    smtp_factory: Optional[FakeSMTPFactory] = None,
    clock: Optional[Any] = None,
) -> Any:
    ActionRegistry = require_attr("jarvis.actions", "ActionRegistry")
    with tempfile.TemporaryDirectory() as tmp:
        cfg = build_test_config(tmp_dir=Path(tmp), env_values=env_values or {})
    return ActionRegistry(
        config=cfg,
        webbrowser_open=webbrowser_open or FakeWebBrowser(),
        wikipedia_mod=wikipedia_mod or FakeWikipedia(),
        pywhatkit_loader=pywhatkit_loader or FakePyWhatKitLoader(),
        smtp_factory=smtp_factory or FakeSMTPFactory(),
        clock=clock or FixedClock(),
    )


def _build_voice_service(
    *,
    env_values: Optional[Dict[str, str]] = None,
    tts_factory: Optional[FakeTTSFactory] = None,
    stt_factory: Optional[FakeSTTFactory] = None,
) -> Any:
    VoiceService = require_attr("jarvis.voice", "VoiceService")
    with tempfile.TemporaryDirectory() as tmp:
        cfg = build_test_config(tmp_dir=Path(tmp), env_values=env_values or {})
    return VoiceService(
        config=cfg,
        tts_factory=tts_factory if tts_factory is not None else FakeTTSFactory(),
        stt_factory=stt_factory if stt_factory is not None else FakeSTTFactory(),
    )


class TestGreetingActionE2E(unittest.TestCase):
    """F4: Time-based Greeting (`greeting`) — Tiers 1 & 2."""

    def test_T1_F04_01_morning_greeting(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 9, 0, 0))
        registry = _build_registry(clock=clock)
        res = registry.execute("greeting", {})
        self.assertTrue(res.ok)
        self.assertEqual(res.action, "greeting")
        self.assertIn("good morning", res.message.lower())
        self.assertIsNone(res.error)

    def test_T1_F04_02_afternoon_greeting(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 15, 30, 0))
        registry = _build_registry(clock=clock)
        res = registry.execute("greeting", {})
        self.assertTrue(res.ok)
        self.assertIn("good afternoon", res.message.lower())

    def test_T1_F04_03_evening_greeting(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 19, 15, 0))
        registry = _build_registry(clock=clock)
        res = registry.execute("greeting", {})
        self.assertTrue(res.ok)
        self.assertIn("good evening", res.message.lower())

    def test_T1_F04_04_greeting_wording_and_configured_names(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 10, 0, 0))
        registry = _build_registry(
            env_values={"JARVIS_USER_NAME": "Avery", "JARVIS_BOT_NAME": "Athena"},
            clock=clock,
        )
        res = registry.execute("greeting", {})
        self.assertTrue(res.ok)
        lowered = res.message.lower()
        self.assertIn("may i assist you", lowered)
        self.assertIn("avery", lowered)
        self.assertIn("athena", lowered)

    def test_T1_F04_05_greeting_returns_structured_data_dict(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 9, 45, 0))
        registry = _build_registry(clock=clock)
        res = registry.execute("greeting", {})
        self.assertTrue(res.ok)
        self.assertIsInstance(res.data, dict)
        self.assertTrue(len(res.data) > 0)

    def test_T2_F04_01_midnight_hour_0_is_morning(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 0, 0, 0))
        registry = _build_registry(clock=clock)
        res = registry.execute("greeting", {})
        self.assertTrue(res.ok)
        self.assertIn("good morning", res.message.lower())

    def test_T2_F04_02_noon_hour_12_boundary_regression_is_afternoon(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 12, 0, 0))
        registry = _build_registry(clock=clock)
        res = registry.execute("greeting", {})
        self.assertTrue(res.ok)
        lowered = res.message.lower()
        self.assertIn("good afternoon", lowered)
        self.assertNotIn("good evening", lowered)
        self.assertNotIn("good morning", lowered)

    def test_T2_F04_03_hour_17_upper_afternoon_boundary(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 17, 59, 59))
        registry = _build_registry(clock=clock)
        res = registry.execute("greeting", {})
        self.assertTrue(res.ok)
        self.assertIn("good afternoon", res.message.lower())

    def test_T2_F04_04_hours_18_and_23_evening_boundaries(self) -> None:
        for hour in (18, 23):
            clock = FixedClock(datetime(2026, 11, 27, hour, 0, 0))
            registry = _build_registry(clock=clock)
            res = registry.execute("greeting", {})
            self.assertTrue(res.ok, f"Expected ok=True for hour={hour}")
            self.assertIn("good evening", res.message.lower(), f"Failed at hour={hour}")

    def test_T2_F04_05_clock_raising_runtime_error_handled_gracefully(self) -> None:
        ActionResult = require_attr("jarvis.models", "ActionResult")

        def broken_clock() -> datetime:
            raise RuntimeError("System clock unavailable")

        registry = _build_registry(clock=broken_clock)
        res = registry.execute("greeting", {})
        self.assertIsInstance(res, ActionResult)
        self.assertFalse(res.ok)
        self.assertTrue(bool((res.error or "").strip()))


class TestTimeActionE2E(unittest.TestCase):
    """F5: Time Reporting (`time`) — Tiers 1 & 2."""

    def test_T1_F05_01_standard_time_formatting(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 14, 35, 9))
        registry = _build_registry(clock=clock)
        res = registry.execute("time", {})
        self.assertTrue(res.ok)
        self.assertIn("14:35:09", res.message)
        self.assertIsNone(res.error)

    def test_T1_F05_02_structured_data_contains_formatted_time(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 14, 35, 9))
        registry = _build_registry(clock=clock)
        res = registry.execute("time", {})
        self.assertTrue(res.ok)
        self.assertIsInstance(res.data, dict)
        serialized = json.dumps(res.data)
        self.assertIn("14:35:09", serialized)

    def test_T1_F05_03_action_name_is_time(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 8, 15, 0))
        registry = _build_registry(clock=clock)
        res = registry.execute("time", {})
        self.assertTrue(res.ok)
        self.assertEqual(res.action, "time")

    def test_T1_F05_04_advancing_clock_updates_reported_time(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 10, 0, 0))
        registry = _build_registry(clock=clock)
        first = registry.execute("time", {})
        clock.advance(hours=1, minutes=2, seconds=3)
        second = registry.execute("time", {})
        self.assertIn("10:00:00", first.message)
        self.assertIn("11:02:03", second.message)

    def test_T1_F05_05_default_clock_none_returns_hh_mm_ss(self) -> None:
        ActionRegistry = require_attr("jarvis.actions", "ActionRegistry")
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(tmp_dir=Path(tmp))
        registry = ActionRegistry(config=cfg, clock=None)
        res = registry.execute("time", {})
        self.assertTrue(res.ok)
        self.assertRegex(res.message, r"\b\d{2}:\d{2}:\d{2}\b")

    def test_T2_F05_01_midnight_00_00_00(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 0, 0, 0))
        registry = _build_registry(clock=clock)
        res = registry.execute("time", {})
        self.assertTrue(res.ok)
        self.assertIn("00:00:00", res.message)

    def test_T2_F05_02_noon_12_00_00(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 12, 0, 0))
        registry = _build_registry(clock=clock)
        res = registry.execute("time", {})
        self.assertTrue(res.ok)
        self.assertIn("12:00:00", res.message)

    def test_T2_F05_03_end_of_day_23_59_59(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 23, 59, 59))
        registry = _build_registry(clock=clock)
        res = registry.execute("time", {})
        self.assertTrue(res.ok)
        self.assertIn("23:59:59", res.message)

    def test_T2_F05_04_zero_padded_single_digits_01_02_03(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 1, 2, 3))
        registry = _build_registry(clock=clock)
        res = registry.execute("time", {})
        self.assertTrue(res.ok)
        self.assertIn("01:02:03", res.message)

    def test_T2_F05_05_clock_raising_oserror_handled_gracefully(self) -> None:
        ActionResult = require_attr("jarvis.models", "ActionResult")

        def failing_clock() -> datetime:
            raise OSError("Clock device read failure")

        registry = _build_registry(clock=failing_clock)
        res = registry.execute("time", {})
        self.assertIsInstance(res, ActionResult)
        self.assertFalse(res.ok)
        self.assertTrue(bool((res.error or "").strip()))


class TestWikipediaActionE2E(unittest.TestCase):
    """F6: Wikipedia Lookup (`wikipedia`) — Tiers 1 & 2."""

    def test_T1_F06_01_standard_wikipedia_lookup(self) -> None:
        wiki = FakeWikipedia(
            responses={"Ada Lovelace": "Ada Lovelace wrote the first algorithm."}
        )
        registry = _build_registry(wikipedia_mod=wiki)
        res = registry.execute("wikipedia", {"query": "Ada Lovelace"})
        self.assertTrue(res.ok)
        self.assertEqual(len(wiki.calls), 1)
        self.assertEqual(wiki.calls[0][0], "Ada Lovelace")
        self.assertIn("first algorithm", res.message)
        self.assertIsNone(res.error)

    def test_T1_F06_02_strips_lowercase_wikipedia_keyword(self) -> None:
        wiki = FakeWikipedia(responses={"alan turing": "Alan Turing was a pioneer."})
        registry = _build_registry(wikipedia_mod=wiki)
        res = registry.execute("wikipedia", {"query": "wikipedia alan turing"})
        self.assertTrue(res.ok)
        self.assertEqual(len(wiki.calls), 1)
        called_query = wiki.calls[0][0]
        self.assertNotIn("wikipedia", called_query.lower())
        self.assertIn("alan turing", called_query.lower())

    def test_T1_F06_03_strips_case_insensitive_WIKIPEDIA_keyword(self) -> None:
        wiki = FakeWikipedia(responses={"grace hopper": "Grace Hopper pioneered compilers."})
        registry = _build_registry(wikipedia_mod=wiki)
        res = registry.execute("wikipedia", {"query": "Search WIKIPEDIA grace hopper"})
        self.assertTrue(res.ok)
        self.assertEqual(len(wiki.calls), 1)
        called_query = wiki.calls[0][0]
        self.assertNotIn("wikipedia", called_query.lower())
        self.assertIn("grace hopper", called_query.lower())

    def test_T1_F06_04_structured_data_populated(self) -> None:
        wiki = FakeWikipedia(responses={"Python": "Python is a programming language."})
        registry = _build_registry(wikipedia_mod=wiki)
        res = registry.execute("wikipedia", {"query": "Python"})
        self.assertTrue(res.ok)
        self.assertIsInstance(res.data, dict)
        serialized = json.dumps(res.data)
        self.assertIn("Python", serialized)

    def test_T1_F06_05_action_field_is_wikipedia(self) -> None:
        wiki = FakeWikipedia()
        registry = _build_registry(wikipedia_mod=wiki)
        res = registry.execute("wikipedia", {"query": "Ada Lovelace"})
        self.assertTrue(res.ok)
        self.assertEqual(res.action, "wikipedia")

    def test_T2_F06_01_empty_and_whitespace_query_skips_api(self) -> None:
        for bad_query in ("", "   \t\n  "):
            wiki = FakeWikipedia()
            registry = _build_registry(wikipedia_mod=wiki)
            res = registry.execute("wikipedia", {"query": bad_query})
            self.assertFalse(res.ok)
            self.assertEqual(wiki.calls, [])
            self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F06_02_wikipedia_only_query_empty_after_strip(self) -> None:
        wiki = FakeWikipedia()
        registry = _build_registry(wikipedia_mod=wiki)
        res = registry.execute("wikipedia", {"query": "Wikipedia"})
        self.assertFalse(res.ok)
        self.assertEqual(wiki.calls, [])
        self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F06_03_none_sentinel_rejected_without_api_call(self) -> None:
        for sentinel in ("None", "none"):
            wiki = FakeWikipedia()
            registry = _build_registry(wikipedia_mod=wiki)
            res = registry.execute("wikipedia", {"query": sentinel})
            self.assertFalse(res.ok)
            self.assertEqual(wiki.calls, [])

    def test_T2_F06_04_disambiguation_error_handled_gracefully(self) -> None:
        wiki = FakeWikipedia(
            raise_exc=FakeWikipedia.exceptions.DisambiguationError(
                "Mercury", ["Mercury (planet)", "Mercury (element)"]
            )
        )
        registry = _build_registry(wikipedia_mod=wiki)
        res = registry.execute("wikipedia", {"query": "Mercury"})
        self.assertFalse(res.ok)
        self.assertTrue(bool((res.error or "").strip()))
        self.assertTrue(bool((res.message or "").strip()))

    def test_T2_F06_05_page_error_and_connection_error_handled_gracefully(self) -> None:
        for exc in (
            FakeWikipedia.exceptions.PageError("NonExistentTopicXYZ"),
            requests.ConnectionError("DNS resolution failed"),
        ):
            wiki = FakeWikipedia(raise_exc=exc)
            registry = _build_registry(wikipedia_mod=wiki)
            res = registry.execute("wikipedia", {"query": "NonExistentTopicXYZ"})
            self.assertFalse(res.ok)
            self.assertTrue(bool((res.error or "").strip()))


class TestGoogleSearchActionE2E(unittest.TestCase):
    """F7: Google Search (`google_search`) — Tiers 1 & 2."""

    def test_T1_F07_01_uses_pywhatkit_loader_search(self) -> None:
        pwk = FakePyWhatKit()
        loader = FakePyWhatKitLoader(module=pwk)
        browser = FakeWebBrowser()
        registry = _build_registry(pywhatkit_loader=loader, webbrowser_open=browser)
        res = registry.execute("google_search", {"query": "Python 3.9 docs"})
        self.assertTrue(res.ok)
        self.assertEqual(res.action, "google_search")
        self.assertEqual(loader.calls, 1)
        self.assertEqual(pwk.search_calls, ["Python 3.9 docs"])

    def test_T1_F07_02_falls_back_to_webbrowser_when_pywhatkit_fails(self) -> None:
        loader = FakePyWhatKitLoader(raise_exc=RuntimeError("Offline InternetException"))
        browser = FakeWebBrowser()
        registry = _build_registry(pywhatkit_loader=loader, webbrowser_open=browser)
        res = registry.execute("google_search", {"query": "Tkinter ttk theme"})
        self.assertTrue(res.ok)
        self.assertEqual(len(browser.opened_urls), 1)
        self.assertTrue(browser.opened_urls[0].startswith("https://"))
        self.assertIn("google.com", browser.opened_urls[0])

    def test_T1_F07_03_fresh_subprocess_import_jarvis_actions_no_offline_crash(self) -> None:
        require_module("jarvis.actions")
        with clean_env_vars() as env_dict:
            env_copy = dict(env_dict)
        proc = subprocess.run(
            [str(PYTHON_EXE), "-c", "import jarvis.actions; print('OK')"],
            capture_output=True,
            text=True,
            env=env_copy,
            cwd=str(PROJECT_ROOT),
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, f"Import failed: {proc.stderr}")
        self.assertIn("OK", proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)

    def test_T1_F07_04_query_preserved_in_result_data(self) -> None:
        loader = FakePyWhatKitLoader()
        registry = _build_registry(pywhatkit_loader=loader)
        res = registry.execute("google_search", {"query": "PEP 8 style guide"})
        self.assertTrue(res.ok)
        self.assertIsInstance(res.data, dict)
        self.assertIn("PEP 8 style guide", json.dumps(res.data))

    def test_T1_F07_05_url_encoding_on_browser_fallback(self) -> None:
        pwk = FakePyWhatKit(raise_exc=RuntimeError("pywhatkit offline"))
        loader = FakePyWhatKitLoader(module=pwk)
        browser = FakeWebBrowser()
        registry = _build_registry(pywhatkit_loader=loader, webbrowser_open=browser)
        res = registry.execute("google_search", {"query": "python 3.9 & tkinter"})
        self.assertTrue(res.ok)
        self.assertEqual(len(browser.opened_urls), 1)
        url = browser.opened_urls[0]
        self.assertNotIn(" ", url)
        self.assertIn("%26", url)

    def test_T2_F07_01_empty_and_whitespace_query_rejected(self) -> None:
        for bad_query in ("", "  \t  "):
            loader = FakePyWhatKitLoader()
            browser = FakeWebBrowser()
            registry = _build_registry(pywhatkit_loader=loader, webbrowser_open=browser)
            res = registry.execute("google_search", {"query": bad_query})
            self.assertFalse(res.ok)
            self.assertEqual(loader.calls, 0)
            self.assertEqual(browser.opened_urls, [])

    def test_T2_F07_02_none_sentinel_rejected(self) -> None:
        loader = FakePyWhatKitLoader()
        browser = FakeWebBrowser()
        registry = _build_registry(pywhatkit_loader=loader, webbrowser_open=browser)
        res = registry.execute("google_search", {"query": "None"})
        self.assertFalse(res.ok)
        self.assertEqual(loader.calls, 0)
        self.assertEqual(browser.opened_urls, [])

    def test_T2_F07_03_missing_query_key_rejected(self) -> None:
        loader = FakePyWhatKitLoader()
        browser = FakeWebBrowser()
        registry = _build_registry(pywhatkit_loader=loader, webbrowser_open=browser)
        res = registry.execute("google_search", {})
        self.assertFalse(res.ok)
        self.assertEqual(loader.calls, 0)
        self.assertEqual(browser.opened_urls, [])

    def test_T2_F07_04_both_pywhatkit_and_browser_failing_returns_error(self) -> None:
        loader = FakePyWhatKitLoader(raise_exc=RuntimeError("pywhatkit down"))
        browser = FakeWebBrowser(raise_exc=OSError("no browser registered"))
        registry = _build_registry(pywhatkit_loader=loader, webbrowser_open=browser)
        res = registry.execute("google_search", {"query": "valid search"})
        self.assertFalse(res.ok)
        self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F07_05_long_600_char_query_handled_cleanly(self) -> None:
        long_query = "python " * 85 + "end"
        self.assertGreaterEqual(len(long_query), 598)
        pwk = FakePyWhatKit()
        loader = FakePyWhatKitLoader(module=pwk)
        registry = _build_registry(pywhatkit_loader=loader)
        res = registry.execute("google_search", {"query": long_query})
        self.assertTrue(res.ok)
        self.assertEqual(pwk.search_calls, [long_query])


class TestWebLinksAndYouTubeActionsE2E(unittest.TestCase):
    """F8: Web Links & YouTube (`youtube`, `play_youtube`, `spotify`, `instagram`) — Tiers 1 & 2."""

    def test_T1_F08_01_youtube_opens_https_url(self) -> None:
        browser = FakeWebBrowser()
        registry = _build_registry(webbrowser_open=browser)
        res = registry.execute("youtube", {})
        self.assertTrue(res.ok)
        self.assertEqual(res.action, "youtube")
        self.assertEqual(len(browser.opened_urls), 1)
        self.assertTrue(browser.opened_urls[0].startswith("https://"))
        self.assertIn("youtube.com", browser.opened_urls[0])

    def test_T1_F08_02_spotify_opens_open_spotify_https_url(self) -> None:
        browser = FakeWebBrowser()
        registry = _build_registry(webbrowser_open=browser)
        res = registry.execute("spotify", {})
        self.assertTrue(res.ok)
        self.assertEqual(res.action, "spotify")
        self.assertEqual(len(browser.opened_urls), 1)
        self.assertTrue(browser.opened_urls[0].startswith("https://open.spotify.com"))

    def test_T1_F08_03_instagram_opens_https_url(self) -> None:
        browser = FakeWebBrowser()
        registry = _build_registry(webbrowser_open=browser)
        res = registry.execute("instagram", {})
        self.assertTrue(res.ok)
        self.assertEqual(res.action, "instagram")
        self.assertEqual(len(browser.opened_urls), 1)
        self.assertTrue(browser.opened_urls[0].startswith("https://"))
        self.assertIn("instagram.com", browser.opened_urls[0])

    def test_T1_F08_04_play_youtube_via_pywhatkit_loader(self) -> None:
        pwk = FakePyWhatKit()
        loader = FakePyWhatKitLoader(module=pwk)
        browser = FakeWebBrowser()
        registry = _build_registry(pywhatkit_loader=loader, webbrowser_open=browser)
        res = registry.execute("play_youtube", {"topic": "Classical piano focus"})
        self.assertTrue(res.ok)
        self.assertEqual(res.action, "play_youtube")
        self.assertEqual(loader.calls, 1)
        self.assertEqual(pwk.playonyt_calls, ["Classical piano focus"])

    def test_T1_F08_05_play_youtube_browser_fallback(self) -> None:
        loader = FakePyWhatKitLoader(raise_exc=RuntimeError("Offline pywhatkit"))
        browser = FakeWebBrowser()
        registry = _build_registry(pywhatkit_loader=loader, webbrowser_open=browser)
        res = registry.execute("play_youtube", {"topic": "Classical piano"})
        self.assertTrue(res.ok)
        self.assertEqual(len(browser.opened_urls), 1)
        self.assertTrue(browser.opened_urls[0].startswith("https://"))
        self.assertIn("youtube.com", browser.opened_urls[0])

    def test_T2_F08_01_play_youtube_empty_and_whitespace_topic_rejected(self) -> None:
        for bad_topic in ("", "   "):
            loader = FakePyWhatKitLoader()
            browser = FakeWebBrowser()
            registry = _build_registry(pywhatkit_loader=loader, webbrowser_open=browser)
            res = registry.execute("play_youtube", {"topic": bad_topic})
            self.assertFalse(res.ok)
            self.assertEqual(loader.calls, 0)
            self.assertEqual(browser.opened_urls, [])

    def test_T2_F08_02_play_youtube_none_sentinel_rejected(self) -> None:
        loader = FakePyWhatKitLoader()
        browser = FakeWebBrowser()
        registry = _build_registry(pywhatkit_loader=loader, webbrowser_open=browser)
        res = registry.execute("play_youtube", {"topic": "None"})
        self.assertFalse(res.ok)
        self.assertEqual(loader.calls, 0)
        self.assertEqual(browser.opened_urls, [])

    def test_T2_F08_03_webbrowser_returning_false_or_raising_returns_error(self) -> None:
        for browser in (
            FakeWebBrowser(return_value=False),
            FakeWebBrowser(raise_exc=RuntimeError("Browser failed")),
        ):
            registry = _build_registry(webbrowser_open=browser)
            res = registry.execute("youtube", {})
            self.assertFalse(res.ok)
            self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F08_04_unsupported_action_name_returns_error(self) -> None:
        registry = _build_registry()
        res = registry.execute("launch_missiles", {})
        self.assertFalse(res.ok)
        self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F08_05_zero_insecure_http_urls_across_web_actions(self) -> None:
        browser = FakeWebBrowser()
        loader = FakePyWhatKitLoader(raise_exc=RuntimeError("Force browser fallback"))
        registry = _build_registry(webbrowser_open=browser, pywhatkit_loader=loader)

        registry.execute("youtube", {})
        registry.execute("spotify", {})
        registry.execute("instagram", {})
        registry.execute("play_youtube", {"topic": "ambient music"})

        self.assertEqual(len(browser.opened_urls), 4)
        for url in browser.opened_urls:
            self.assertTrue(url.startswith("https://"), f"Insecure URL found: {url}")
            self.assertFalse(url.startswith("http://"), f"Insecure http:// URL: {url}")


class TestWhatsAppActionE2E(unittest.TestCase):
    """F9: WhatsApp Messaging (`whatsapp`) — Tiers 1 & 2."""

    def test_T1_F09_01_e164_phone_dispatches_via_pywhatkit(self) -> None:
        pwk = FakePyWhatKit()
        loader = FakePyWhatKitLoader(module=pwk)
        registry = _build_registry(pywhatkit_loader=loader)
        res = registry.execute(
            "whatsapp",
            {"phone": "+15550101234", "message": "Running 5 minutes late"},
        )
        self.assertTrue(res.ok)
        self.assertEqual(res.action, "whatsapp")
        self.assertEqual(len(pwk.whatsapp_calls), 1)
        self.assertEqual(pwk.whatsapp_calls[0]["phone_no"], "+15550101234")
        self.assertEqual(pwk.whatsapp_calls[0]["message"], "Running 5 minutes late")

    def test_T1_F09_02_10_digit_local_phone_normalized_with_country_code(self) -> None:
        pwk = FakePyWhatKit()
        loader = FakePyWhatKitLoader(module=pwk)
        registry = _build_registry(
            env_values={"JARVIS_DEFAULT_COUNTRY_CODE": "+91"},
            pywhatkit_loader=loader,
        )
        res = registry.execute(
            "whatsapp",
            {"phone": "9876543210", "message": "Hello from Jarvis"},
        )
        self.assertTrue(res.ok)
        self.assertEqual(len(pwk.whatsapp_calls), 1)
        self.assertEqual(pwk.whatsapp_calls[0]["phone_no"], "+919876543210")

    def test_T1_F09_03_spaces_dashes_parens_stripped_from_phone(self) -> None:
        pwk = FakePyWhatKit()
        loader = FakePyWhatKitLoader(module=pwk)
        registry = _build_registry(pywhatkit_loader=loader)
        res = registry.execute(
            "whatsapp",
            {"phone": "+1 (555) 010-9876", "message": "Formatted phone test"},
        )
        self.assertTrue(res.ok)
        self.assertEqual(len(pwk.whatsapp_calls), 1)
        self.assertEqual(pwk.whatsapp_calls[0]["phone_no"], "+15550109876")

    def test_T1_F09_04_contact_alias_resolved_from_config_contacts(self) -> None:
        pwk = FakePyWhatKit()
        loader = FakePyWhatKitLoader(module=pwk)
        registry = _build_registry(
            env_values={
                "JARVIS_CONTACTS_JSON": json.dumps({"alice": "+15550102222"}),
            },
            pywhatkit_loader=loader,
        )
        res = registry.execute(
            "whatsapp",
            {"phone": "alice", "message": "See you at 3 PM"},
        )
        self.assertTrue(res.ok)
        self.assertEqual(len(pwk.whatsapp_calls), 1)
        self.assertEqual(pwk.whatsapp_calls[0]["phone_no"], "+15550102222")

    def test_T1_F09_05_non_blocking_never_calls_builtins_input(self) -> None:
        pwk = FakePyWhatKit()
        loader = FakePyWhatKitLoader(module=pwk)
        registry = _build_registry(pywhatkit_loader=loader)
        with patch("builtins.input", side_effect=AssertionError("input() must not be called")):
            res = registry.execute(
                "whatsapp",
                {"phone": DUMMY_PHONE, "message": "Non-blocking check"},
            )
        self.assertTrue(res.ok)
        self.assertEqual(len(pwk.whatsapp_calls), 1)

    def test_T2_F09_01_invalid_phone_rejected_without_sending(self) -> None:
        for bad_phone in ("", "abc", "123"):
            loader = FakePyWhatKitLoader()
            registry = _build_registry(pywhatkit_loader=loader)
            res = registry.execute(
                "whatsapp",
                {"phone": bad_phone, "message": "Hello"},
            )
            self.assertFalse(res.ok, f"Expected failure for phone={bad_phone!r}")
            self.assertEqual(loader.calls, 0)
            self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F09_02_empty_and_whitespace_message_rejected(self) -> None:
        for bad_msg in ("", "   \t  "):
            loader = FakePyWhatKitLoader()
            registry = _build_registry(pywhatkit_loader=loader)
            res = registry.execute(
                "whatsapp",
                {"phone": DUMMY_PHONE, "message": bad_msg},
            )
            self.assertFalse(res.ok)
            self.assertEqual(loader.calls, 0)
            self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F09_03_none_sentinel_in_phone_or_message_rejected(self) -> None:
        for params in (
            {"phone": "None", "message": "Hello"},
            {"phone": DUMMY_PHONE, "message": "None"},
        ):
            loader = FakePyWhatKitLoader()
            registry = _build_registry(pywhatkit_loader=loader)
            res = registry.execute("whatsapp", params)
            self.assertFalse(res.ok)
            self.assertEqual(loader.calls, 0)

    def test_T2_F09_04_sender_raising_runtime_error_returns_ok_false_honestly(self) -> None:
        pwk = FakePyWhatKit(raise_exc=RuntimeError("WhatsApp Web session disconnected"))
        loader = FakePyWhatKitLoader(module=pwk)
        registry = _build_registry(pywhatkit_loader=loader)
        res = registry.execute(
            "whatsapp",
            {"phone": DUMMY_PHONE, "message": "Important update"},
        )
        self.assertFalse(res.ok)
        self.assertTrue(bool((res.error or "").strip()))
        self.assertNotIn("successfully sent", res.message.lower())

    def test_T2_F09_05_unknown_contact_alias_rejected(self) -> None:
        loader = FakePyWhatKitLoader()
        registry = _build_registry(
            env_values={"JARVIS_CONTACTS_JSON": json.dumps({"alice": DUMMY_PHONE})},
            pywhatkit_loader=loader,
        )
        res = registry.execute(
            "whatsapp",
            {"phone": "nonexistent_contact", "message": "Hello"},
        )
        self.assertFalse(res.ok)
        self.assertEqual(loader.calls, 0)
        self.assertTrue(bool((res.error or "").strip()))


class TestEmailActionE2E(unittest.TestCase):
    """F10: Email Sending (`email`) — Tiers 1 & 2."""

    def _smtp_env(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        base = {
            "JARVIS_SMTP_HOST": "smtp.example.com",
            "JARVIS_SMTP_PORT": "587",
            "JARVIS_SMTP_USER": DUMMY_EMAIL,
            "JARVIS_SMTP_PASSWORD": DUMMY_SMTP_PASSWORD,
        }
        if extra:
            base.update(extra)
        return base

    def test_T1_F10_01_valid_smtp_sends_email_message_with_headers_over_tls(self) -> None:
        conn = FakeSMTPConnection()
        factory = FakeSMTPFactory(connection=conn)
        registry = _build_registry(env_values=self._smtp_env(), smtp_factory=factory)
        res = registry.execute(
            "email",
            {
                "to": DUMMY_RECIPIENT_EMAIL,
                "subject": "Weekly Sync",
                "body": "Agenda attached.",
            },
        )
        self.assertTrue(res.ok)
        self.assertEqual(res.action, "email")
        self.assertEqual(factory.calls, [("smtp.example.com", 587)])
        self.assertGreaterEqual(conn.starttls_calls, 1)
        self.assertEqual(conn.login_calls, [(DUMMY_EMAIL, DUMMY_SMTP_PASSWORD)])
        self.assertEqual(len(conn.sent_messages), 1)
        msg = conn.sent_messages[0]
        self.assertIsInstance(msg, EmailMessage)
        self.assertEqual(msg["Subject"], "Weekly Sync")
        self.assertEqual(msg["From"], DUMMY_EMAIL)
        self.assertEqual(msg["To"], DUMMY_RECIPIENT_EMAIL)

    def test_T1_F10_02_default_email_to_fallback_used_when_to_omitted(self) -> None:
        conn = FakeSMTPConnection()
        factory = FakeSMTPFactory(connection=conn)
        registry = _build_registry(
            env_values=self._smtp_env({"JARVIS_DEFAULT_EMAIL_TO": DUMMY_RECIPIENT_EMAIL}),
            smtp_factory=factory,
        )
        res = registry.execute(
            "email",
            {"subject": "Status", "body": "All systems nominal."},
        )
        self.assertTrue(res.ok)
        self.assertEqual(len(conn.sent_messages), 1)
        self.assertEqual(conn.sent_messages[0]["To"], DUMMY_RECIPIENT_EMAIL)

    def test_T1_F10_03_contact_alias_resolved_for_recipient(self) -> None:
        conn = FakeSMTPConnection()
        factory = FakeSMTPFactory(connection=conn)
        registry = _build_registry(
            env_values=self._smtp_env(
                {"JARVIS_CONTACTS_JSON": json.dumps({"bob": "bob-test@example.com"})}
            ),
            smtp_factory=factory,
        )
        res = registry.execute(
            "email",
            {"to": "bob", "subject": "Hi Bob", "body": "Lunch at noon?"},
        )
        self.assertTrue(res.ok)
        self.assertEqual(len(conn.sent_messages), 1)
        self.assertEqual(conn.sent_messages[0]["To"], "bob-test@example.com")

    def test_T1_F10_04_smtp_context_manager_entered_and_exited(self) -> None:
        conn = FakeSMTPConnection()
        factory = FakeSMTPFactory(connection=conn)
        registry = _build_registry(env_values=self._smtp_env(), smtp_factory=factory)
        res = registry.execute(
            "email",
            {"to": DUMMY_RECIPIENT_EMAIL, "subject": "Test", "body": "Body"},
        )
        self.assertTrue(res.ok)
        self.assertTrue(conn.entered)
        self.assertTrue(conn.exited)

    def test_T1_F10_05_email_returns_structured_data(self) -> None:
        factory = FakeSMTPFactory()
        registry = _build_registry(env_values=self._smtp_env(), smtp_factory=factory)
        res = registry.execute(
            "email",
            {"to": DUMMY_RECIPIENT_EMAIL, "subject": "Report", "body": "Done."},
        )
        self.assertTrue(res.ok)
        self.assertIsInstance(res.data, dict)
        serialized = json.dumps(res.data)
        self.assertIn(DUMMY_RECIPIENT_EMAIL, serialized)

    def test_T2_F10_01_missing_smtp_credentials_fails_before_connecting(self) -> None:
        factory = FakeSMTPFactory()
        registry = _build_registry(
            env_values={"JARVIS_SMTP_HOST": "smtp.example.com"},
            smtp_factory=factory,
        )
        res = registry.execute(
            "email",
            {"to": DUMMY_RECIPIENT_EMAIL, "subject": "Hi", "body": "Body"},
        )
        self.assertFalse(res.ok)
        self.assertEqual(factory.calls, [])
        self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F10_02_missing_recipient_and_no_default_rejected(self) -> None:
        factory = FakeSMTPFactory()
        registry = _build_registry(env_values=self._smtp_env(), smtp_factory=factory)
        res = registry.execute("email", {"subject": "Hi", "body": "Body"})
        self.assertFalse(res.ok)
        self.assertEqual(factory.calls, [])
        self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F10_03_invalid_recipient_format_rejected(self) -> None:
        factory = FakeSMTPFactory()
        registry = _build_registry(env_values=self._smtp_env(), smtp_factory=factory)
        res = registry.execute(
            "email",
            {"to": "not-an-email-address", "subject": "Hi", "body": "Body"},
        )
        self.assertFalse(res.ok)
        self.assertEqual(factory.calls, [])
        self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F10_04_empty_and_none_sentinel_body_rejected(self) -> None:
        for bad_body in ("", "   ", "None"):
            factory = FakeSMTPFactory()
            registry = _build_registry(env_values=self._smtp_env(), smtp_factory=factory)
            res = registry.execute(
                "email",
                {"to": DUMMY_RECIPIENT_EMAIL, "subject": "Hi", "body": bad_body},
            )
            self.assertFalse(res.ok)
            self.assertEqual(factory.calls, [])

    def test_T2_F10_05_smtp_auth_and_timeout_errors_do_not_leak_password(self) -> None:
        for exc in (
            smtplib.SMTPAuthenticationError(
                535, f"Authentication failed for {DUMMY_SMTP_PASSWORD}".encode("utf-8")
            ),
            TimeoutError(f"SMTP timed out with {DUMMY_SMTP_PASSWORD}"),
        ):
            conn = FakeSMTPConnection(raise_on_login=exc)
            factory = FakeSMTPFactory(connection=conn)
            registry = _build_registry(env_values=self._smtp_env(), smtp_factory=factory)
            res = registry.execute(
                "email",
                {"to": DUMMY_RECIPIENT_EMAIL, "subject": "Test", "body": "Hello"},
            )
            self.assertFalse(res.ok)
            self.assertTrue(bool((res.error or "").strip()))
            self.assertNotIn(DUMMY_SMTP_PASSWORD, res.message or "")
            self.assertNotIn(DUMMY_SMTP_PASSWORD, res.error or "")


class TestVoiceServiceE2E(unittest.TestCase):
    """F11: Voice I/O Adapters (`VoiceService`) — Tiers 1 & 2."""

    def test_T1_F11_01_speak_calls_tts_factory_and_speaks_text(self) -> None:
        engine = FakeTTSEngine()
        tts = FakeTTSFactory(engine=engine)
        voice = _build_voice_service(
            env_values={"JARVIS_VOICE_ENABLED": "true"},
            tts_factory=tts,
        )
        res = voice.speak("Good morning, Alex.")
        self.assertTrue(res.ok)
        self.assertGreaterEqual(len(tts.calls), 1)
        self.assertEqual(engine.spoken_texts, ["Good morning, Alex."])
        self.assertGreaterEqual(engine.run_and_wait_calls, 1)

    def test_T1_F11_02_speak_respects_voice_enabled_false(self) -> None:
        VoiceResult = require_attr("jarvis.models", "VoiceResult")
        engine = FakeTTSEngine()
        tts = FakeTTSFactory(engine=engine)
        voice = _build_voice_service(
            env_values={"JARVIS_VOICE_ENABLED": "false"},
            tts_factory=tts,
        )
        res = voice.speak("Should remain silent")
        self.assertIsInstance(res, VoiceResult)
        self.assertEqual(tts.calls, [])
        self.assertEqual(engine.spoken_texts, [])

    def test_T1_F11_03_listen_transcribes_via_stt_factory(self) -> None:
        stt = FakeSTTFactory(text="open youtube")
        voice = _build_voice_service(stt_factory=stt)
        res = voice.listen()
        self.assertTrue(res.ok)
        self.assertEqual(res.text, "open youtube")
        self.assertIsNone(res.error)
        self.assertGreaterEqual(stt.calls, 1)

    def test_T1_F11_04_listen_uses_config_stt_timeout_and_phrase_limit(self) -> None:
        adapter = FakeSTTAdapter(text="what time is it")
        stt = FakeSTTFactory(adapter=adapter)
        VoiceService = require_attr("jarvis.voice", "VoiceService")
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(tmp_dir=Path(tmp))
        cfg.stt_timeout = 7.5
        cfg.stt_phrase_limit = 12.0
        voice = VoiceService(config=cfg, tts_factory=FakeTTSFactory(), stt_factory=stt)

        res = voice.listen()
        self.assertTrue(res.ok)
        self.assertEqual(len(adapter.listen_calls), 1)
        self.assertEqual(adapter.listen_calls[0]["timeout"], 7.5)
        self.assertEqual(adapter.listen_calls[0]["phrase_time_limit"], 12.0)

    def test_T1_F11_05_fresh_subprocess_import_jarvis_voice_has_zero_side_effects(self) -> None:
        require_module("jarvis.voice")
        with clean_env_vars() as env_dict:
            env_copy = dict(env_dict)
        proc = subprocess.run(
            [str(PYTHON_EXE), "-c", "import jarvis.voice; print('VOICE_OK')"],
            capture_output=True,
            text=True,
            env=env_copy,
            cwd=str(PROJECT_ROOT),
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, f"Import failed: {proc.stderr}")
        self.assertIn("VOICE_OK", proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)

    def test_T2_F11_01_speak_empty_or_whitespace_skips_tts(self) -> None:
        for empty_text in ("", "   \n  "):
            engine = FakeTTSEngine()
            tts = FakeTTSFactory(engine=engine)
            voice = _build_voice_service(
                env_values={"JARVIS_VOICE_ENABLED": "true"},
                tts_factory=tts,
            )
            res = voice.speak(empty_text)
            self.assertFalse(res.ok)
            self.assertEqual(engine.spoken_texts, [])

    def test_T2_F11_02_tts_factory_raising_com_or_runtime_error_handled_gracefully(self) -> None:
        tts = FakeTTSFactory(raise_exc=RuntimeError("SAPI5 COMError -2147221164"))
        voice = _build_voice_service(
            env_values={"JARVIS_VOICE_ENABLED": "true"},
            tts_factory=tts,
        )
        res = voice.speak("Testing COM fallback")
        self.assertFalse(res.ok)
        self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F11_03_empty_voices_list_bounds_check_no_index_error(self) -> None:
        engine = FakeTTSEngine(voices=[])
        tts = FakeTTSFactory(engine=engine)
        voice = _build_voice_service(
            env_values={"JARVIS_VOICE_ENABLED": "true"},
            tts_factory=tts,
        )
        res = voice.speak("No voices installed check")
        self.assertTrue(res.ok)
        self.assertEqual(engine.spoken_texts, ["No voices installed check"])

    def test_T2_F11_04_stt_factory_missing_or_mic_oserror_returns_empty_text(self) -> None:
        for stt in (
            FakeSTTFactory(raise_exc=OSError("No default input device")),
            FakeSTTFactory(raise_on_mic=OSError("Microphone hardware error")),
        ):
            voice = _build_voice_service(stt_factory=stt)
            res = voice.listen()
            self.assertFalse(res.ok)
            self.assertEqual(res.text, "")
            self.assertNotEqual(res.text, "None")
            self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F11_05_stt_timeout_and_unknown_value_return_ok_false_and_empty_text(self) -> None:
        for stt in (
            FakeSTTFactory(raise_on_listen=FakeSTTAdapter.WaitTimeoutError("timed out")),
            FakeSTTFactory(raise_on_recognize=FakeSTTAdapter.UnknownValueError("unintelligible")),
        ):
            voice = _build_voice_service(stt_factory=stt)
            res = voice.listen()
            self.assertFalse(res.ok)
            self.assertEqual(res.text, "")
            self.assertNotEqual(res.text, "None")
            self.assertTrue(bool((res.error or "").strip()))
