from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import List
from unittest import mock

import jarvis
from jarvis.config import (
    AppConfig,
    load_config,
    parse_dotenv,
    save_env_config,
)
from jarvis.models import (
    ActionResult,
    AssistantResponse,
    AssistantState,
    LLMExtraction,
    LLMResult,
    VoiceResult,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _build_dummy_api_key(suffix: str = "1234") -> str:
    return "".join(["sk", "-", "demo", "Token", "Value", "0123456789", suffix])


class TestModelsAndPackageInit(unittest.TestCase):
    def test_assistant_state_enum_behavior(self) -> None:
        expected = {
            AssistantState.IDLE: "idle",
            AssistantState.LISTENING: "listening",
            AssistantState.PROCESSING: "processing",
            AssistantState.SPEAKING: "speaking",
            AssistantState.ERROR: "error",
        }
        for state, value in expected.items():
            self.assertIsInstance(state, str)
            self.assertEqual(state, value)
            self.assertEqual(state.value, value)
            self.assertEqual(str(state), value)
            self.assertEqual(json.loads(json.dumps({"state": state}))["state"], value)

    def test_models_instantiation_and_independent_defaults(self) -> None:
        r1 = ActionResult(ok=True, action="time", message="12:00")
        r2 = ActionResult(ok=False, action="email", message="failed", error="smtp error")
        self.assertIsNot(r1.data, r2.data)
        r1.data["x"] = 1
        self.assertEqual(r2.data, {})

        e1 = LLMExtraction(intent="greeting")
        e2 = LLMExtraction(intent="time")
        self.assertIsNot(e1.parameters, e2.parameters)
        self.assertIsNot(e1.extracted_values, e2.extracted_values)
        self.assertIsNot(e1.missing_fields, e2.missing_fields)

        llm_res = LLMResult(ok=True, extraction=e1, status_code=200)
        self.assertEqual(llm_res.status_code, 200)

        voice_res = VoiceResult(ok=False, error="mic unavailable")
        self.assertEqual(voice_res.text, "")
        self.assertEqual(voice_res.error, "mic unavailable")

        resp1 = AssistantResponse(
            ok=True,
            state=AssistantState.SPEAKING,
            reply="Hello",
            action="greeting",
            data={"hour": 10},
            extracted_values={"name": "Alice"},
            used_llm=True,
        )
        resp2 = AssistantResponse(ok=False)
        self.assertIsNot(resp1.data, resp2.data)
        self.assertIsNot(resp1.extracted_values, resp2.extracted_values)

        as_dict = resp1.to_dict()
        self.assertEqual(as_dict["state"], "speaking")
        self.assertEqual(type(as_dict["state"]), str)
        self.assertTrue(as_dict["used_llm"])

        str_state_dict = AssistantResponse(ok=True, state="idle").to_dict()  # type: ignore[arg-type]
        self.assertEqual(str_state_dict["state"], "idle")
        self.assertEqual(type(str_state_dict["state"]), str)

    def test_package_import_has_no_heavy_side_effects(self) -> None:
        self.assertIn("AppConfig", jarvis.__all__)
        self.assertIn("AssistantState", jarvis.__all__)
        code = (
            "import sys, jarvis; "
            "forbidden = {'pyttsx3', 'pywhatkit', 'speech_recognition', 'openai', 'decouple'}; "
            "loaded = forbidden.intersection(sys.modules); "
            "assert not loaded, f'Unexpected imports: {loaded}'; "
            "print('OK')"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
        self.assertEqual(proc.stdout.strip(), "OK")


class TestDotenvParser(unittest.TestCase):
    def test_comments_blank_lines_and_export_prefix(self) -> None:
        raw = (
            "\ufeff# Full line comment\r\n"
            "\r\n"
            "  # Indented comment\r\n"
            "export JARVIS_BOT_NAME=Atlas\r\n"
            "export_extra=kept\r\n"
            "NO_EQUALS_LINE\r\n"
            "123INVALID=ignored\r\n"
            "=missing_key\r\n"
            "DUP_KEY=first\r\n"
            "DUP_KEY=second\r\n"
        )
        parsed = parse_dotenv(raw)
        self.assertEqual(parsed["JARVIS_BOT_NAME"], "Atlas")
        self.assertEqual(parsed["export_extra"], "kept")
        self.assertEqual(parsed["DUP_KEY"], "second")
        self.assertNotIn("123INVALID", parsed)
        self.assertNotIn("", parsed)

    def test_quotes_escapes_and_inline_comments(self) -> None:
        sample_phone = "".join(["+91", "98765", "43210"])
        raw = "\n".join(
            [
                'DQ_ESCAPED="line1\\nline2\\t\\"quoted\\"\\\\end" # trailing comment',
                'DQ_WINPATH="C:\\Users\\Demo\\Jarvis"',
                'DQ_UNCLOSED="still_open',
                'DQ_UNCLOSED_ESC="a\\"b',
                f"SQ_JSON='{{\"Alice\": \"{sample_phone}\", \"note\": \"a # b\"}}' # comment",
                "SQ_LITERAL='literal\\nnewline'",
                "SQ_UNCLOSED='open_single",
                "UNQUOTED_COMMENT=587 # tls port",
                "UNQUOTED_HASH_TOKEN=pass#123",
                "EMPTY_VAL=",
            ]
        )
        parsed = parse_dotenv(raw)
        self.assertEqual(parsed["DQ_ESCAPED"], 'line1\nline2\t"quoted"\\end')
        self.assertEqual(parsed["DQ_WINPATH"], r"C:\Users\Demo\Jarvis")
        self.assertEqual(parsed["DQ_UNCLOSED"], "still_open")
        self.assertEqual(parsed["DQ_UNCLOSED_ESC"], 'a"b')
        self.assertEqual(parsed["SQ_JSON"], f'{{"Alice": "{sample_phone}", "note": "a # b"}}')
        self.assertEqual(parsed["SQ_LITERAL"], r"literal\nnewline")
        self.assertEqual(parsed["SQ_UNCLOSED"], "open_single")
        self.assertEqual(parsed["UNQUOTED_COMMENT"], "587")
        self.assertEqual(parsed["UNQUOTED_HASH_TOKEN"], "pass#123")
        self.assertEqual(parsed["EMPTY_VAL"], "")

    def test_missing_env_file_returns_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing = Path(tmpdir) / "does_not_exist.env"
            with mock.patch.dict(os.environ, {}, clear=True):
                cfg = load_config(env_path=missing)
        self.assertEqual(cfg.user_name, "User")
        self.assertEqual(cfg.bot_name, "Jarvis")
        self.assertEqual(cfg.llm_api_key, "")
        self.assertEqual(cfg.llm_base_url, "https://api.openai.com/v1")
        self.assertEqual(cfg.llm_model, "gpt-4o-mini")
        self.assertEqual(cfg.llm_timeout, 30.0)
        self.assertEqual(cfg.smtp_host, "smtp.gmail.com")
        self.assertEqual(cfg.smtp_port, 587)
        self.assertEqual(cfg.default_country_code, "+91")
        self.assertEqual(cfg.contacts, {})
        self.assertTrue(cfg.voice_enabled)
        self.assertEqual(cfg.stt_timeout, 5.0)
        self.assertEqual(cfg.stt_phrase_limit, 8.0)

    def test_non_utf8_env_files_load_gracefully(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cp1252_env = Path(tmpdir) / "cp1252.env"
            cp1252_env.write_bytes(b"JARVIS_USER_NAME=Jos\xe9\nJARVIS_BOT_NAME=Atlas\n")

            latin1_env = Path(tmpdir) / "latin1_undef.env"
            latin1_env.write_bytes(b"JARVIS_USER_NAME=A\x81B\n")

            utf16_le_env = Path(tmpdir) / "utf16le.env"
            utf16_le_env.write_bytes("JARVIS_USER_NAME=René\nJARVIS_BOT_NAME=LEBot\n".encode("utf-16-le"))
            utf16_le_env.write_bytes(b"\xff\xfe" + utf16_le_env.read_bytes())

            utf16_be_env = Path(tmpdir) / "utf16be.env"
            utf16_be_env.write_bytes(b"\xfe\xff" + "JARVIS_USER_NAME=Zoë\n".encode("utf-16-be"))

            with mock.patch.dict(os.environ, {}, clear=True):
                cfg_cp1252 = load_config(env_path=cp1252_env)
                cfg_latin1 = load_config(env_path=latin1_env)
                cfg_utf16le = load_config(env_path=utf16_le_env)
                cfg_utf16be = load_config(env_path=utf16_be_env)

        self.assertEqual(cfg_cp1252.user_name, "José")
        self.assertEqual(cfg_cp1252.bot_name, "Atlas")
        self.assertEqual(cfg_latin1.user_name, "A\x81B")
        self.assertEqual(cfg_utf16le.user_name, "René")
        self.assertEqual(cfg_utf16le.bot_name, "LEBot")
        self.assertEqual(cfg_utf16be.user_name, "Zoë")


class TestLoadConfigPrecedenceAndTypes(unittest.TestCase):
    def test_precedence_overrides_over_environ_over_dotenv_over_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                "\n".join(
                    [
                        "JARVIS_USER_NAME=FromFile",
                        "JARVIS_BOT_NAME=FromFileBot",
                        "JARVIS_LLM_BASE_URL=https://file.example.com/v1/",
                        "JARVIS_LLM_MODEL=",
                    ]
                ),
                encoding="utf-8",
            )
            fake_env = {
                "JARVIS_USER_NAME": "FromEnv",
                "JARVIS_LLM_BASE_URL": "https://env.example.com/v1/",
            }
            overrides = {
                "JARVIS_USER_NAME": "FromOverride",
            }
            with mock.patch.dict(os.environ, fake_env, clear=True):
                cfg = load_config(env_path=env_file, overrides=overrides)

        self.assertEqual(cfg.user_name, "FromOverride")
        self.assertEqual(cfg.llm_base_url, "https://env.example.com/v1")
        self.assertEqual(cfg.bot_name, "FromFileBot")
        self.assertEqual(cfg.llm_model, "gpt-4o-mini")

    def test_llm_api_key_fallback_and_explicit_clear(self) -> None:
        dummy_file_key = _build_dummy_api_key("FILE")
        dummy_env_openai = _build_dummy_api_key("ENVO")
        dummy_ovr_key = _build_dummy_api_key("OVRD")

        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            # 1. Blank JARVIS_LLM_API_KEY in .env falls back to OPENAI_API_KEY in os.environ
            env_file.write_text("JARVIS_LLM_API_KEY=\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"OPENAI_API_KEY": dummy_env_openai}, clear=True):
                cfg = load_config(env_path=env_file)
            self.assertEqual(cfg.llm_api_key, dummy_env_openai)

            # 2. App-specific JARVIS_LLM_API_KEY in .env beats global OPENAI_API_KEY in os.environ
            env_file.write_text(f"JARVIS_LLM_API_KEY={dummy_file_key}\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"OPENAI_API_KEY": dummy_env_openai}, clear=True):
                cfg = load_config(env_path=env_file)
            self.assertEqual(cfg.llm_api_key, dummy_file_key)

            # 3. Explicit empty override clears key
            with mock.patch.dict(os.environ, {"OPENAI_API_KEY": dummy_env_openai}, clear=True):
                cfg_cleared = load_config(
                    env_path=env_file,
                    overrides={"JARVIS_LLM_API_KEY": ""},
                )
            self.assertEqual(cfg_cleared.llm_api_key, "")

            # 4. Explicit override wins
            with mock.patch.dict(os.environ, {"OPENAI_API_KEY": dummy_env_openai}, clear=True):
                cfg_ovr = load_config(
                    env_path=env_file,
                    overrides={"JARVIS_LLM_API_KEY": dummy_ovr_key},
                )
            self.assertEqual(cfg_ovr.llm_api_key, dummy_ovr_key)

    def test_numeric_bool_and_contacts_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing = Path(tmpdir) / "missing.env"
            with mock.patch.dict(os.environ, {}, clear=True):
                valid_cfg = load_config(
                    env_path=missing,
                    overrides={
                        "JARVIS_SMTP_PORT": "465",
                        "JARVIS_LLM_TIMEOUT": "12.5",
                        "JARVIS_STT_TIMEOUT": "7.5",
                        "JARVIS_STT_PHRASE_LIMIT": "10",
                        "JARVIS_VOICE_ENABLED": "off",
                        "JARVIS_CONTACTS_JSON": json.dumps(
                            {
                                "alice": "alice@example.com",
                                "bob": "+1" + "0" * 10,
                                "nested": {"x": 1},
                                "empty_val": "",
                                "none_val": None,
                            }
                        ),
                    },
                )
                self.assertEqual(valid_cfg.smtp_port, 465)
                self.assertEqual(valid_cfg.llm_timeout, 12.5)
                self.assertEqual(valid_cfg.stt_timeout, 7.5)
                self.assertEqual(valid_cfg.stt_phrase_limit, 10.0)
                self.assertFalse(valid_cfg.voice_enabled)
                self.assertEqual(
                    valid_cfg.contacts,
                    {"alice": "alice@example.com", "bob": "+1" + "0" * 10},
                )

                for bad_port in ("bad", "0", "-1", "70000"):
                    c = load_config(env_path=missing, overrides={"JARVIS_SMTP_PORT": bad_port})
                    self.assertEqual(c.smtp_port, 587)

                for bad_float in ("bad", "-5", "0", "nan", "inf"):
                    c = load_config(env_path=missing, overrides={"JARVIS_LLM_TIMEOUT": bad_float})
                    self.assertEqual(c.llm_timeout, 30.0)

                for truthy in ("true", "1", "yes", "on", "y"):
                    c = load_config(env_path=missing, overrides={"JARVIS_VOICE_ENABLED": truthy})
                    self.assertTrue(c.voice_enabled)

                for falsy in ("false", "0", "no", "off", "n"):
                    c = load_config(env_path=missing, overrides={"JARVIS_VOICE_ENABLED": falsy})
                    self.assertFalse(c.voice_enabled)

                c_maybe = load_config(env_path=missing, overrides={"JARVIS_VOICE_ENABLED": "maybe"})
                self.assertTrue(c_maybe.voice_enabled)

                for bad_contacts in ("{bad json", '["a", "b"]', "123"):
                    c = load_config(
                        env_path=missing,
                        overrides={"JARVIS_CONTACTS_JSON": bad_contacts},
                    )
                    self.assertEqual(c.contacts, {})

    def test_default_vs_legacy_env_path_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            default_env = root / ".env"
            legacy_env = root / "env" / ".env"
            legacy_env.parent.mkdir(parents=True, exist_ok=True)
            legacy_env.write_text("JARVIS_BOT_NAME=LegacyBot\n", encoding="utf-8")

            with mock.patch("jarvis.config.DEFAULT_ENV_PATH", default_env), mock.patch(
                "jarvis.config.LEGACY_ENV_PATH", legacy_env
            ), mock.patch.dict(os.environ, {}, clear=True):
                cfg_legacy = load_config()
                self.assertEqual(cfg_legacy.bot_name, "LegacyBot")

                default_env.write_text("JARVIS_BOT_NAME=RootBot\n", encoding="utf-8")
                cfg_root = load_config()
                self.assertEqual(cfg_root.bot_name, "RootBot")


class TestSaveEnvConfigAndMasking(unittest.TestCase):
    def test_save_env_config_preserves_comments_and_roundtrips_special_chars(self) -> None:
        contacts_json = json.dumps({"Alice": "alice@example.com", "Note": "a # b"})
        secret_key = _build_dummy_api_key("9876")
        secret_pwd = "".join(["p@ss", "#", "word", " ", '"quoted"'])

        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "nested" / ".env"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                "# Header comment\n"
                "\n"
                "export JARVIS_USER_NAME=OldUser\n"
                "JARVIS_USER_NAME=DuplicateOld\n"
                "UNRELATED_KEY=stay_here\n",
                encoding="utf-8",
            )

            returned = save_env_config(
                {
                    "JARVIS_USER_NAME": "New User",
                    "JARVIS_LLM_API_KEY": secret_key,
                    "JARVIS_SMTP_PASSWORD": secret_pwd,
                    "JARVIS_CONTACTS_JSON": contacts_json,
                },
                env_path=target,
            )
            self.assertEqual(returned, target)
            written = target.read_text(encoding="utf-8")
            self.assertIn("# Header comment", written)
            self.assertIn("UNRELATED_KEY=stay_here", written)
            self.assertEqual(written.count("JARVIS_USER_NAME="), 1)
            self.assertIn("export JARVIS_USER_NAME=", written)

            with mock.patch.dict(os.environ, {}, clear=True):
                reloaded = load_config(env_path=target)
            self.assertEqual(reloaded.user_name, "New User")
            self.assertEqual(reloaded.llm_api_key, secret_key)
            self.assertEqual(reloaded.smtp_password, secret_pwd)
            self.assertEqual(reloaded.contacts, {"Alice": "alice@example.com", "Note": "a # b"})

    def test_save_env_config_rejects_invalid_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / ".env"
            for bad_key in ("123BAD", "BAD KEY", "", "BAD=KEY"):
                with self.assertRaises(ValueError):
                    save_env_config({bad_key: "val"}, env_path=target)

    def test_credential_checks_and_secret_masking(self) -> None:
        empty_cfg = AppConfig()
        self.assertFalse(empty_cfg.has_llm_key())
        self.assertFalse(empty_cfg.has_smtp_credentials())
        summary_empty = empty_cfg.masked_summary()
        self.assertEqual(summary_empty["llm_api_key"], "(not set)")
        self.assertEqual(summary_empty["smtp_password"], "(not set)")

        short_cfg = AppConfig(llm_api_key="shortkey", smtp_password="   ")
        self.assertTrue(short_cfg.has_llm_key())
        self.assertFalse(short_cfg.has_smtp_credentials())
        self.assertEqual(short_cfg.masked_summary()["llm_api_key"], "***")

        raw_key = _build_dummy_api_key("4321")
        raw_pwd = "".join(["super", "Secret", "Pass", "99"])
        full_cfg = AppConfig(
            llm_api_key=raw_key,
            smtp_user="sender@example.com",
            smtp_password=raw_pwd,
        )
        self.assertTrue(full_cfg.has_llm_key())
        self.assertTrue(full_cfg.has_smtp_credentials())

        cfg_repr = repr(full_cfg)
        self.assertNotIn(raw_key, cfg_repr)
        self.assertNotIn(raw_pwd, cfg_repr)

        summary = full_cfg.masked_summary()
        self.assertEqual(summary["llm_api_key"], "sk-...4321")
        self.assertEqual(summary["smtp_password"], "***")
        self.assertNotIn(raw_key, str(summary))
        self.assertNotIn(raw_pwd, str(summary))

    def test_has_smtp_credentials_port_bounds(self) -> None:
        for bad_port in (0, -1, 65536, 70000, True):
            cfg = AppConfig(
                smtp_host="smtp.example.com",
                smtp_port=bad_port,  # type: ignore[arg-type]
                smtp_user="sender@example.com",
                smtp_password="secret",
            )
            self.assertFalse(cfg.has_smtp_credentials(), msg=f"Port {bad_port!r} should be invalid")

        for good_port in (1, 587, 65535):
            cfg = AppConfig(
                smtp_host="smtp.example.com",
                smtp_port=good_port,
                smtp_user="sender@example.com",
                smtp_password="secret",
            )
            self.assertTrue(cfg.has_smtp_credentials(), msg=f"Port {good_port!r} should be valid")

    def test_save_env_config_blocks_line_separator_injection_and_quotes_trailing_newline(self) -> None:
        separators = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")
        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / ".env"
            for sep in separators:
                payload = f"safe{sep}PWNED=evil"
                save_env_config({"JARVIS_USER_NAME": payload}, env_path=target)
                parsed = parse_dotenv(target.read_text(encoding="utf-8"))
                self.assertNotIn("PWNED", parsed, msg=f"Separator {sep!r} injected key")
                self.assertEqual(parsed["JARVIS_USER_NAME"], payload)
                with mock.patch.dict(os.environ, {}, clear=True):
                    cfg = load_config(env_path=target)
                self.assertEqual(cfg.user_name, payload)

            # Trailing newline must be quoted/escaped and repeated saves must not add blank lines
            save_env_config({"JARVIS_USER_NAME": "abc\n", "JARVIS_BOT_NAME": "Jarvis"}, env_path=target)
            raw_once = target.read_text(encoding="utf-8")
            self.assertIn('JARVIS_USER_NAME="abc\\n"', raw_once)
            self.assertEqual(parse_dotenv(raw_once)["JARVIS_USER_NAME"], "abc\n")

            save_env_config({"JARVIS_BOT_NAME": "Jarvis2"}, env_path=target)
            raw_twice = target.read_text(encoding="utf-8")
            self.assertEqual(raw_twice.splitlines(), ['JARVIS_USER_NAME="abc\\n"', "JARVIS_BOT_NAME=Jarvis2"])
            self.assertFalse(raw_twice.endswith("\n\n"))

    def test_save_env_config_handles_non_utf8_files_without_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cp1252_env = Path(tmpdir) / "cp1252.env"
            cp1252_env.write_bytes(b"JARVIS_USER_NAME=Jos\xe9\n")
            save_env_config({"JARVIS_BOT_NAME": "J"}, env_path=cp1252_env)
            with mock.patch.dict(os.environ, {}, clear=True):
                cfg_cp1252 = load_config(env_path=cp1252_env)
            self.assertEqual(cfg_cp1252.user_name, "José")
            self.assertEqual(cfg_cp1252.bot_name, "J")

            utf16_env = Path(tmpdir) / "utf16.env"
            utf16_env.write_bytes(b"\xff\xfe" + "JARVIS_USER_NAME=René\n".encode("utf-16-le"))
            save_env_config({"JARVIS_BOT_NAME": "J2"}, env_path=utf16_env)
            with mock.patch.dict(os.environ, {}, clear=True):
                cfg_utf16 = load_config(env_path=utf16_env)
            self.assertEqual(cfg_utf16.user_name, "René")
            self.assertEqual(cfg_utf16.bot_name, "J2")


class TestRepoHygieneStaticScan(unittest.TestCase):
    def test_no_hardcoded_secrets_or_pii_in_repo(self) -> None:
        skip_dirs = {".git", ".idea", "__pycache__", "env"}
        scan_exts = {
            ".py",
            ".txt",
            ".json",
            ".md",
            ".yml",
            ".yaml",
            ".ini",
            ".cfg",
            ".toml",
        }
        secret_patterns = [
            re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
            re.compile(r"AIza[0-9A-Za-z_-]{35}"),
            re.compile(r"AKIA[0-9A-Z]{16}"),
            re.compile(r"ghp_[A-Za-z0-9]{20,}"),
            re.compile(r"server\.login\(\s*['\"][^'\"]+['\"]\s*,\s*['\"][^'\"]+['\"]\s*\)"),
            re.compile(r"api_data\s*=\s*['\"][^'\"]+['\"]"),
        ]
        email_pattern = re.compile(r"[A-Za-z0-9._%+-]+@(?!example\.com\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
        phone_pattern = re.compile(r"\+\d{10,15}")

        # Dynamically constructed PII tokens so literal strings never appear in test source
        pii_tokens = [
            re.compile("".join(["supri", "yo"]), re.IGNORECASE),
            re.compile(r"\b" + "".join(["ka", "ka"]) + r"\b", re.IGNORECASE),
            re.compile("".join(["9933", "697745"])),
            re.compile("".join(["9083", "818869"])),
        ]
        decouple_pattern = re.compile(r"\b(?:import\s+decouple|from\s+decouple\b)")

        scanned_files: List[Path] = []
        for root, dirs, files in os.walk(REPO_ROOT):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for name in files:
                path = Path(root) / name
                if path.suffix.lower() in scan_exts or name.startswith(".env") or name == ".gitignore":
                    scanned_files.append(path)

        env_dot_env = REPO_ROOT / "env" / ".env"
        if env_dot_env.exists():
            scanned_files.append(env_dot_env)

        self.assertGreater(len(scanned_files), 0)

        for path in scanned_files:
            content = path.read_text(encoding="utf-8", errors="replace")
            rel = path.relative_to(REPO_ROOT).as_posix()

            for pat in secret_patterns:
                self.assertIsNone(pat.search(content), msg=f"Secret pattern {pat.pattern} matched in {rel}")

            self.assertIsNone(
                email_pattern.search(content),
                msg=f"Hardcoded non-example email matched in {rel}",
            )

            if not rel.startswith("tests_e2e/"):
                self.assertIsNone(
                    phone_pattern.search(content),
                    msg=f"Phone number matched in {rel}",
                )

            for pii_pat in pii_tokens:
                self.assertIsNone(
                    pii_pat.search(content),
                    msg=f"PII token matched in {rel}",
                )

            if path.suffix.lower() == ".py" and rel != "tests/test_config.py":
                self.assertIsNone(
                    decouple_pattern.search(content),
                    msg=f"Forbidden decouple import found in {rel}",
                )

    def test_required_hygiene_files_and_scrubbed_artifacts(self) -> None:
        self.assertTrue((REPO_ROOT / ".gitignore").is_file())
        self.assertTrue((REPO_ROOT / ".env.example").is_file())

        db_file = REPO_ROOT / "PyWhatKit_DB.txt"
        if db_file.exists():
            self.assertEqual(db_file.read_text(encoding="utf-8").strip(), "")

        env_dot_env = REPO_ROOT / "env" / ".env"
        if env_dot_env.exists():
            parsed = parse_dotenv(env_dot_env.read_text(encoding="utf-8-sig"))
            self.assertEqual(parsed, {})

        example_parsed = parse_dotenv((REPO_ROOT / ".env.example").read_text(encoding="utf-8-sig"))
        self.assertEqual(example_parsed.get("JARVIS_LLM_API_KEY", ""), "")
        self.assertEqual(example_parsed.get("JARVIS_SMTP_USER", ""), "")
        self.assertEqual(example_parsed.get("JARVIS_SMTP_PASSWORD", ""), "")
        self.assertEqual(example_parsed.get("JARVIS_DEFAULT_EMAIL_TO", ""), "")
        self.assertIn("JARVIS_LLM_MODEL", example_parsed)
        self.assertIn("JARVIS_CONTACTS_JSON", example_parsed)


if __name__ == "__main__":
    unittest.main()
