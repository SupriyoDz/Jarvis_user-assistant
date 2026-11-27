"""Opaque-box E2E tests for F1 (External Config), F2 (Secret Hygiene), and F3 (Models).

Covers Tiers 1 & 2:
- T1-F01-01..06, T2-F01-01..05 (Config loading, precedence, masking, saving, edge cases)
- T1-F02-01..05, T2-F02-01..05 (Static secret/PII scans, .env.example, .gitignore, log safety)
- T1-F03-01..05, T2-F03-01..05 (AssistantState, dataclasses, JSON serialization, isolation)
"""

from __future__ import annotations

import contextlib
from dataclasses import asdict
from enum import Enum
import io
import json
from pathlib import Path
import re
import tempfile
from typing import Any, Dict, List
import unittest

from tests_e2e.helpers import (
    DUMMY_API_KEY,
    DUMMY_EMAIL,
    DUMMY_RECIPIENT_EMAIL,
    DUMMY_SMTP_PASSWORD,
    FakeSMTPFactory,
    PROJECT_ROOT,
    build_test_config,
    clean_env_vars,
    require_attr,
    require_module,
    write_temp_env,
)


def _build_api_key_regex() -> re.Pattern[str]:
    prefix = "s" + "k-"
    legacy_marker = "T3" + "BlbkFJ"
    return re.compile(
        r"(?:\b" + prefix + r"(?:proj-)?[A-Za-z0-9_-]{20,}\b|" + legacy_marker + r")"
    )


def _build_personal_email_regex() -> re.Pattern[str]:
    return re.compile(
        r"[A-Za-z0-9._%+-]+@(?:gmail|yahoo|hotmail|outlook)\.com\b",
        re.IGNORECASE,
    )


def _build_phone_regex() -> re.Pattern[str]:
    return re.compile(r"\+91\d{10}\b")


def _build_smtp_login_literal_regex() -> re.Pattern[str]:
    return re.compile(
        r"""server\.login\(\s*['"][^'"]+['"]\s*,\s*['"][^'"]+['"]\s*\)"""
    )


def _iter_production_python_files() -> List[Path]:
    excluded_dirs = {
        "env",
        ".git",
        ".idea",
        "__pycache__",
        "tests",
        "tests_e2e",
        ".pytest_cache",
        "node_modules",
    }
    py_files: List[Path] = []
    for path in PROJECT_ROOT.rglob("*.py"):
        rel_parts = path.relative_to(PROJECT_ROOT).parts
        if any(part in excluded_dirs for part in rel_parts[:-1]):
            continue
        py_files.append(path)
    return sorted(py_files)


