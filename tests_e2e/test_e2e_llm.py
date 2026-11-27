"""Opaque-box E2E tests for F12–F14 (LLMClient, Structured Extraction, Error Handling).

Covers Tiers 1 & 2 (30 tests total: 5 Tier 1 + 5 Tier 2 per feature):
- F12: LLMClient HTTP contract, URL normalization, custom provider, context forwarding
- F13: analyze_and_extract structured JSON, markdown fence stripping, fallbacks
- F14: Graceful error handling (missing/blank keys, 401/403/429/5xx, timeouts, network)
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
from typing import Any, Dict, Optional
import unittest

import requests

from tests_e2e.helpers import (
    DUMMY_API_KEY,
    DUMMY_PHONE,
    DUMMY_RECIPIENT_EMAIL,
    FakeLLMTransport,
    build_test_config,
    require_attr,
)


def _build_llm_client(
    *,
    env_values: Optional[Dict[str, str]] = None,
    transport: Optional[FakeLLMTransport] = None,
) -> Any:
    LLMClient = require_attr("jarvis.llm", "LLMClient")
    defaults: Dict[str, str] = {
        "JARVIS_LLM_API_KEY": DUMMY_API_KEY,
        "JARVIS_LLM_BASE_URL": "https://api.example.com/v1",
        "JARVIS_LLM_MODEL": "gpt-4o-mini",
        "JARVIS_LLM_TIMEOUT": "15",
    }
    if env_values is not None:
        defaults.update(env_values)
    with tempfile.TemporaryDirectory() as tmp:
        cfg = build_test_config(tmp_dir=Path(tmp), env_values=defaults)
    return LLMClient(config=cfg, transport=transport or FakeLLMTransport())


class TestLLMClientE2E(unittest.TestCase):
    """F12: Provider-Agnostic LLM Client (`LLMClient`) — Tiers 1 & 2."""

    def test_T1_F12_01_posts_chat_completions_with_bearer_auth_model_and_timeout(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "chat",
                "parameters": {},
                "extracted_values": {"topic": "greetings"},
                "answer": "Hello!",
                "missing_fields": [],
            }
        )
        client = _build_llm_client(
            env_values={
                "JARVIS_LLM_API_KEY": DUMMY_API_KEY,
                "JARVIS_LLM_BASE_URL": "https://api.example.com/v1",
                "JARVIS_LLM_MODEL": "gpt-4o",
                "JARVIS_LLM_TIMEOUT": "22",
            },
            transport=transport,
        )
        res = client.analyze_and_extract("Say hello")
        self.assertTrue(res.ok)
        self.assertEqual(len(transport.requests), 1)
        req = transport.requests[0]
        self.assertEqual(req["url"], "https://api.example.com/v1/chat/completions")
        auth_header = req["headers"].get("Authorization") or req["headers"].get("authorization")
        self.assertEqual(auth_header, f"Bearer {DUMMY_API_KEY}")
        self.assertEqual(req["payload"].get("model"), "gpt-4o")
        self.assertEqual(float(req["timeout"]), 22.0)

    def test_T1_F12_02_trailing_slash_normalization(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "chat",
                "parameters": {},
                "extracted_values": {},
                "answer": "Normalized.",
                "missing_fields": [],
            }
        )
        client = _build_llm_client(
            env_values={"JARVIS_LLM_BASE_URL": "https://api.example.com/v1/"},
            transport=transport,
        )
        res = client.analyze_and_extract("Ping")
        self.assertTrue(res.ok)
        self.assertEqual(
            transport.requests[0]["url"],
            "https://api.example.com/v1/chat/completions",
        )
        self.assertNotIn("//chat/completions", transport.requests[0]["url"])

    def test_T1_F12_03_custom_provider_base_url_and_model(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "chat",
                "parameters": {},
                "extracted_values": {"provider": "local"},
                "answer": "Running locally.",
                "missing_fields": [],
            }
        )
        client = _build_llm_client(
            env_values={
                "JARVIS_LLM_BASE_URL": "http://localhost:11434/v1",
                "JARVIS_LLM_MODEL": "llama3.2",
            },
            transport=transport,
        )
        res = client.analyze_and_extract("Hello local model")
        self.assertTrue(res.ok)
        self.assertEqual(
            transport.requests[0]["url"],
            "http://localhost:11434/v1/chat/completions",
        )
        self.assertEqual(transport.requests[0]["payload"].get("model"), "llama3.2")

    def test_T1_F12_04_optional_context_forwarded_in_messages(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "chat",
                "parameters": {},
                "extracted_values": {"user": "Avery"},
                "answer": "Context received.",
                "missing_fields": [],
            }
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract(
            "Help me draft a note",
            context={"user_name": "Avery", "recent_topic": "Quantum Computing"},
        )
        self.assertTrue(res.ok)
        messages = transport.requests[0]["payload"].get("messages", [])
        self.assertIsInstance(messages, list)
        self.assertGreaterEqual(len(messages), 1)
        serialized_msgs = json.dumps(messages)
        self.assertIn("Avery", serialized_msgs)
        self.assertIn("Quantum Computing", serialized_msgs)

    def test_T1_F12_05_status_code_200_and_ok_true(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "time",
                "parameters": {},
                "extracted_values": {"requested": "time"},
                "answer": "Checking time.",
                "missing_fields": [],
            },
            status_code=200,
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("What is the current time?")
        self.assertTrue(res.ok)
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(res.error)
        self.assertIsNotNone(res.extraction)

    def test_T2_F12_01_empty_and_whitespace_query_skipped_before_transport(self) -> None:
        for bad_query in ("", "   \t\n  "):
            transport = FakeLLMTransport()
            client = _build_llm_client(transport=transport)
            res = client.analyze_and_extract(bad_query)
            self.assertFalse(res.ok)
            self.assertEqual(len(transport.requests), 0)
            self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F12_02_empty_base_url_fails_before_transport(self) -> None:
        LLMClient = require_attr("jarvis.llm", "LLMClient")
        transport = FakeLLMTransport()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(
                tmp_dir=Path(tmp),
                env_values={"JARVIS_LLM_API_KEY": DUMMY_API_KEY},
            )
        cfg.llm_base_url = ""
        self.assertEqual(cfg.llm_base_url, "")
        client = LLMClient(config=cfg, transport=transport)
        res = client.analyze_and_extract("Hello")
        self.assertFalse(res.ok)
        self.assertEqual(len(transport.requests), 0)
        self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F12_03_missing_or_empty_choices_handled_gracefully(self) -> None:
        for body in ({"id": "x", "choices": []}, {"id": "x"}):
            transport = FakeLLMTransport(responses=[(200, body)])
            client = _build_llm_client(transport=transport)
            res = client.analyze_and_extract("Explain gravity")
            self.assertFalse(res.ok)
            self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F12_04_choice_message_content_none_handled_gracefully(self) -> None:
        body = {
            "id": "chatcmpl-none",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": None},
                    "finish_reason": "stop",
                }
            ],
        }
        transport = FakeLLMTransport(responses=[(200, body)])
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("Tell me a fact")
        self.assertFalse(res.ok)
        self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F12_05_stdlib_timeout_error_handled_gracefully(self) -> None:
        transport = FakeLLMTransport(responses=[TimeoutError("Socket read timed out")])
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("Summarize today's notes")
        self.assertFalse(res.ok)
        self.assertTrue(bool((res.error or "").strip()))


class TestLLMExtractionE2E(unittest.TestCase):
    """F13: NLU & Structured Extraction (`analyze_and_extract`) — Tiers 1 & 2."""

    def test_T1_F13_01_extracts_email_intent_params_and_values(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "email",
                "parameters": {
                    "to": DUMMY_RECIPIENT_EMAIL,
                    "subject": "Project Update",
                    "body": "Milestone 3 is ready.",
                },
                "extracted_values": {
                    "recipient": DUMMY_RECIPIENT_EMAIL,
                    "subject": "Project Update",
                },
                "answer": "Sending email to recipient.",
                "missing_fields": [],
            }
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract(
            f"Email {DUMMY_RECIPIENT_EMAIL} about Project Update saying Milestone 3 is ready."
        )
        self.assertTrue(res.ok)
        self.assertIsNotNone(res.extraction)
        self.assertEqual(res.extraction.intent, "email")
        self.assertEqual(res.extraction.parameters.get("to"), DUMMY_RECIPIENT_EMAIL)
        self.assertEqual(res.extraction.parameters.get("subject"), "Project Update")
        self.assertEqual(
            res.extraction.extracted_values.get("recipient"), DUMMY_RECIPIENT_EMAIL
        )

    def test_T1_F13_02_extracts_whatsapp_intent_and_params(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "whatsapp",
                "parameters": {"phone": DUMMY_PHONE, "message": "Be there at 5 PM"},
                "extracted_values": {"phone": DUMMY_PHONE, "message": "Be there at 5 PM"},
                "answer": "Preparing WhatsApp message.",
                "missing_fields": [],
            }
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract(
            f"Send a WhatsApp message to {DUMMY_PHONE}: Be there at 5 PM"
        )
        self.assertTrue(res.ok)
        self.assertEqual(res.extraction.intent, "whatsapp")
        self.assertEqual(res.extraction.parameters.get("phone"), DUMMY_PHONE)
        self.assertEqual(res.extraction.parameters.get("message"), "Be there at 5 PM")

    def test_T1_F13_03_general_qa_populates_answer_and_extracted_values(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "chat",
                "parameters": {},
                "extracted_values": {"capital": "Paris", "country": "France"},
                "answer": "The capital of France is Paris.",
                "missing_fields": [],
            }
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("What is the capital of France?")
        self.assertTrue(res.ok)
        self.assertIn("Paris", res.extraction.answer)
        self.assertEqual(res.extraction.extracted_values.get("capital"), "Paris")

    def test_T1_F13_04_strips_json_markdown_fences(self) -> None:
        fenced = (
            "```json\n"
            + json.dumps(
                {
                    "intent": "wikipedia",
                    "parameters": {"query": "Marie Curie"},
                    "extracted_values": {"topic": "Marie Curie"},
                    "answer": "Looking up Marie Curie.",
                    "missing_fields": [],
                }
            )
            + "\n```"
        )
        transport = FakeLLMTransport(
            responses=[(200, FakeLLMTransport.make_openai_text_response(fenced))]
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("Tell me about Marie Curie on Wikipedia")
        self.assertTrue(res.ok)
        self.assertEqual(res.extraction.intent, "wikipedia")
        self.assertEqual(res.extraction.parameters.get("query"), "Marie Curie")

    def test_T1_F13_05_populates_missing_fields(self) -> None:
        transport = FakeLLMTransport()
        transport.enqueue_extraction(
            {
                "intent": "whatsapp",
                "parameters": {"phone": DUMMY_PHONE},
                "extracted_values": {"phone": DUMMY_PHONE},
                "answer": "What message should I send?",
                "missing_fields": ["message"],
            }
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract(f"Send a WhatsApp message to {DUMMY_PHONE}")
        self.assertTrue(res.ok)
        self.assertEqual(res.extraction.missing_fields, ["message"])

    def test_T2_F13_01_malformed_truncated_json_does_not_raise_json_decode_error(self) -> None:
        LLMResult = require_attr("jarvis.models", "LLMResult")
        truncated = '{"intent": "email", "parameters": {"to": "alice@example.com'
        transport = FakeLLMTransport(
            responses=[(200, FakeLLMTransport.make_openai_text_response(truncated))]
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("Email alice")
        self.assertIsInstance(res, LLMResult)
        if res.ok:
            self.assertIsNotNone(res.extraction)
            self.assertTrue(
                bool((res.extraction.answer or "").strip())
                or bool((res.extraction.raw_text or "").strip())
            )
        else:
            self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F13_02_plain_prose_fallback_returns_answer_cleanly(self) -> None:
        prose = "Python was created by Guido van Rossum and first released in 1991."
        transport = FakeLLMTransport(
            responses=[(200, FakeLLMTransport.make_openai_text_response(prose))]
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("Who created Python?")
        self.assertTrue(res.ok)
        self.assertIsNotNone(res.extraction)
        self.assertIn("Guido van Rossum", res.extraction.answer)
        self.assertIsInstance(res.extraction.parameters, dict)
        self.assertEqual(res.extraction.parameters, {})
        self.assertEqual(res.extraction.missing_fields, [])

    def test_T2_F13_03_generic_code_fence_without_json_tag_parsed(self) -> None:
        fenced = (
            "```\n"
            + json.dumps(
                {
                    "intent": "google_search",
                    "parameters": {"query": "Python 3.9 release notes"},
                    "extracted_values": {"query": "Python 3.9 release notes"},
                    "answer": "Searching Google.",
                    "missing_fields": [],
                }
            )
            + "\n```"
        )
        transport = FakeLLMTransport(
            responses=[(200, FakeLLMTransport.make_openai_text_response(fenced))]
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("Search Google for Python 3.9 release notes")
        self.assertTrue(res.ok)
        self.assertEqual(res.extraction.intent, "google_search")
        self.assertEqual(
            res.extraction.parameters.get("query"), "Python 3.9 release notes"
        )

    def test_T2_F13_04_partial_json_missing_optional_keys_defaults_cleanly(self) -> None:
        partial = json.dumps({"intent": "time", "answer": "Fetching current time."})
        transport = FakeLLMTransport(
            responses=[(200, FakeLLMTransport.make_openai_text_response(partial))]
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("What time is it?")
        self.assertTrue(res.ok)
        self.assertEqual(res.extraction.intent, "time")
        self.assertIsInstance(res.extraction.parameters, dict)
        self.assertIsInstance(res.extraction.extracted_values, dict)
        self.assertIsInstance(res.extraction.missing_fields, list)

    def test_T2_F13_05_wrong_json_root_type_list_no_attribute_error(self) -> None:
        LLMResult = require_attr("jarvis.models", "LLMResult")
        transport = FakeLLMTransport(
            responses=[(200, FakeLLMTransport.make_openai_text_response("[1, 2, 3]"))]
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("List three numbers")
        self.assertIsInstance(res, LLMResult)
        if res.ok:
            self.assertIsNotNone(res.extraction)
        else:
            self.assertTrue(bool((res.error or "").strip()))


class TestLLMErrorHandlingE2E(unittest.TestCase):
    """F14: Graceful LLM Error Handling — Tiers 1 & 2."""

    def test_T1_F14_01_missing_api_key_fails_before_transport(self) -> None:
        transport = FakeLLMTransport()
        client = _build_llm_client(
            env_values={"JARVIS_LLM_API_KEY": ""},
            transport=transport,
        )
        res = client.analyze_and_extract("Hello Jarvis")
        self.assertFalse(res.ok)
        self.assertEqual(len(transport.requests), 0)
        self.assertTrue(bool((res.error or "").strip()))

    def test_T1_F14_02_http_401_unauthorized_handled_without_leaking_key(self) -> None:
        transport = FakeLLMTransport(
            responses=[(401, {"error": {"message": "Incorrect API key provided"}})]
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("Hello")
        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, 401)
        self.assertTrue(bool((res.error or "").strip()))
        self.assertNotIn(DUMMY_API_KEY, res.error or "")

    def test_T1_F14_03_http_429_rate_limit_handled(self) -> None:
        transport = FakeLLMTransport(
            responses=[(429, {"error": {"message": "Rate limit exceeded"}})]
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("Summarize news")
        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, 429)
        self.assertTrue(bool((res.error or "").strip()))

    def test_T1_F14_04_requests_timeout_handled(self) -> None:
        transport = FakeLLMTransport(
            responses=[requests.Timeout("Connection timed out")]
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("What is the weather?")
        self.assertFalse(res.ok)
        self.assertTrue(bool((res.error or "").strip()))

    def test_T1_F14_05_requests_connection_error_handled(self) -> None:
        transport = FakeLLMTransport(
            responses=[requests.ConnectionError("DNS resolution failed")]
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("Tell me a joke")
        self.assertFalse(res.ok)
        self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F14_01_http_403_forbidden_handled(self) -> None:
        transport = FakeLLMTransport(
            responses=[(403, {"error": {"message": "Access forbidden"}})]
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("Hello")
        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, 403)
        self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F14_02_http_500_and_503_server_errors_handled(self) -> None:
        for code in (500, 503):
            transport = FakeLLMTransport(
                responses=[(code, {"error": {"message": f"Server error {code}"}})]
            )
            client = _build_llm_client(transport=transport)
            res = client.analyze_and_extract("Hello")
            self.assertFalse(res.ok)
            self.assertEqual(res.status_code, code)
            self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F14_03_http_502_nonstandard_empty_error_dict_handled(self) -> None:
        transport = FakeLLMTransport(responses=[(502, {})])
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("Hello")
        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, 502)
        self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F14_04_generic_requests_exception_handled(self) -> None:
        transport = FakeLLMTransport(
            responses=[requests.RequestException("Unexpected HTTP layer error")]
        )
        client = _build_llm_client(transport=transport)
        res = client.analyze_and_extract("Hello")
        self.assertFalse(res.ok)
        self.assertTrue(bool((res.error or "").strip()))

    def test_T2_F14_05_whitespace_only_api_key_treated_as_missing(self) -> None:
        transport = FakeLLMTransport()
        client = _build_llm_client(
            env_values={"JARVIS_LLM_API_KEY": "   \t  "},
            transport=transport,
        )
        res = client.analyze_and_extract("Hello")
        self.assertFalse(res.ok)
        self.assertEqual(len(transport.requests), 0)
        self.assertTrue(bool((res.error or "").strip()))
