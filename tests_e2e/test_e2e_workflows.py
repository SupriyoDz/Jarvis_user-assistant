"""Opaque-box E2E Tier 4 tests: Real-World Multi-Step Workflows (T4-01..T4-08).

Verifies full end-to-end daily-use workflows across Config, Actions, Voice,
LLM, AssistantService, CLI, and Desktop UI, plus gated live-LLM smoke test.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
import tkinter as tk
from typing import Any, Dict, List, Optional
import unittest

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
    live_llm_enabled,
    pump_tk_events,
    require_attr,
    require_module,
    run_cli,
)


def _build_stack(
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


def _ensure_speak_toggle_enabled(root: tk.Misc) -> None:
    for w in _walk_widgets(root):
        try:
            cls_name = w.winfo_class()
        except tk.TclError:
            continue
        if cls_name not in ("Checkbutton", "TCheckbutton"):
            continue
        try:
            txt = str(w.cget("text") or "").lower()
        except tk.TclError:
            continue
        if "speak" not in txt and "tts" not in txt and "voice reply" not in txt:
            continue
        is_on = False
        try:
            if hasattr(w, "instate"):
                is_on = bool(w.instate(["selected"]))
            else:
                var_name = str(w.cget("variable"))
                if var_name:
                    is_on = bool(root.getvar(var_name))
        except tk.TclError:
            is_on = False
        if not is_on:
            try:
                w.invoke()
            except tk.TclError:
                pass


class TestRealWorldWorkflowsE2E(unittest.TestCase):
    """Tier 4: End-to-End Daily-Use Workflows (T4-01..T4-08)."""

    def test_T4_01_morning_briefing_workflow(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 8, 30, 0))
        wiki = FakeWikipedia(
            responses={
                "Nikola Tesla": "Nikola Tesla was a Serbian-American inventor and electrical engineer."
            }
        )
        browser = FakeWebBrowser()
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "wikipedia",
                "parameters": {"query": "Nikola Tesla"},
                "extracted_values": {"person": "Nikola Tesla", "discipline": "electrical engineering"},
                "answer": "Here is a summary on Nikola Tesla.",
                "missing_fields": [],
            }
        )
        stack = _build_stack(
            env_values={"JARVIS_USER_NAME": "Sam", "JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            clock=clock,
            wikipedia_mod=wiki,
            webbrowser_open=browser,
            transport=transport,
        )
        svc = stack["service"]

        greeting = svc.greet()
        self.assertIn("morning", greeting.lower())

        time_resp = svc.handle_request("what time is it")
        self.assertTrue(time_resp.ok)
        self.assertFalse(time_resp.used_llm)
        self.assertIn("08:30:00", time_resp.reply)

        wiki_resp = svc.handle_request("Tell me a bit about Nikola Tesla")
        self.assertTrue(wiki_resp.ok)
        self.assertTrue(wiki_resp.used_llm)
        self.assertEqual(wiki_resp.action, "wikipedia")
        self.assertIn("inventor", wiki_resp.reply)
        self.assertEqual(wiki_resp.extracted_values.get("person"), "Nikola Tesla")

        spotify_resp = svc.handle_request("open spotify")
        self.assertTrue(spotify_resp.ok)
        self.assertTrue(any("spotify.com" in url for url in browser.opened_urls))
        self.assertEqual(len(transport.requests), 1)

    def test_T4_02_nl_email_drafting_via_contact_alias(self) -> None:
        smtp_conn = FakeSMTPConnection()
        smtp_factory = FakeSMTPFactory(connection=smtp_conn)
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "email",
                "parameters": {
                    "to": "manager",
                    "subject": "Weekly Status",
                    "body": "All milestones are on track.",
                },
                "extracted_values": {
                    "recipient": "manager",
                    "subject": "Weekly Status",
                },
                "answer": "Email drafted and sent to manager.",
                "missing_fields": [],
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            stack = _build_stack(
                tmp_dir=Path(tmp),
                env_values={
                    "JARVIS_LLM_API_KEY": DUMMY_API_KEY,
                    "JARVIS_SMTP_HOST": "smtp.example.com",
                    "JARVIS_SMTP_PORT": "587",
                    "JARVIS_SMTP_USER": DUMMY_EMAIL,
                    "JARVIS_SMTP_PASSWORD": DUMMY_SMTP_PASSWORD,
                    "JARVIS_CONTACTS_JSON": json.dumps({"manager": DUMMY_RECIPIENT_EMAIL}),
                },
                smtp_factory=smtp_factory,
                transport=transport,
            )

        resp = stack["service"].handle_request(
            "Send an email to my manager with subject Weekly Status saying All milestones are on track."
        )
        self.assertTrue(resp.ok, f"Email workflow failed: {resp.error}")
        self.assertEqual(resp.action, "email")
        self.assertEqual(smtp_conn.login_calls, [(DUMMY_EMAIL, DUMMY_SMTP_PASSWORD)])
        self.assertEqual(len(smtp_conn.sent_messages), 1)
        msg = smtp_conn.sent_messages[0]
        self.assertIn(DUMMY_RECIPIENT_EMAIL, str(msg["To"]))
        self.assertEqual(str(msg["Subject"]), "Weekly Status")
        self.assertEqual(resp.extracted_values.get("subject"), "Weekly Status")

    def test_T4_03_whatsapp_missing_field_recovery_two_turn(self) -> None:
        AssistantState = require_attr("jarvis.models", "AssistantState")
        pwk_loader = FakePyWhatKitLoader()
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "whatsapp",
                "parameters": {"phone": DUMMY_PHONE},
                "extracted_values": {"recipient": DUMMY_PHONE},
                "answer": "What message would you like me to send?",
                "missing_fields": ["message"],
            }
        )
        transport.enqueue_extraction(
            {
                "intent": "whatsapp",
                "parameters": {"phone": DUMMY_PHONE, "message": "See you at 6pm"},
                "extracted_values": {"recipient": DUMMY_PHONE, "message": "See you at 6pm"},
                "answer": "Sending your WhatsApp message now.",
                "missing_fields": [],
            }
        )
        stack = _build_stack(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            pywhatkit_loader=pwk_loader,
            transport=transport,
        )

        turn1 = stack["service"].handle_request(f"Send a WhatsApp message to {DUMMY_PHONE}")
        self.assertTrue(turn1.ok)
        self.assertNotEqual(turn1.state, AssistantState.ERROR)
        self.assertEqual(pwk_loader.module.whatsapp_calls, [])
        self.assertEqual(pwk_loader.calls, 0)
        self.assertIn("message", turn1.reply.lower())

        turn2 = stack["service"].handle_request(f"Send WhatsApp to {DUMMY_PHONE} saying See you at 6pm")
        self.assertTrue(turn2.ok)
        self.assertEqual(len(pwk_loader.module.whatsapp_calls), 1)
        self.assertEqual(pwk_loader.module.whatsapp_calls[0]["phone_no"], DUMMY_PHONE)
        self.assertEqual(pwk_loader.module.whatsapp_calls[0]["message"], "See you at 6pm")

    def test_T4_04_multi_turn_desktop_ui_session_with_error_recovery(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        load_config = require_attr("jarvis.config", "load_config")
        save_env_config = require_attr("jarvis.config", "save_env_config")

        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "chat",
                "parameters": {},
                "extracted_values": {"topic": "Solar System", "planets": "8"},
                "answer": "The Solar System contains 8 planets orbiting the Sun.",
                "missing_fields": [],
            }
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env_path = tmp_path / ".env"
            stack = _build_stack(
                tmp_dir=tmp_path,
                env_values={"JARVIS_LLM_API_KEY": ""},
                transport=transport,
            )

            root = None
            try:
                root, app = create_app(config=stack["config"], assistant_service=stack["service"])
                root.withdraw()

                # Turn 1: Missing LLM key -> ERROR state
                app.submit_query("Summarize the solar system")
                errored = pump_tk_events(
                    root,
                    predicate=lambda: "error" in _collect_ui_text(root)["labels"].lower(),
                    timeout_sec=4.0,
                )
                self.assertTrue(errored, "Expected UI ERROR state when LLM key is missing")
                self.assertEqual(len(transport.requests), 0)

                # Recovery: save API key to .env, reload config, update assistant
                save_env_config({"JARVIS_LLM_API_KEY": DUMMY_API_KEY}, env_path=env_path)
                with clean_env_vars():
                    new_cfg = load_config(env_path=env_path)
                stack["service"].update_config(new_cfg)

                # Turn 2: Re-submit succeeds -> IDLE + Retrieved Data populated
                app.submit_query("Summarize the solar system")
                recovered = pump_tk_events(
                    root,
                    predicate=lambda: (
                        "Solar System" in _collect_ui_text(root)["all"]
                        and (
                            "idle" in _collect_ui_text(root)["labels"].lower()
                            or "ready" in _collect_ui_text(root)["labels"].lower()
                        )
                    ),
                    timeout_sec=4.0,
                )
                self.assertTrue(recovered, f"UI did not recover cleanly: {_collect_ui_text(root)}")
                all_text = _collect_ui_text(root)["all"]
                self.assertIn("8 planets", all_text)
                self.assertIn("planets", all_text)
            finally:
                _destroy_root(root)

    def test_T4_05_voice_driven_hands_free_ui_session(self) -> None:
        create_app = require_attr("jarvis.ui", "create_app")
        stt_factory = FakeSTTFactory(text="Tell me about Mercury")
        tts_factory = FakeTTSFactory()
        wiki = FakeWikipedia(
            responses={"Mercury": "Mercury is the smallest planet in the Solar System."}
        )
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "wikipedia",
                "parameters": {"query": "Mercury"},
                "extracted_values": {"planet": "Mercury", "size_rank": "smallest"},
                "answer": "Looking up Mercury.",
                "missing_fields": [],
            }
        )
        stack = _build_stack(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY, "JARVIS_VOICE_ENABLED": "true"},
            wikipedia_mod=wiki,
            transport=transport,
            tts_factory=tts_factory,
            stt_factory=stt_factory,
        )

        root = None
        try:
            root, app = create_app(config=stack["config"], assistant_service=stack["service"])
            root.withdraw()
            _ensure_speak_toggle_enabled(root)
            app.trigger_voice()

            done = pump_tk_events(
                root,
                predicate=lambda: (
                    "smallest planet" in _collect_ui_text(root)["transcript"]
                    and "Tell me about Mercury" in _collect_ui_text(root)["transcript"]
                    and "smallest" in _collect_ui_text(root)["all"]
                    and any("smallest planet" in s for s in tts_factory.engine.spoken_texts)
                ),
                timeout_sec=4.0,
            )
            self.assertTrue(done, f"Voice hands-free UI workflow incomplete: {_collect_ui_text(root)}")
            self.assertGreaterEqual(stt_factory.calls, 1)
            self.assertEqual(len(wiki.calls), 1)
            self.assertIn("Tell me about Mercury", _collect_ui_text(root)["transcript"])
            self.assertTrue(
                any("smallest planet" in s for s in tts_factory.engine.spoken_texts),
                f"Expected TTS to speak Wikipedia reply, got: {tts_factory.engine.spoken_texts}",
            )
        finally:
            _destroy_root(root)

    def test_T4_06_cli_batch_json_and_interactive_stdin_pipeline(self) -> None:
        require_module("jarvis.assistant")

        proc_json = run_cli(["--query", "what time is it", "--json"])
        self.assertEqual(proc_json.returncode, 0, f"stderr={proc_json.stderr}")
        self.assertNotIn("Traceback", proc_json.stderr)
        payload = json.loads(proc_json.stdout.strip())
        self.assertTrue(payload.get("ok"))
        self.assertEqual(payload.get("action"), "time")

        proc_empty = run_cli(["--query", "   ", "--json"])
        self.assertNotIn("Traceback", proc_empty.stdout + proc_empty.stderr)
        empty_payload = json.loads(proc_empty.stdout.strip())
        self.assertFalse(empty_payload.get("ok"))

        proc_interactive = run_cli([], stdin_text="what time is it\nstop\n")
        self.assertEqual(proc_interactive.returncode, 0, f"stderr={proc_interactive.stderr}")
        self.assertNotIn("Traceback", proc_interactive.stderr)
        self.assertTrue(proc_interactive.stdout.strip())

    def test_T4_07_settings_save_reload_new_session_persistence(self) -> None:
        load_config = require_attr("jarvis.config", "load_config")
        save_env_config = require_attr("jarvis.config", "save_env_config")
        create_app = require_attr("jarvis.ui", "create_app")

        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            save_env_config(
                {
                    "JARVIS_USER_NAME": "Elena",
                    "JARVIS_BOT_NAME": "JarvisX",
                    "JARVIS_LLM_MODEL": "gpt-4o",
                    "JARVIS_LLM_API_KEY": DUMMY_API_KEY,
                },
                env_path=env_path,
            )
            with clean_env_vars():
                reloaded_cfg = load_config(env_path=env_path)

            summary_str = json.dumps(reloaded_cfg.masked_summary())
            self.assertNotIn(DUMMY_API_KEY, summary_str)
            self.assertEqual(reloaded_cfg.user_name, "Elena")
            self.assertEqual(reloaded_cfg.bot_name, "JarvisX")
            self.assertEqual(reloaded_cfg.llm_model, "gpt-4o")

            transport = FakeLLMTransport()
            transport.enqueue_extraction(
                {
                    "intent": "chat",
                    "parameters": {},
                    "extracted_values": {"profile": "Elena"},
                    "answer": "Hello Elena from JarvisX.",
                    "missing_fields": [],
                }
            )
            ActionRegistry = require_attr("jarvis.actions", "ActionRegistry")
            LLMClient = require_attr("jarvis.llm", "LLMClient")
            VoiceService = require_attr("jarvis.voice", "VoiceService")
            AssistantService = require_attr("jarvis.assistant", "AssistantService")

            new_svc = AssistantService(
                config=reloaded_cfg,
                llm_client=LLMClient(config=reloaded_cfg, transport=transport),
                actions=ActionRegistry(config=reloaded_cfg, clock=FixedClock()),
                voice=VoiceService(
                    config=reloaded_cfg,
                    tts_factory=FakeTTSFactory(),
                    stt_factory=FakeSTTFactory(),
                ),
            )

            root = None
            try:
                root, app = create_app(config=reloaded_cfg, assistant_service=new_svc)
                root.withdraw()
                app.submit_query("Greet me with my saved profile")
                ok = pump_tk_events(
                    root,
                    predicate=lambda: "Hello Elena from JarvisX." in _collect_ui_text(root)["transcript"],
                    timeout_sec=4.0,
                )
                self.assertTrue(ok)
                self.assertEqual(transport.requests[0]["payload"]["model"], "gpt-4o")
            finally:
                _destroy_root(root)

    @unittest.skipUnless(
        live_llm_enabled(),
        "Live LLM smoke test requires JARVIS_E2E_LIVE_LLM=1 and a non-dummy API key",
    )
    def test_T4_08_live_llm_real_api_smoke(self) -> None:
        ActionRegistry = require_attr("jarvis.actions", "ActionRegistry")
        LLMClient = require_attr("jarvis.llm", "LLMClient")
        VoiceService = require_attr("jarvis.voice", "VoiceService")
        AssistantService = require_attr("jarvis.assistant", "AssistantService")

        live_key = (
            os.environ.get("JARVIS_LIVE_LLM_API_KEY", "").strip()
            or os.environ.get("JARVIS_LLM_API_KEY", "").strip()
            or os.environ.get("OPENAI_API_KEY", "").strip()
        )
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(
                tmp_dir=Path(tmp),
                overrides={"JARVIS_LLM_API_KEY": live_key},
            )
        svc = AssistantService(
            config=cfg,
            llm_client=LLMClient(config=cfg),
            actions=ActionRegistry(config=cfg),
            voice=VoiceService(config=cfg),
        )
        resp = svc.handle_request("What is 2 + 2? Answer concisely.")
        self.assertTrue(resp.ok, f"Live LLM request failed: {resp.error}")
        self.assertIn("4", resp.reply)
