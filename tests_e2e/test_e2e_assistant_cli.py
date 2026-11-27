"""Opaque-box E2E tests for F15 (AssistantService Orchestrator & main.py CLI).

Covers Tiers 1 & 2:
- T1-F15-01..06 (greet, fast-path without LLM, NL LLM->action->extracted_values,
  update_config, CLI --query --json, CLI interactive stdin loop)
- T2-F15-01..05 (empty/whitespace, "None" sentinel, missing_fields guard,
  listen_and_handle STT failure, CLI empty query & EOF)
"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import tempfile
from typing import Any, Optional
import unittest

from tests_e2e.helpers import (
    DUMMY_API_KEY,
    DUMMY_PHONE,
    FakeLLMTransport,
    FakePyWhatKitLoader,
    FakeSTTFactory,
    FakeTTSFactory,
    FakeWebBrowser,
    FakeWikipedia,
    FixedClock,
    build_test_config,
    require_attr,
    require_module,
    run_cli,
)


def _make_assistant_service(
    *,
    env_values: Optional[dict] = None,
    clock: Optional[FixedClock] = None,
    wikipedia_mod: Optional[FakeWikipedia] = None,
    pywhatkit_loader: Optional[FakePyWhatKitLoader] = None,
    webbrowser_open: Optional[FakeWebBrowser] = None,
    transport: Optional[FakeLLMTransport] = None,
    tts_factory: Optional[FakeTTSFactory] = None,
    stt_factory: Optional[FakeSTTFactory] = None,
) -> Any:
    ActionRegistry = require_attr("jarvis.actions", "ActionRegistry")
    LLMClient = require_attr("jarvis.llm", "LLMClient")
    VoiceService = require_attr("jarvis.voice", "VoiceService")
    AssistantService = require_attr("jarvis.assistant", "AssistantService")

    with tempfile.TemporaryDirectory() as tmp:
        cfg = build_test_config(tmp_dir=Path(tmp), env_values=env_values or {})

    actions = ActionRegistry(
        config=cfg,
        webbrowser_open=webbrowser_open or FakeWebBrowser(),
        wikipedia_mod=wikipedia_mod or FakeWikipedia(),
        pywhatkit_loader=pywhatkit_loader or FakePyWhatKitLoader(),
        clock=clock or FixedClock(),
    )
    llm_client = LLMClient(config=cfg, transport=transport or FakeLLMTransport())
    voice = VoiceService(
        config=cfg,
        tts_factory=tts_factory or FakeTTSFactory(),
        stt_factory=stt_factory or FakeSTTFactory(),
    )
    return AssistantService(
        config=cfg,
        llm_client=llm_client,
        actions=actions,
        voice=voice,
    )


class TestAssistantOrchestratorAndCLIE2E(unittest.TestCase):
    """F15: AssistantService & main.py CLI (Tiers 1 & 2)."""

    def test_T1_F15_01_greet_uses_config_and_clock(self) -> None:
        clock = FixedClock(datetime(2026, 11, 27, 9, 30, 0))
        service = _make_assistant_service(
            env_values={"JARVIS_USER_NAME": "Alex", "JARVIS_BOT_NAME": "Jarvis"},
            clock=clock,
        )
        greeting = service.greet()
        self.assertIsInstance(greeting, str)
        self.assertTrue(greeting.strip())
        self.assertIn("morning", greeting.lower())

    def test_T1_F15_02_fast_path_time_runs_without_llm_key(self) -> None:
        transport = FakeLLMTransport()
        clock = FixedClock(datetime(2026, 11, 27, 14, 5, 9))
        service = _make_assistant_service(
            env_values={"JARVIS_LLM_API_KEY": ""},
            clock=clock,
            transport=transport,
        )
        resp = service.handle_request("what time is it")

        self.assertTrue(resp.ok)
        self.assertFalse(resp.used_llm)
        self.assertEqual(resp.action, "time")
        self.assertEqual(len(transport.requests), 0)
        self.assertIn("14:05:09", resp.reply)

    def test_T1_F15_03_nl_query_via_llm_executes_action_and_records_values(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "wikipedia",
                "parameters": {"query": "Ada Lovelace"},
                "extracted_values": {"topic": "Ada Lovelace", "source": "wikipedia"},
                "answer": "Looking up Ada Lovelace.",
                "missing_fields": [],
            }
        )
        wiki = FakeWikipedia(
            responses={
                "Ada Lovelace": "Ada Lovelace was an English mathematician and pioneer of computing."
            }
        )
        service = _make_assistant_service(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            wikipedia_mod=wiki,
            transport=transport,
        )

        resp = service.handle_request("Could you look up the biography of Ada Lovelace?")

        self.assertTrue(resp.ok)
        self.assertTrue(resp.used_llm)
        self.assertEqual(resp.action, "wikipedia")
        self.assertEqual(len(transport.requests), 1)
        self.assertEqual(len(wiki.calls), 1)
        self.assertIn("Ada Lovelace", wiki.calls[0][0])
        self.assertIn("Ada Lovelace", resp.reply)
        self.assertEqual(resp.extracted_values.get("topic"), "Ada Lovelace")

    def test_T1_F15_04_update_config_propagates_to_assistant_and_llm(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "chat",
                "parameters": {},
                "extracted_values": {"greeting_target": "Nova"},
                "answer": "Hello Nova, ready to help.",
                "missing_fields": [],
            }
        )
        service = _make_assistant_service(
            env_values={"JARVIS_USER_NAME": "InitialUser", "JARVIS_LLM_API_KEY": ""},
            transport=transport,
        )
        with tempfile.TemporaryDirectory() as tmp:
            new_cfg = build_test_config(
                tmp_dir=Path(tmp),
                env_values={
                    "JARVIS_USER_NAME": "Nova",
                    "JARVIS_LLM_API_KEY": DUMMY_API_KEY,
                },
            )
        service.update_config(new_cfg)

        resp = service.handle_request("Say hello to me using my updated profile")
        self.assertTrue(resp.ok)
        self.assertTrue(resp.used_llm)
        self.assertEqual(len(transport.requests), 1)
        self.assertIn("Nova", resp.reply)

    def test_T1_F15_05_cli_query_json_subprocess(self) -> None:
        require_module("jarvis.assistant")
        proc = run_cli(["--query", "what time is it", "--json"])
        self.assertEqual(
            proc.returncode,
            0,
            f"CLI failed (rc={proc.returncode}): stderr={proc.stderr}",
        )
        self.assertNotIn("Traceback", proc.stderr)
        payload = json.loads(proc.stdout.strip())
        self.assertTrue(payload.get("ok"))
        self.assertEqual(payload.get("action"), "time")
        self.assertTrue(str(payload.get("reply", "")).strip())

    def test_T1_F15_06_cli_interactive_stdin_loop_exits_cleanly(self) -> None:
        require_module("jarvis.assistant")
        proc = run_cli([], stdin_text="what time is it\nexit\n")
        self.assertEqual(
            proc.returncode,
            0,
            f"CLI interactive failed (rc={proc.returncode}): stderr={proc.stderr}",
        )
        self.assertNotIn("Traceback", proc.stderr)
        self.assertTrue(proc.stdout.strip())

    def test_T2_F15_01_empty_and_whitespace_request_rejected_gracefully(self) -> None:
        transport = FakeLLMTransport()
        service = _make_assistant_service(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            transport=transport,
        )
        resp = service.handle_request("   \t\n  ")
        self.assertFalse(resp.ok)
        self.assertEqual(len(transport.requests), 0)
        self.assertTrue(bool((resp.error or "").strip() or (resp.reply or "").strip()))

    def test_T2_F15_02_none_sentinel_rejected_without_dispatching_actions(self) -> None:
        wiki = FakeWikipedia()
        pwk_loader = FakePyWhatKitLoader()
        browser = FakeWebBrowser()
        transport = FakeLLMTransport()
        service = _make_assistant_service(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            wikipedia_mod=wiki,
            pywhatkit_loader=pwk_loader,
            webbrowser_open=browser,
            transport=transport,
        )

        for sentinel in ("None", "none"):
            resp = service.handle_request(sentinel)
            self.assertFalse(resp.ok)

        self.assertEqual(wiki.calls, [])
        self.assertEqual(pwk_loader.calls, 0)
        self.assertEqual(browser.opened_urls, [])
        self.assertEqual(len(transport.requests), 0)

    def test_T2_F15_03_missing_fields_blocks_premature_action_execution(self) -> None:
        AssistantState = require_attr("jarvis.models", "AssistantState")
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "whatsapp",
                "parameters": {"phone": DUMMY_PHONE},
                "extracted_values": {"recipient": DUMMY_PHONE},
                "answer": "What message would you like to send?",
                "missing_fields": ["message"],
            }
        )
        pwk_loader = FakePyWhatKitLoader()
        service = _make_assistant_service(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            pywhatkit_loader=pwk_loader,
            transport=transport,
        )

        resp = service.handle_request(f"Send a WhatsApp message to {DUMMY_PHONE}")
        self.assertTrue(resp.ok)
        self.assertNotEqual(resp.state, AssistantState.ERROR)
        self.assertEqual(pwk_loader.module.whatsapp_calls, [])
        self.assertEqual(pwk_loader.calls, 0)
        self.assertEqual(resp.extracted_values.get("recipient"), DUMMY_PHONE)
        self.assertIn("message", resp.reply.lower())

    def test_T2_F15_04_listen_and_handle_returns_cleanly_on_stt_failure(self) -> None:
        stt_factory = FakeSTTFactory(raise_exc=RuntimeError("Microphone unavailable"))
        transport = FakeLLMTransport()
        service = _make_assistant_service(
            env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            stt_factory=stt_factory,
            transport=transport,
        )

        voice_res, resp = service.listen_and_handle()
        self.assertFalse(voice_res.ok)
        self.assertEqual(voice_res.text, "")
        self.assertTrue(bool(voice_res.error))
        self.assertEqual(len(transport.requests), 0)
        if resp is not None:
            self.assertFalse(resp.ok)

    def test_T2_F15_05_cli_empty_query_json_and_empty_eof(self) -> None:
        require_module("jarvis.assistant")
        proc_empty = run_cli(["--query", "", "--json"])
        self.assertNotIn("Traceback", proc_empty.stdout + proc_empty.stderr)
        payload = json.loads(proc_empty.stdout.strip())
        self.assertFalse(payload.get("ok"))

        proc_eof = run_cli([], stdin_text="")
        self.assertEqual(proc_eof.returncode, 0)
        self.assertNotIn("Traceback", proc_eof.stdout + proc_eof.stderr)