class TestConfigLoadingE2E(unittest.TestCase):
    """F1: External Config & Secrets Loading (Tiers 1 & 2)."""

    def test_T1_F01_01_defaults_without_env_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(tmp_dir=Path(tmp))
        self.assertEqual(cfg.llm_base_url, "https://api.openai.com/v1")
        self.assertEqual(cfg.llm_model, "gpt-4o-mini")
        self.assertEqual(cfg.default_country_code, "+91")
        self.assertFalse(cfg.has_llm_key())
        self.assertFalse(cfg.has_smtp_credentials())
        self.assertEqual(cfg.contacts, {})
        self.assertIsInstance(cfg.voice_enabled, bool)
        self.assertGreater(float(cfg.llm_timeout), 0.0)
        self.assertIsInstance(cfg.smtp_port, int)
        self.assertGreater(cfg.smtp_port, 0)

    def test_T1_F01_02_load_full_env_file(self) -> None:
        env_values = {
            "JARVIS_LLM_API_KEY": DUMMY_API_KEY,
            "JARVIS_LLM_BASE_URL": "https://api.example.com/v1",
            "JARVIS_LLM_MODEL": "gpt-4o",
            "JARVIS_LLM_TIMEOUT": "25",
            "JARVIS_SMTP_HOST": "smtp.example.com",
            "JARVIS_SMTP_PORT": "587",
            "JARVIS_SMTP_USER": DUMMY_EMAIL,
            "JARVIS_SMTP_PASSWORD": DUMMY_SMTP_PASSWORD,
            "JARVIS_DEFAULT_EMAIL_TO": DUMMY_RECIPIENT_EMAIL,
            "JARVIS_DEFAULT_COUNTRY_CODE": "+1",
            "JARVIS_CONTACTS_JSON": json.dumps({"alice": DUMMY_RECIPIENT_EMAIL}),
            "JARVIS_USER_NAME": "Alex",
            "JARVIS_BOT_NAME": "JarvisPro",
            "JARVIS_VOICE_ENABLED": "false",
        }
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(tmp_dir=Path(tmp), env_values=env_values)

        self.assertTrue(cfg.has_llm_key())
        self.assertEqual(cfg.llm_api_key, DUMMY_API_KEY)
        self.assertEqual(cfg.llm_base_url, "https://api.example.com/v1")
        self.assertEqual(cfg.llm_model, "gpt-4o")
        self.assertEqual(float(cfg.llm_timeout), 25.0)
        self.assertTrue(cfg.has_smtp_credentials())
        self.assertEqual(cfg.smtp_host, "smtp.example.com")
        self.assertEqual(cfg.smtp_port, 587)
        self.assertEqual(cfg.smtp_user, DUMMY_EMAIL)
        self.assertEqual(cfg.smtp_password, DUMMY_SMTP_PASSWORD)
        self.assertEqual(cfg.default_email_to, DUMMY_RECIPIENT_EMAIL)
        self.assertEqual(cfg.default_country_code, "+1")
        self.assertEqual(cfg.contacts, {"alice": DUMMY_RECIPIENT_EMAIL})
        self.assertEqual(cfg.user_name, "Alex")
        self.assertEqual(cfg.bot_name, "JarvisPro")
        self.assertFalse(cfg.voice_enabled)

    def test_T1_F01_03_precedence_overrides_gt_env_gt_dotenv_gt_defaults(self) -> None:
        env_values = {
            "JARVIS_LLM_MODEL": "model-from-dotenv",
            "JARVIS_USER_NAME": "DotEnvUser",
            "JARVIS_BOT_NAME": "DotEnvBot",
        }
        os_env = {
            "JARVIS_LLM_MODEL": "model-from-os-env",
            "JARVIS_USER_NAME": "EnvUser",
        }
        overrides = {
            "JARVIS_LLM_MODEL": "model-from-override",
        }
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(
                tmp_dir=Path(tmp),
                env_values=env_values,
                env_vars=os_env,
                overrides=overrides,
            )

        self.assertEqual(cfg.llm_model, "model-from-override")
        self.assertEqual(cfg.user_name, "EnvUser")
        self.assertEqual(cfg.bot_name, "DotEnvBot")
        self.assertEqual(cfg.default_country_code, "+91")

    def test_T1_F01_04_openai_api_key_fallback_and_jarvis_priority(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_fallback = build_test_config(
                tmp_dir=Path(tmp),
                env_vars={"OPENAI_API_KEY": "dummy-openai-fallback-key"},
            )
            cfg_priority = build_test_config(
                tmp_dir=Path(tmp),
                env_vars={
                    "OPENAI_API_KEY": "dummy-openai-fallback-key",
                    "JARVIS_LLM_API_KEY": "dummy-jarvis-primary-key",
                },
            )

        self.assertTrue(cfg_fallback.has_llm_key())
        self.assertEqual(cfg_fallback.llm_api_key, "dummy-openai-fallback-key")
        self.assertEqual(cfg_priority.llm_api_key, "dummy-jarvis-primary-key")

    def test_T1_F01_05_masked_summary_hides_secrets(self) -> None:
        secret_key = "dummy-secret-llm-key-987654"
        secret_pwd = "dummy-secret-smtp-pwd-12345"
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(
                tmp_dir=Path(tmp),
                env_values={
                    "JARVIS_LLM_API_KEY": secret_key,
                    "JARVIS_SMTP_HOST": "smtp.example.com",
                    "JARVIS_SMTP_USER": DUMMY_EMAIL,
                    "JARVIS_SMTP_PASSWORD": secret_pwd,
                    "JARVIS_LLM_MODEL": "gpt-4o-mini",
                },
            )
        summary = cfg.masked_summary()
        self.assertIsInstance(summary, dict)
        serialized = json.dumps(summary)
        self.assertNotIn(secret_key, serialized)
        self.assertNotIn(secret_pwd, serialized)
        self.assertIn("llm_api_key", summary)
        self.assertIn("smtp_password", summary)
        self.assertEqual(summary.get("llm_model"), "gpt-4o-mini")

    def test_T1_F01_06_save_env_config_persists_and_preserves_keys(self) -> None:
        load_config = require_attr("jarvis.config", "load_config")
        save_env_config = require_attr("jarvis.config", "save_env_config")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env_path = write_temp_env(
                tmp_path,
                {
                    "JARVIS_USER_NAME": "Alice",
                    "JARVIS_BOT_NAME": "Jarvis",
                },
            )
            with clean_env_vars():
                returned_path = save_env_config(
                    {
                        "JARVIS_LLM_MODEL": "gpt-4o",
                        "JARVIS_USER_NAME": "Bob",
                        "JARVIS_LLM_API_KEY": DUMMY_API_KEY,
                    },
                    env_path=env_path,
                )
                reloaded = load_config(env_path=env_path)

        self.assertEqual(Path(returned_path).resolve(), env_path.resolve())
        self.assertEqual(reloaded.llm_model, "gpt-4o")
        self.assertEqual(reloaded.user_name, "Bob")
        self.assertEqual(reloaded.bot_name, "Jarvis")
        self.assertEqual(reloaded.llm_api_key, DUMMY_API_KEY)

    def test_T2_F01_01_whitespace_api_key_treated_as_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(
                tmp_dir=Path(tmp),
                env_values={"JARVIS_LLM_API_KEY": "   \t  "},
            )
        self.assertFalse(cfg.has_llm_key())
        self.assertEqual(cfg.llm_api_key.strip(), "")

    def test_T2_F01_02_quoted_dotenv_values_and_comments_parsed(self) -> None:
        load_config = require_attr("jarvis.config", "load_config")
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text(
                "\n".join(
                    [
                        "# Configuration comment",
                        "",
                        'JARVIS_USER_NAME="Quoted User"',
                        "JARVIS_BOT_NAME='SingleQuotedBot'",
                        'JARVIS_LLM_API_KEY="dummy-quoted-key"',
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            with clean_env_vars():
                cfg = load_config(env_path=env_path)

        self.assertEqual(cfg.user_name, "Quoted User")
        self.assertEqual(cfg.bot_name, "SingleQuotedBot")
        self.assertEqual(cfg.llm_api_key, "dummy-quoted-key")

    def test_T2_F01_03_malformed_contacts_json_handled_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(
                tmp_dir=Path(tmp),
                env_values={"JARVIS_CONTACTS_JSON": "{not-valid-json"},
            )
        self.assertIsInstance(cfg.contacts, dict)
        self.assertEqual(cfg.contacts, {})

    def test_T2_F01_04_non_numeric_port_and_timeout_fallback_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(
                tmp_dir=Path(tmp),
                env_values={
                    "JARVIS_SMTP_PORT": "not-a-port",
                    "JARVIS_LLM_TIMEOUT": "invalid-float",
                },
            )
        self.assertIsInstance(cfg.smtp_port, int)
        self.assertGreater(cfg.smtp_port, 0)
        self.assertIsInstance(cfg.llm_timeout, float)
        self.assertGreater(cfg.llm_timeout, 0.0)

    def test_T2_F01_05_partial_smtp_credentials_report_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_no_pwd = build_test_config(
                tmp_dir=Path(tmp),
                env_values={
                    "JARVIS_SMTP_HOST": "smtp.example.com",
                    "JARVIS_SMTP_USER": DUMMY_EMAIL,
                    "JARVIS_SMTP_PASSWORD": "",
                },
            )
            cfg_no_user = build_test_config(
                tmp_dir=Path(tmp),
                env_values={
                    "JARVIS_SMTP_HOST": "smtp.example.com",
                    "JARVIS_SMTP_USER": "",
                    "JARVIS_SMTP_PASSWORD": DUMMY_SMTP_PASSWORD,
                },
            )
            cfg_no_host = build_test_config(
                tmp_dir=Path(tmp),
                env_values={
                    "JARVIS_SMTP_HOST": "",
                    "JARVIS_SMTP_USER": DUMMY_EMAIL,
                    "JARVIS_SMTP_PASSWORD": DUMMY_SMTP_PASSWORD,
                },
            )
        self.assertFalse(cfg_no_pwd.has_smtp_credentials())
        self.assertFalse(cfg_no_user.has_smtp_credentials())
        if not cfg_no_host.smtp_host.strip():
            self.assertFalse(cfg_no_host.has_smtp_credentials())


class TestSecurityAndHygieneE2E(unittest.TestCase):
    """F2: Scrub Hardcoded Secrets & PII (Tiers 1 & 2)."""

    def test_T1_F02_01_no_api_key_literals_in_source_tree(self) -> None:
        require_module("jarvis.config")
        api_key_re = _build_api_key_regex()
        findings: List[str] = []

        for py_file in _iter_production_python_files():
            content = py_file.read_text(encoding="utf-8", errors="ignore")
            for match in api_key_re.finditer(content):
                findings.append(f"{py_file.relative_to(PROJECT_ROOT)}: {match.group(0)[:8]}...")

        root_dotenv = PROJECT_ROOT / ".env"
        if root_dotenv.is_file():
            env_content = root_dotenv.read_text(encoding="utf-8", errors="ignore")
            if api_key_re.search(env_content):
                findings.append(".env contains API key literal")

        self.assertEqual(findings, [], f"API key literals found: {findings}")

    def test_T1_F02_02_no_hardcoded_smtp_passwords_emails_or_phones_in_source(self) -> None:
        require_module("jarvis.config")
        login_re = _build_smtp_login_literal_regex()
        email_re = _build_personal_email_regex()
        phone_re = _build_phone_regex()
        findings: List[str] = []

        for py_file in _iter_production_python_files():
            rel = str(py_file.relative_to(PROJECT_ROOT))
            content = py_file.read_text(encoding="utf-8", errors="ignore")
            if login_re.search(content):
                findings.append(f"{rel}: hardcoded server.login literal")
            if email_re.search(content):
                findings.append(f"{rel}: hardcoded personal email literal")
            if phone_re.search(content):
                findings.append(f"{rel}: hardcoded +91 phone literal")

        self.assertEqual(findings, [], f"Hardcoded credentials/PII found: {findings}")

    def test_T1_F02_03_legacy_secret_and_pii_files_scrubbed_or_absent(self) -> None:
        require_module("jarvis.config")
        api_key_re = _build_api_key_regex()
        email_re = _build_personal_email_regex()
        phone_re = _build_phone_regex()
        findings: List[str] = []

        apikey_file = PROJECT_ROOT / "apikey.py"
        if apikey_file.is_file():
            content = apikey_file.read_text(encoding="utf-8", errors="ignore")
            if api_key_re.search(content) or re.search(
                r"""api_data\s*=\s*['"][^'"]{8,}['"]""", content
            ):
                findings.append("apikey.py still contains API key data")

        whatkit_db = PROJECT_ROOT / "PyWhatKit_DB.txt"
        if whatkit_db.is_file():
            content = whatkit_db.read_text(encoding="utf-8", errors="ignore")
            if phone_re.search(content) or "Phone Number:" in content:
                findings.append("PyWhatKit_DB.txt still contains WhatsApp phone logs")

        env_dotenv = PROJECT_ROOT / "env" / ".env"
        if env_dotenv.is_file():
            content = env_dotenv.read_text(encoding="utf-8", errors="ignore")
            if api_key_re.search(content) or email_re.search(content) or phone_re.search(content):
                findings.append("env/.env still contains secrets or PII")
            for raw_line in content.splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                cleaned_val = val.strip().strip('"').strip("'").lower()
                if key.strip().upper() in {"USER", "BOTNAME"} and cleaned_val not in {
                    "",
                    "user",
                    "jarvis",
                    "assistant",
                    "your_name",
                    "placeholder",
                }:
                    findings.append(f"env/.env still has non-placeholder {key.strip()} entry")

        self.assertEqual(findings, [], f"Unscrubbed legacy files: {findings}")

    def test_T1_F02_04_env_example_exists_and_contains_no_real_secrets(self) -> None:
        require_module("jarvis.config")
        env_example = PROJECT_ROOT / ".env.example"
        self.assertTrue(env_example.is_file(), ".env.example is missing")
        content = env_example.read_text(encoding="utf-8")

        for expected_key in (
            "JARVIS_LLM_API_KEY",
            "JARVIS_LLM_BASE_URL",
            "JARVIS_LLM_MODEL",
            "JARVIS_SMTP_HOST",
            "JARVIS_SMTP_PASSWORD",
        ):
            self.assertIn(expected_key, content)

        self.assertIsNone(_build_api_key_regex().search(content))
        self.assertIsNone(_build_personal_email_regex().search(content))
        self.assertIsNone(_build_phone_regex().search(content))

    def test_T1_F02_05_gitignore_covers_sensitive_and_generated_files(self) -> None:
        require_module("jarvis.config")
        gitignore = PROJECT_ROOT / ".gitignore"
        self.assertTrue(gitignore.is_file(), ".gitignore is missing")
        entries = {
            line.strip()
            for line in gitignore.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        self.assertIn(".env", entries)
        self.assertTrue(
            "__pycache__/" in entries or "__pycache__" in entries,
            ".gitignore must ignore __pycache__",
        )
        self.assertIn("PyWhatKit_DB.txt", entries)
        self.assertIn("*.log", entries)

    def test_T2_F02_01_masked_summary_handles_empty_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(
                tmp_dir=Path(tmp),
                env_values={
                    "JARVIS_LLM_API_KEY": "",
                    "JARVIS_SMTP_PASSWORD": "",
                },
            )
        summary = cfg.masked_summary()
        self.assertIsInstance(summary, dict)
        self.assertIn("llm_api_key", summary)
        self.assertIn("smtp_password", summary)

    def test_T2_F02_02_masked_summary_never_leaks_short_1_to_3_char_secrets(self) -> None:
        for short_secret in ("a", "ab", "abc"):
            with tempfile.TemporaryDirectory() as tmp:
                cfg = build_test_config(
                    tmp_dir=Path(tmp),
                    env_values={
                        "JARVIS_LLM_API_KEY": short_secret,
                        "JARVIS_SMTP_PASSWORD": short_secret,
                    },
                )
            summary = cfg.masked_summary()
            self.assertNotIn(short_secret, str(summary["llm_api_key"]))
            self.assertNotIn(short_secret, str(summary["smtp_password"]))

    def test_T2_F02_03_e2e_test_suite_contains_zero_real_secret_literals(self) -> None:
        api_key_re = _build_api_key_regex()
        personal_email_re = _build_personal_email_regex()
        tests_e2e_dir = PROJECT_ROOT / "tests_e2e"
        findings: List[str] = []

        for py_file in sorted(tests_e2e_dir.glob("*.py")):
            content = py_file.read_text(encoding="utf-8")
            if api_key_re.search(content):
                findings.append(f"{py_file.name}: API key pattern matched")
            if personal_email_re.search(content):
                findings.append(f"{py_file.name}: personal email pattern matched")

        self.assertEqual(findings, [], f"Secret literals found in tests_e2e: {findings}")

    def test_T2_F02_04_save_env_config_does_not_print_secrets_to_stdio(self) -> None:
        save_env_config = require_attr("jarvis.config", "save_env_config")
        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()

        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
                save_env_config(
                    {
                        "JARVIS_LLM_API_KEY": DUMMY_API_KEY,
                        "JARVIS_SMTP_PASSWORD": DUMMY_SMTP_PASSWORD,
                    },
                    env_path=env_path,
                )

        combined_output = stdout_buf.getvalue() + stderr_buf.getvalue()
        self.assertNotIn(DUMMY_API_KEY, combined_output)
        self.assertNotIn(DUMMY_SMTP_PASSWORD, combined_output)

    def test_T2_F02_05_smtp_error_does_not_echo_password(self) -> None:
        ActionRegistry = require_attr("jarvis.actions", "ActionRegistry")
        with tempfile.TemporaryDirectory() as tmp:
            cfg = build_test_config(
                tmp_dir=Path(tmp),
                env_values={
                    "JARVIS_SMTP_HOST": "smtp.example.com",
                    "JARVIS_SMTP_PORT": "587",
                    "JARVIS_SMTP_USER": DUMMY_EMAIL,
                    "JARVIS_SMTP_PASSWORD": DUMMY_SMTP_PASSWORD,
                },
            )
        smtp_factory = FakeSMTPFactory()
        smtp_factory.connection.raise_on_login = RuntimeError(
            f"535 Authentication failed for password {DUMMY_SMTP_PASSWORD}"
        )
        registry = ActionRegistry(config=cfg, smtp_factory=smtp_factory)
        result = registry.execute(
            "email",
            {"to": DUMMY_RECIPIENT_EMAIL, "subject": "Hello", "body": "Test body"},
        )

        self.assertFalse(result.ok)
        self.assertNotIn(DUMMY_SMTP_PASSWORD, result.message or "")
        self.assertNotIn(DUMMY_SMTP_PASSWORD, result.error or "")


class TestDomainModelsE2E(unittest.TestCase):
    """F3: Shared Domain Models & States (Tiers 1 & 2)."""

    def test_T1_F03_01_assistant_state_enum_values(self) -> None:
        AssistantState = require_attr("jarvis.models", "AssistantState")
        self.assertTrue(issubclass(AssistantState, Enum))
        self.assertTrue(issubclass(AssistantState, str))
        names = [member.name for member in AssistantState]
        self.assertEqual(
            names,
            ["IDLE", "LISTENING", "PROCESSING", "SPEAKING", "ERROR"],
        )

    def test_T1_F03_02_action_result_contract(self) -> None:
        ActionResult = require_attr("jarvis.models", "ActionResult")
        ok_res = ActionResult(
            ok=True,
            action="time",
            message="The current time is 09:30:00",
            data={"time": "09:30:00"},
        )
        self.assertTrue(ok_res.ok)
        self.assertEqual(ok_res.action, "time")
        self.assertEqual(ok_res.data, {"time": "09:30:00"})
        self.assertIsNone(ok_res.error)

    def test_T1_F03_03_llm_extraction_and_llm_result_contract(self) -> None:
        LLMExtraction = require_attr("jarvis.models", "LLMExtraction")
        LLMResult = require_attr("jarvis.models", "LLMResult")
        extraction = LLMExtraction(
            intent="wikipedia",
            parameters={"query": "Ada Lovelace"},
            extracted_values={"topic": "Ada Lovelace"},
            answer="Looking up Ada Lovelace.",
            missing_fields=[],
        )
        self.assertEqual(extraction.raw_text, "")
        llm_res = LLMResult(ok=True, extraction=extraction, status_code=200)
        self.assertTrue(llm_res.ok)
        self.assertIs(llm_res.extraction, extraction)
        self.assertIsNone(llm_res.error)
        self.assertEqual(llm_res.status_code, 200)

    def test_T1_F03_04_voice_result_contract(self) -> None:
        VoiceResult = require_attr("jarvis.models", "VoiceResult")
        vr = VoiceResult(ok=True, text="open youtube")
        self.assertTrue(vr.ok)
        self.assertEqual(vr.text, "open youtube")
        self.assertIsNone(vr.error)

    def test_T1_F03_05_assistant_response_contract(self) -> None:
        AssistantState = require_attr("jarvis.models", "AssistantState")
        AssistantResponse = require_attr("jarvis.models", "AssistantResponse")
        resp = AssistantResponse(
            ok=True,
            state=AssistantState.IDLE,
            reply="Done",
            action="time",
            data={"time": "09:30:00"},
            extracted_values={"requested": "time"},
        )
        self.assertTrue(resp.ok)
        self.assertEqual(resp.state, AssistantState.IDLE)
        self.assertIsNone(resp.error)
        self.assertFalse(resp.used_llm)

    def test_T2_F03_01_invalid_assistant_state_raises_value_error(self) -> None:
        AssistantState = require_attr("jarvis.models", "AssistantState")
        with self.assertRaises(ValueError):
            AssistantState("UNKNOWN")

    def test_T2_F03_02_models_are_json_serializable_via_asdict(self) -> None:
        AssistantState = require_attr("jarvis.models", "AssistantState")
        ActionResult = require_attr("jarvis.models", "ActionResult")
        LLMExtraction = require_attr("jarvis.models", "LLMExtraction")
        LLMResult = require_attr("jarvis.models", "LLMResult")
        VoiceResult = require_attr("jarvis.models", "VoiceResult")
        AssistantResponse = require_attr("jarvis.models", "AssistantResponse")

        instances: List[Any] = [
            ActionResult(ok=True, action="time", message="ok", data={"k": "v"}),
            LLMResult(
                ok=True,
                extraction=LLMExtraction(
                    intent="chat",
                    parameters={},
                    extracted_values={"x": 1},
                    answer="hi",
                    missing_fields=[],
                    raw_text="{}",
                ),
                status_code=200,
            ),
            VoiceResult(ok=True, text="hello"),
            AssistantResponse(
                ok=True,
                state=AssistantState.PROCESSING,
                reply="Working",
                action="chat",
                data={},
                extracted_values={"x": 1},
                used_llm=True,
            ),
        ]
        for obj in instances:
            dumped = json.dumps(asdict(obj))
            self.assertIsInstance(dumped, str)
            self.assertGreater(len(dumped), 2)

    def test_T2_F03_03_mutable_defaults_isolated_across_instances(self) -> None:
        ActionResult = require_attr("jarvis.models", "ActionResult")
        LLMExtraction = require_attr("jarvis.models", "LLMExtraction")
        AssistantState = require_attr("jarvis.models", "AssistantState")
        AssistantResponse = require_attr("jarvis.models", "AssistantResponse")

        a1 = ActionResult(ok=True, action="a", message="m", data={})
        a2 = ActionResult(ok=True, action="a", message="m", data={})
        a1.data["mutated"] = True
        self.assertEqual(a2.data, {})

        e1 = LLMExtraction(
            intent="i",
            parameters={},
            extracted_values={},
            answer="",
            missing_fields=[],
        )
        e2 = LLMExtraction(
            intent="i",
            parameters={},
            extracted_values={},
            answer="",
            missing_fields=[],
        )
        e1.parameters["p"] = 1
        e1.extracted_values["v"] = 2
        e1.missing_fields.append("field")
        self.assertEqual(e2.parameters, {})
        self.assertEqual(e2.extracted_values, {})
        self.assertEqual(e2.missing_fields, [])

        r1 = AssistantResponse(
            ok=True,
            state=AssistantState.IDLE,
            reply="",
            action="",
            data={},
            extracted_values={},
        )
        r2 = AssistantResponse(
            ok=True,
            state=AssistantState.IDLE,
            reply="",
            action="",
            data={},
            extracted_values={},
        )
        r1.data["x"] = 1
        r1.extracted_values["y"] = 2
        self.assertEqual(r2.data, {})
        self.assertEqual(r2.extracted_values, {})

    def test_T2_F03_04_empty_strings_and_collections_preserved(self) -> None:
        AssistantState = require_attr("jarvis.models", "AssistantState")
        LLMExtraction = require_attr("jarvis.models", "LLMExtraction")
        AssistantResponse = require_attr("jarvis.models", "AssistantResponse")

        ext = LLMExtraction(
            intent="",
            parameters={},
            extracted_values={},
            answer="",
            missing_fields=[],
            raw_text="",
        )
        self.assertEqual(ext.intent, "")
        self.assertEqual(ext.answer, "")
        self.assertEqual(ext.raw_text, "")
        self.assertEqual(ext.missing_fields, [])

        resp = AssistantResponse(
            ok=True,
            state=AssistantState.IDLE,
            reply="",
            action="",
            data={},
            extracted_values={},
        )
        self.assertEqual(resp.reply, "")
        self.assertEqual(resp.action, "")

    def test_T2_F03_05_voice_result_default_text_is_empty_string_never_none_literal(self) -> None:
        VoiceResult = require_attr("jarvis.models", "VoiceResult")
        vr_default = VoiceResult(ok=False)
        vr_error = VoiceResult(ok=False, error="timeout")
        self.assertEqual(vr_default.text, "")
        self.assertEqual(vr_error.text, "")
        self.assertNotEqual(vr_error.text, "None")
