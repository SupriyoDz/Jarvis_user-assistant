"""Opaque-box E2E Tier 3 tests: Pairwise Cross-Feature Combinations (T3-01..T3-20).

Verifies pairwise contracts across Config, Actions, Voice, LLM, AssistantService,
CLI, and Desktop UI with zero SUT mocking and external boundary fakes only.
"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import tempfile
import tkinter as tk
from typing import Any, Dict, List, Optional, Sequence, Tuple
import unittest

import requests

from tests_e2e.helpers import (
    DUMMY_API_KEY,
    DUMMY_EMAIL,
    DUMMY_PHONE,
    DUMMY_RECIPIENT_EMAIL,
    DUMMY_SMTP_PASSWORD,
    FakeLLMTransport,
    FakePyWhatKitLoader,
    FakeSMTPConnection,
    FakeSMTPFactory,
    FakeSTTFactory,
    FakeTTSFactory,
    FakeWebBrowser,
    FakeWikipedia,
    FixedClock,
    build_test_config,
    clean_env_vars,
    pump_tk_events,
    require_attr,
    require_module,
    run_cli,
)


def _make_stack(
    *,
    env_values: Optional[Dict[str, str]] = None,
    tmp_dir: Optional[Path] = None,
    clock: Optional[FixedClock] = None,
    webbrowser_open: Optional[FakeWebBrowser] = None,
    wikipedia_mod: Optional[FakeWikipedia] = None,
    pywhatkit_loader: Optional[FakePyWhatKitLoader] = None,
    smtp_factory: Optional[FakeSMTPFactory] = None,
    transport: Optional[FakeLLMTransport] = None,
    tts_factory: Optional[FakeTTSFactory] = None,
    stt_factory: Optional[FakeSTTFactory] = None,
) -> Dict[str, Any]:
    ActionRegistry = require_attr("jarvis.actions", "ActionRegistry")
    LLMClient = require_attr("jarvis.llm", "LLMClient")
    VoiceService = require_attr("jarvis.voice", "VoiceService")
    AssistantService = require_attr("jarvis.assistant", "AssistantService")

    if tmp_dir is not None:
        cfg = build_test_config(tmp_dir=tmp_dir, env_values=env_values or {})
    else:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(tmp_dir=Path(tmp), env_values=env_values or {})

    wb = webbrowser_open or FakeWebBrowser()
    wiki = wikipedia_mod or FakeWikipedia()
    pwk = pywhatkit_loader or FakePyWhatKitLoader()
    smtp = smtp_factory or FakeSMTPFactory()
    clk = clock or FixedClock()
    tr = transport or FakeLLMTransport()
    tts = tts_factory or FakeTTSFactory()
    stt = stt_factory or FakeSTTFactory()

    actions = ActionRegistry(
        config=cfg,
        webbrowser_open=wb,
        wikipedia_mod=wiki,
        pywhatkit_loader=pwk,
        smtp_factory=smtp,
        clock=clk,
    )
    llm_client = LLMClient(config=cfg, transport=tr)
    voice = VoiceService(config=cfg, tts_factory=tts, stt_factory=stt)
    service = AssistantService(
        config=cfg,
        llm_client=llm_client,
        actions=actions,
        voice=voice,
    )
    return {
        "config": cfg,
        "actions": actions,
        "llm": llm_client,
        "voice": voice,
        "service": service,
        "clock": clk,
        "webbrowser": wb,
        "wikipedia": wiki,
        "pywhatkit": pwk,
        "smtp": smtp,
        "transport": tr,
        "tts": tts,
        "stt": stt,
    }


def _destroy_root(root: Optional[tk.Tk]) -> None:
    if root is None:
        return
    try:
        for child in list(root.winfo_children()):
            if isinstance(child, tk.Toplevel):
                try:
                    child.destroy()
                except tk.TclError:
                    pass
    except tk.TclError:
        pass
    try:
        root.quit()
    except tk.TclError:
        pass
    try:
        root.destroy()
    except tk.TclError:
        pass


def _walk_widgets(node: Any) -> List[Any]:
    out: List[Any] = []
    try:
        children = list(node.winfo_children())
    except tk.TclError:
        return out
    for child in children:
        out.append(child)
        out.extend(_walk_widgets(child))
    return out


def _collect_ui_text(root: tk.Misc) -> Dict[str, str]:
    transcripts: List[str] = []
    labels: List[str] = []
    all_parts: List[str] = []

    for w in _walk_widgets(root):
        try:
            cls_name = w.winfo_class()
        except tk.TclError:
            continue
        text_val = ""
        if cls_name == "Text":
            try:
                text_val = w.get("1.0", "end-1c")
            except tk.TclError:
                pass
            if text_val:
                transcripts.append(text_val)
        elif cls_name == "Treeview":
            try:
                items = []
                for iid in w.get_children(""):
                    it = w.item(iid)
                    if it.get("text"):
                        items.append(str(it["text"]))
                    for v in it.get("values") or ():
                        items.append(str(v))
                text_val = " ".join(items)
            except tk.TclError:
                pass
        elif cls_name == "Listbox":
            try:
                text_val = " ".join(str(x) for x in w.get(0, "end"))
            except tk.TclError:
                pass
        else:
            parts = []
            try:
                t = w.cget("text")
                if t:
                    parts.append(str(t))
            except tk.TclError:
                pass
            try:
                tv = str(w.cget("textvariable"))
                if tv:
                    parts.append(str(root.getvar(tv)))
            except tk.TclError:
                pass
            text_val = " ".join(parts)
            if cls_name in ("Label", "TLabel", "Labelframe", "TLabelframe") and text_val:
                labels.append(text_val)

        if text_val:
            all_parts.append(text_val)

    return {
        "transcript": "\n".join(transcripts),
        "labels": "\n".join(labels),
        "all": "\n".join(all_parts),
    }


def _find_buttons(root: tk.Misc, keywords: Sequence[str]) -> List[Any]:
    lowered = [k.lower() for k in keywords]
    matches: List[Any] = []
    for w in _walk_widgets(root):
        try:
            if w.winfo_class() not in ("Button", "TButton"):
                continue
            txt = str(w.cget("text") or "").lower()
            if any(kw in txt for kw in lowered):
                matches.append(w)
        except tk.TclError:
            continue
    return matches


class TestCrossFeatureCombinationsE2E(unittest.TestCase):
    """Tier 3: Pairwise Cross-Feature Interactions (T3-01..T3-20)."""

    def test_T3_01_config_to_llm_base_url_model_and_timeout(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "chat",
                "parameters": {},
                "extracted_values": {"status": "ok"},
                "answer": "Configured response.",
                "missing_fields": [],
            }
        )
        stack = _make_stack(
            env_values={
                "JARVIS_LLM_API_KEY": DUMMY_API_KEY,
                "JARVIS_LLM_BASE_URL": "https://llm.example.com/v1/",
                "JARVIS_LLM_MODEL": "custom-model-v2",
                "JARVIS_LLM_TIMEOUT": "17.5",
            },
            transport=transport,
        )

        res = stack["llm"].analyze_and_extract("Hello assistant")
        self.assertTrue(res.ok)
        self.assertEqual(len(transport.requests), 1)
        req = transport.requests[0]
        self.assertEqual(req["url"], "https://llm.example.com/v1/chat/completions")
        self.assertEqual(req["payload"]["model"], "custom-model-v2")
        self.assertAlmostEqual(float(req["timeout"]), 17.5, places=2)
        self.assertIn(DUMMY_API_KEY, req["headers"].get("Authorization", ""))

    def test_T3_02_config_to_whatsapp_default_country_code_and_contacts(self) -> None:
        pwk_loader = FakePyWhatKitLoader()
        stack = _make_stack(
            env_values={
                "JARVIS_DEFAULT_COUNTRY_CODE": "+44",
                "JARVIS_CONTACTS_JSON": json.dumps({"bob": "+447700900123"}),
            },
            pywhatkit_loader=pwk_loader,
        )

        res = stack["actions"].execute(
            "whatsapp",
            {"phone": "7700900123", "message": "Meet at 4pm"},
        )
        self.assertTrue(res.ok, f"WhatsApp action failed: {res.error}")
        self.assertEqual(len(pwk_loader.module.whatsapp_calls), 1)
        call = pwk_loader.module.whatsapp_calls[0]
        self.assertEqual(call["phone_no"], "+447700900123")
        self.assertEqual(call["message"], "Meet at 4pm")

    def test_T3_03_config_to_email_smtp_creds_and_contact_alias(self) -> None:
        smtp_conn = FakeSMTPConnection()
        smtp_factory = FakeSMTPFactory(connection=smtp_conn)
        stack = _make_stack(
            env_values={
                "JARVIS_SMTP_HOST": "smtp.example.com",
                "JARVIS_SMTP_PORT": "587",
                "JARVIS_SMTP_USER": DUMMY_EMAIL,
                "JARVIS_SMTP_PASSWORD": DUMMY_SMTP_PASSWORD,
                "JARVIS_CONTACTS_JSON": json.dumps({"alice": DUMMY_RECIPIENT_EMAIL}),
            },
            smtp_factory=smtp_factory,
        )

        res = stack["actions"].execute(
            "email",
            {"to": "alice", "subject": "Quarterly Report", "body": "Ready for review."},
        )
        self.assertTrue(res.ok, f"Email action failed: {res.error}")
        self.assertEqual(smtp_factory.calls, [("smtp.example.com", 587)])
        self.assertEqual(smtp_conn.login_calls, [(DUMMY_EMAIL, DUMMY_SMTP_PASSWORD)])
        self.assertEqual(len(smtp_conn.sent_messages), 1)
        sent_msg = smtp_conn.sent_messages[0]
        self.assertIn(DUMMY_RECIPIENT_EMAIL, str(sent_msg["To"]))
        self.assertEqual(str(sent_msg["Subject"]), "Quarterly Report")

    def test_T3_04_config_to_voice_enabled_and_stt_timeout(self) -> None:
        tts_disabled = FakeTTSFactory()
        stt_disabled = FakeSTTFactory(text="ignored")
        stack_off = _make_stack(
            env_values={"JARVIS_VOICE_ENABLED": "false"},
            tts_factory=tts_disabled,
            stt_factory=stt_disabled,
        )
        speak_res = stack_off["voice"].speak("Should not speak")
        listen_res = stack_off["voice"].listen()
        self.assertFalse(speak_res.ok)
        self.assertFalse(listen_res.ok)
        self.assertEqual(tts_disabled.calls, [])
        self.assertEqual(stt_disabled.calls, 0)

        stt_enabled = FakeSTTFactory(text="what time is it")
        stack_on = _make_stack(
            env_values={"JARVIS_VOICE_ENABLED": "true", "JARVIS_STT_TIMEOUT": "3.5"},
            stt_factory=stt_enabled,
        )
        res_on = stack_on["voice"].listen()
        self.assertTrue(res_on.ok)
        self.assertEqual(res_on.text, "what time is it")
        self.assertEqual(len(stt_enabled.adapter.listen_calls), 1)
        self.assertAlmostEqual(float(stt_enabled.adapter.listen_calls[0]["timeout"]), 3.5, places=2)

    def test_T3_05_llm_to_wikipedia_action(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "wikipedia",
                "parameters": {"query": "Alan Turing"},
                "extracted_values": {"person": "Alan Turing", "field": "computer science"},
                "answer": "Fetching Alan Turing biography.",
                "missing_fields": [],
            }
        )
        wiki = FakeWikipedia(
            responses={"Alan Turing": "Alan Turing was a pioneer of theoretical computer science."}
        )
        stack = _make_stack(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            wikipedia_mod=wiki,
            transport=transport,
        )
        resp = stack["service"].handle_request("Tell me about Alan Turing")
        self.assertTrue(resp.ok)
        self.assertTrue(resp.used_llm)
        self.assertEqual(resp.action, "wikipedia")
        self.assertIn("theoretical computer science", resp.reply)
        self.assertEqual(resp.extracted_values.get("person"), "Alan Turing")

    def test_T3_06_llm_to_whatsapp_action(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "whatsapp",
                "parameters": {"phone": "9876543210", "message": "Meeting at 5pm"},
                "extracted_values": {"phone": "9876543210", "message": "Meeting at 5pm"},
                "answer": "Sending WhatsApp message.",
                "missing_fields": [],
            }
        )
        pwk_loader = FakePyWhatKitLoader()
        stack = _make_stack(
            env_values={
                "JARVIS_LLM_API_KEY": DUMMY_API_KEY,
                "JARVIS_DEFAULT_COUNTRY_CODE": "+91",
            },
            pywhatkit_loader=pwk_loader,
            transport=transport,
        )
        resp = stack["service"].handle_request("Send a WhatsApp message to 9876543210 saying Meeting at 5pm")
        self.assertTrue(resp.ok)
        self.assertEqual(resp.action, "whatsapp")
        self.assertEqual(len(pwk_loader.module.whatsapp_calls), 1)
        self.assertEqual(pwk_loader.module.whatsapp_calls[0]["phone_no"], "+919876543210")
        self.assertEqual(pwk_loader.module.whatsapp_calls[0]["message"], "Meeting at 5pm")

    def test_T3_07_llm_to_email_action(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "email",
                "parameters": {"to": "alice", "subject": "Lunch", "body": "Let us meet at noon."},
                "extracted_values": {"to": "alice", "subject": "Lunch"},
                "answer": "Sending email to alice.",
                "missing_fields": [],
            }
        )
        smtp_conn = FakeSMTPConnection()
        stack = _make_stack(
            env_values={
                "JARVIS_LLM_API_KEY": DUMMY_API_KEY,
                "JARVIS_SMTP_HOST": "smtp.example.com",
                "JARVIS_SMTP_PORT": "587",
                "JARVIS_SMTP_USER": DUMMY_EMAIL,
                "JARVIS_SMTP_PASSWORD": DUMMY_SMTP_PASSWORD,
                "JARVIS_CONTACTS_JSON": json.dumps({"alice": DUMMY_RECIPIENT_EMAIL}),
            },
            smtp_factory=FakeSMTPFactory(connection=smtp_conn),
            transport=transport,
        )
        resp = stack["service"].handle_request("Email alice about Lunch saying Let us meet at noon.")
        self.assertTrue(resp.ok)
        self.assertEqual(resp.action, "email")
        self.assertEqual(len(smtp_conn.sent_messages), 1)
        self.assertIn(DUMMY_RECIPIENT_EMAIL, str(smtp_conn.sent_messages[0]["To"]))

    def test_T3_08_llm_to_youtube_action(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "play_youtube",
                "parameters": {"query": "Lo-Fi beats"},
                "extracted_values": {"video_query": "Lo-Fi beats"},
                "answer": "Playing Lo-Fi beats on YouTube.",
                "missing_fields": [],
            }
        )
        pwk_loader = FakePyWhatKitLoader()
        stack = _make_stack(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            pywhatkit_loader=pwk_loader,
            transport=transport,
        )
        resp = stack["service"].handle_request("Could you put on Lo-Fi beats on YouTube?")
        self.assertTrue(resp.ok)
        self.assertEqual(pwk_loader.module.playonyt_calls, ["Lo-Fi beats"])

    def test_T3_09_llm_to_time_action(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "time",
                "parameters": {},
                "extracted_values": {"intent": "time"},
                "answer": "Checking the current time.",
                "missing_fields": [],
            }
        )
        clock = FixedClock(datetime(2026, 11, 27, 16, 45, 30))
        stack = _make_stack(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            clock=clock,
            transport=transport,
        )
        resp = stack["service"].handle_request("Please check my local clock hour and minutes")
        self.assertTrue(resp.ok)
        self.assertEqual(resp.action, "time")
        self.assertIn("16:45:30", resp.reply)

    def test_T3_10_llm_to_google_search_action(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "google_search",
                "parameters": {"query": "Python 3.9 release notes"},
                "extracted_values": {"query": "Python 3.9 release notes"},
                "answer": "Searching Google for Python 3.9 release notes.",
                "missing_fields": [],
            }
        )
        pwk_loader = FakePyWhatKitLoader()
        browser = FakeWebBrowser()
        stack = _make_stack(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            pywhatkit_loader=pwk_loader,
            webbrowser_open=browser,
            transport=transport,
        )
        resp = stack["service"].handle_request("Find Python 3.9 release notes online")
        self.assertTrue(resp.ok)
        self.assertEqual(resp.action, "google_search")
        self.assertTrue(
            bool(pwk_loader.module.search_calls) or bool(browser.opened_urls),
            "Expected google_search to invoke pywhatkit.search or webbrowser.open",
        )

    def test_T3_11_llm_errors_to_assistant_error_state(self) -> None:
        AssistantState = require_attr("jarvis.models", "AssistantState")
        transport = FakeLLMTransport(
            responses=[
                (401, {"error": {"message": "Unauthorized"}}),
                requests.Timeout("Request timed out"),
            ]
        )
        stack = _make_stack(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            transport=transport,
        )

        resp1 = stack["service"].handle_request("Summarize dark matter")
        self.assertFalse(resp1.ok)
        self.assertEqual(resp1.state, AssistantState.ERROR)
        self.assertTrue(bool((resp1.error or "").strip()))

        resp2 = stack["service"].handle_request("Summarize general relativity")
        self.assertFalse(resp2.ok)
        self.assertEqual(resp2.state, AssistantState.ERROR)
        self.assertTrue(bool((resp2.error or "").strip()))

    def test_T3_12_voice_stt_assistant_and_tts_round_trip(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 13, 14, 15))
        stt_factory = FakeSTTFactory(text="what time is it")
        tts_factory = FakeTTSFactory()
        stack = _make_stack(clock=clock, stt_factory=stt_factory, tts_factory=tts_factory)

        voice_res, resp = stack["service"].listen_and_handle(speak_reply=True)
        self.assertTrue(voice_res.ok)
        self.assertEqual(voice_res.text, "what time is it")
        self.assertIsNotNone(resp)
        assert resp is not None
        self.assertTrue(resp.ok)
        self.assertIn("13:14:15", resp.reply)
        self.assertTrue(
            any("13:14:15" in spoken for spoken in tts_factory.engine.spoken_texts),
            f"Expected TTS to speak reply, got {tts_factory.engine.spoken_texts}",
        )

    def test_T3_13_assistant_speak_reply_with_tts_failure_degrades_gracefully(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 9, 30, 0))
        tts_factory = FakeTTSFactory(raise_exc=RuntimeError("SAPI5 COMError"))
        stack = _make_stack(clock=clock, tts_factory=tts_factory)

        resp = stack["service"].handle_request("what time is it", speak_reply=True)
        self.assertTrue(resp.ok)
        self.assertIn("09:30:00", resp.reply)

    def test_T3_14_assistant_to_cli_json_schema(self) -> None:
        require_module("jarvis.assistant")
        proc = run_cli(["--query", "what time is it", "--json"])
        self.assertEqual(proc.returncode, 0, f"stderr={proc.stderr}")
        self.assertNotIn("Traceback", proc.stderr)
        data = json.loads(proc.stdout.strip())
        for key in ("ok", "state", "reply", "action", "data", "extracted_values"):
            self.assertIn(key, data, f"Missing JSON key '{key}' in CLI output: {data}")
        self.assertTrue(data["ok"])
        self.assertEqual(data["action"], "time")

    def test_T3_15_assistant_to_ui_status_transitions(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "chat",
                "parameters": {},
                "extracted_values": {"topic": "gravity"},
                "answer": "Gravity curves spacetime.",
                "missing_fields": [],
            }
        )
        transport.enqueue_response(401, {"error": {"message": "Bad key"}})

        stack = _make_stack(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            transport=transport,
        )
        root = None
        try:
            root, app = create_app(config=stack["config"], assistant_service=stack["service"])
            root.withdraw()

            app.submit_query("Explain gravity")
            ok_idle = pump_tk_events(
                root,
                predicate=lambda: (
                    "Gravity curves spacetime." in _collect_ui_text(root)["all"]
                    and (
                        "idle" in _collect_ui_text(root)["labels"].lower()
                        or "ready" in _collect_ui_text(root)["labels"].lower()
                    )
                ),
                timeout_sec=4.0,
            )
            self.assertTrue(ok_idle)

            app.submit_query("Explain entropy")
            ok_err = pump_tk_events(
                root,
                predicate=lambda: "error" in _collect_ui_text(root)["labels"].lower(),
                timeout_sec=4.0,
            )
            self.assertTrue(ok_err)
        finally:
            _destroy_root(root)

    def test_T3_16_llm_extracted_values_to_ui_retrieved_data_card(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "chat",
                "parameters": {},
                "extracted_values": {"planet": "Saturn", "moons": "146", "rings": "ice"},
                "answer": "Saturn is a gas giant with prominent icy rings.",
                "missing_fields": [],
            }
        )
        stack = _make_stack(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            transport=transport,
        )
        root = None
        try:
            root, app = create_app(config=stack["config"], assistant_service=stack["service"])
            root.withdraw()
            app.submit_query("Tell me about Saturn")
            ok = pump_tk_events(
                root,
                predicate=lambda: "Saturn" in _collect_ui_text(root)["all"] and "146" in _collect_ui_text(root)["all"],
                timeout_sec=4.0,
            )
            self.assertTrue(ok)
            all_text = _collect_ui_text(root)["all"]
            self.assertIn("planet", all_text)
            self.assertIn("146", all_text)
            self.assertIn("ice", all_text)
        finally:
            _destroy_root(root)

    def test_T3_17_voice_to_ui_mic_button_trigger(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        browser = FakeWebBrowser()
        stt_factory = FakeSTTFactory(text="open youtube")
        stack = _make_stack(webbrowser_open=browser, stt_factory=stt_factory)

        root = None
        try:
            root, app = create_app(config=stack["config"], assistant_service=stack["service"])
            root.withdraw()
            mic_buttons = _find_buttons(root, ["mic", "voice", "listen"])
            if mic_buttons:
                mic_buttons[0].invoke()
            else:
                app.trigger_voice()

            ok = pump_tk_events(
                root,
                predicate=lambda: len(browser.opened_urls) >= 1,
                timeout_sec=4.0,
            )
            self.assertTrue(ok, "Voice command from UI did not open YouTube")
            self.assertTrue(any("youtube.com" in u for u in browser.opened_urls))
            self.assertIn("open youtube", _collect_ui_text(root)["transcript"].lower())
        finally:
            _destroy_root(root)

    def test_T3_18_save_env_config_reload_and_assistant_update_config(self) -> None:
        load_config = require_attr("jarvis.config", "load_config")
        save_env_config = require_attr("jarvis.config", "save_env_config")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env_path = tmp_path / ".env"
            stack = _make_stack(
                tmp_dir=tmp_path,
                env_values={"JARVIS_USER_NAME": "OldName", "JARVIS_LLM_API_KEY": ""},
            )
            self.assertFalse(stack["service"].config.has_llm_key())

            save_env_config(
                {
                    "JARVIS_USER_NAME": "NewName",
                    "JARVIS_LLM_API_KEY": DUMMY_API_KEY,
                    "JARVIS_LLM_MODEL": "gpt-4o",
                },
                env_path=env_path,
            )
            with clean_env_vars():
                reloaded_cfg = load_config(env_path=env_path)

            stack["service"].update_config(reloaded_cfg)
            stack["transport"].enqueue_extraction(
                {
                    "intent": "chat",
                    "parameters": {},
                    "extracted_values": {"user": "NewName"},
                    "answer": "Updated config active for NewName.",
                    "missing_fields": [],
                }
            )
            resp = stack["service"].handle_request("Check my updated profile")
            self.assertTrue(resp.ok)
            self.assertTrue(resp.used_llm)
            self.assertEqual(stack["transport"].requests[0]["payload"]["model"], "gpt-4o")
            self.assertIn("NewName", resp.reply)

    def test_T3_19_greeting_assistant_greet_and_ui_startup_transcript(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        clock = FixedClock(datetime(2026, 11, 27, 8, 15, 0))
        stack = _make_stack(
            env_values={"JARVIS_USER_NAME": "Priya", "JARVIS_BOT_NAME": "Jarvis"},
            clock=clock,
        )
        greeting = stack["service"].greet()
        self.assertIn("morning", greeting.lower())

        root = None
        try:
            root, _app = create_app(config=stack["config"], assistant_service=stack["service"])
            root.withdraw()
            pump_tk_events(root)
            transcript = _collect_ui_text(root)["transcript"].lower()
            self.assertTrue(
                "morning" in transcript or "jarvis" in transcript or "priya" in transcript,
                f"Expected startup greeting in UI transcript, got: {transcript!r}",
            )
        finally:
            _destroy_root(root)

    def test_T3_20_email_missing_smtp_creds_to_ui_error_feedback(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "email",
                "parameters": {
                    "to": DUMMY_RECIPIENT_EMAIL,
                    "subject": "Status",
                    "body": "Hello",
                },
                "extracted_values": {"to": DUMMY_RECIPIENT_EMAIL, "subject": "Status"},
                "answer": "Attempting to send email.",
                "missing_fields": [],
            }
        )
        smtp_factory = FakeSMTPFactory()
        stack = _make_stack(
            env_values={
                "JARVIS_LLM_API_KEY": DUMMY_API_KEY,
                "JARVIS_SMTP_USER": "",
                "JARVIS_SMTP_PASSWORD": "",
            },
            smtp_factory=smtp_factory,
            transport=transport,
        )

        root = None
        try:
            root, app = create_app(config=stack["config"], assistant_service=stack["service"])
            root.withdraw()
            app.submit_query(f"Send an email to {DUMMY_RECIPIENT_EMAIL} about Status")
            ok = pump_tk_events(
                root,
                predicate=lambda: "error" in _collect_ui_text(root)["labels"].lower(),
                timeout_sec=4.0,
            )
            self.assertTrue(ok, f"Expected UI ERROR state on missing SMTP creds: {_collect_ui_text(root)}")
            self.assertEqual(smtp_factory.calls, [])
        finally:
            _destroy_root(root)
