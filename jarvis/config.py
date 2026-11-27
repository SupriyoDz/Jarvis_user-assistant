from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"
LEGACY_ENV_PATH = PROJECT_ROOT / "env" / ".env"

ENV_KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
EXPORT_PREFIX_PATTERN = re.compile(r"^export\s+")
_UNQUOTED_SAFE_PATTERN = re.compile(r"\A[A-Za-z0-9_./:@+-]+\Z")
_LINE_SPLIT_PATTERN = re.compile(r"\r\n|\n|\r")

_DOUBLE_QUOTE_ESCAPES = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    '"': '"',
    "\\": "\\",
}

_TRUE_VALUES = {"1", "true", "yes", "on", "y"}
_FALSE_VALUES = {"0", "false", "no", "off", "n"}


@dataclass
class AppConfig:
    user_name: str = "User"
    bot_name: str = "Jarvis"
    llm_api_key: str = field(default="", repr=False)
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    llm_fallback_models: List[str] = field(default_factory=list)
    llm_timeout: float = 30.0
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = field(default="", repr=False)
    default_email_to: str = ""
    default_country_code: str = "+91"
    contacts: Dict[str, str] = field(default_factory=dict)
    voice_enabled: bool = True
    stt_timeout: float = 5.0
    stt_phrase_limit: float = 8.0

    def has_llm_key(self) -> bool:
        return bool(self.llm_api_key and self.llm_api_key.strip())

    def has_smtp_credentials(self) -> bool:
        return bool(
            self.smtp_host.strip()
            and isinstance(self.smtp_port, int)
            and not isinstance(self.smtp_port, bool)
            and 1 <= self.smtp_port <= 65535
            and self.smtp_user.strip()
            and self.smtp_password.strip()
        )

    def masked_summary(self) -> Dict[str, Any]:
        return {
            "user_name": self.user_name,
            "bot_name": self.bot_name,
            "llm_api_key": _mask_api_key(self.llm_api_key),
            "llm_base_url": self.llm_base_url,
            "llm_model": self.llm_model,
            "llm_timeout": self.llm_timeout,
            "has_llm_key": self.has_llm_key(),
            "smtp_host": self.smtp_host,
            "smtp_port": self.smtp_port,
            "smtp_user": self.smtp_user,
            "smtp_password": _mask_password(self.smtp_password),
            "has_smtp_credentials": self.has_smtp_credentials(),
            "default_email_to": self.default_email_to,
            "default_country_code": self.default_country_code,
            "contacts_count": len(self.contacts),
            "contacts": dict(self.contacts),
            "voice_enabled": self.voice_enabled,
            "stt_timeout": self.stt_timeout,
            "stt_phrase_limit": self.stt_phrase_limit,
        }


def _mask_api_key(value: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        return "(not set)"
    if len(cleaned) < 12:
        return "***"
    return f"{cleaned[:3]}...{cleaned[-4:]}"


def _mask_password(value: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        return "(not set)"
    return "***"


def _parse_double_quoted_value(val: str) -> str:
    chars: List[str] = []
    i = 1
    length = len(val)
    while i < length:
        ch = val[i]
        if ch == "\\":
            if i + 1 < length:
                esc = val[i + 1]
                if esc in _DOUBLE_QUOTE_ESCAPES:
                    chars.append(_DOUBLE_QUOTE_ESCAPES[esc])
                else:
                    chars.append("\\" + esc)
                i += 2
            else:
                chars.append("\\")
                i += 1
        elif ch == '"':
            return "".join(chars)
        else:
            chars.append(ch)
            i += 1
    return "".join(chars)


def parse_dotenv(text: str) -> Dict[str, str]:
    if text.startswith("\ufeff"):
        text = text[1:]

    parsed: Dict[str, str] = {}
    for raw_line in _LINE_SPLIT_PATTERN.split(text):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        line = EXPORT_PREFIX_PATTERN.sub("", line, count=1).lstrip()
        if "=" not in line:
            continue

        key_part, val_part = line.split("=", 1)
        key = key_part.strip()
        if not ENV_KEY_PATTERN.match(key):
            continue

        val = val_part.lstrip()
        if val == "":
            parsed[key] = ""
            continue

        if val.startswith('"'):
            parsed[key] = _parse_double_quoted_value(val)
        elif val.startswith("'"):
            end_idx = val.find("'", 1)
            if end_idx != -1:
                parsed[key] = val[1:end_idx]
            else:
                parsed[key] = val[1:]
        else:
            unquoted = re.split(r"\s+#", val, maxsplit=1)[0]
            parsed[key] = unquoted.strip()

    return parsed


def _read_env_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = raw.decode("utf-16")
            return text[1:] if text.startswith("\ufeff") else text
        except UnicodeDecodeError:
            pass
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(encoding)
            return text[1:] if text.startswith("\ufeff") else text
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace").lstrip("\ufeff")


def _load_env_file(path: Path) -> Dict[str, str]:
    if not path.exists() or not path.is_file():
        return {}
    text = _read_env_text(path)
    return parse_dotenv(text)


def _parse_int(
    raw: str,
    default: int,
    min_val: Optional[int] = None,
    max_val: Optional[int] = None,
) -> int:
    cleaned = raw.strip()
    if not cleaned:
        return default
    try:
        value = int(cleaned)
    except ValueError:
        return default
    if min_val is not None and value < min_val:
        return default
    if max_val is not None and value > max_val:
        return default
    return value


def _parse_float(raw: str, default: float, min_val: float = 0.0) -> float:
    cleaned = raw.strip()
    if not cleaned:
        return default
    try:
        value = float(cleaned)
    except ValueError:
        return default
    if not math.isfinite(value) or value <= min_val:
        return default
    return value


def _parse_bool(raw: str, default: bool) -> bool:
    cleaned = raw.strip().lower()
    if not cleaned:
        return default
    if cleaned in _TRUE_VALUES:
        return True
    if cleaned in _FALSE_VALUES:
        return False
    return default


def _parse_contacts(raw: str) -> Dict[str, str]:
    cleaned = raw.strip()
    if not cleaned:
        return {}
    try:
        parsed = json.loads(cleaned)
    except (json.JSONDecodeError, TypeError, ValueError):
        return {}
    if not isinstance(parsed, dict):
        return {}

    result: Dict[str, str] = {}
    for k, v in parsed.items():
        if k is None or v is None or isinstance(v, (dict, list)):
            continue
        ck = str(k).strip()
        cv = str(v).strip()
        if ck and cv:
            result[ck] = cv
    return result


def load_config(
    env_path: Optional[Path] = None,
    overrides: Optional[Dict[str, str]] = None,
) -> AppConfig:
    if env_path is not None:
        dotenv_data = _load_env_file(Path(env_path))
    elif DEFAULT_ENV_PATH.exists() and DEFAULT_ENV_PATH.is_file():
        dotenv_data = _load_env_file(DEFAULT_ENV_PATH)
    elif LEGACY_ENV_PATH.exists() and LEGACY_ENV_PATH.is_file():
        dotenv_data = _load_env_file(LEGACY_ENV_PATH)
    else:
        dotenv_data = {}

    ovr: Dict[str, str] = {
        str(k): ("" if v is None else str(v))
        for k, v in (overrides or {}).items()
    }
    environ = os.environ

    def _resolve_str(key: str, default: str, allow_empty_env: bool = False) -> str:
        if key in ovr:
            return ovr[key].strip()
        if allow_empty_env:
            if key in environ:
                return environ[key].strip()
            if key in dotenv_data:
                return dotenv_data[key].strip()
            return default
        env_val = environ.get(key, "").strip()
        if env_val:
            return env_val
        file_val = dotenv_data.get(key, "").strip()
        if file_val:
            return file_val
        return default

    def _resolve_raw_setting(key: str) -> str:
        if key in ovr:
            val = ovr[key].strip()
            if val:
                return val
            return ""
        env_val = environ.get(key, "").strip()
        if env_val:
            return env_val
        file_val = dotenv_data.get(key, "").strip()
        if file_val:
            return file_val
        return ""

    def _resolve_llm_api_key() -> str:
        if "JARVIS_LLM_API_KEY" in ovr and ovr["JARVIS_LLM_API_KEY"].strip() == "":
            ovr_openai = ovr.get("OPENAI_API_KEY", "").strip()
            return ovr_openai if ovr_openai else ""

        for source in (ovr, environ, dotenv_data):
            val = source.get("JARVIS_LLM_API_KEY", "").strip()
            if val:
                return val

        for source in (ovr, environ, dotenv_data):
            val = source.get("OPENAI_API_KEY", "").strip()
            if val:
                return val

        return ""

    base_url = _resolve_str("JARVIS_LLM_BASE_URL", "https://api.openai.com/v1")
    if base_url:
        base_url = base_url.rstrip("/")

    return AppConfig(
        user_name=_resolve_str("JARVIS_USER_NAME", "User"),
        bot_name=_resolve_str("JARVIS_BOT_NAME", "Jarvis"),
        llm_api_key=_resolve_llm_api_key(),
        llm_base_url=base_url,
        llm_model=_resolve_str("JARVIS_LLM_MODEL", "gpt-4o-mini"),
        llm_fallback_models=[
            m.strip()
            for m in _resolve_raw_setting("JARVIS_LLM_FALLBACK_MODELS").split(",")
            if m.strip()
        ],
        llm_timeout=_parse_float(_resolve_raw_setting("JARVIS_LLM_TIMEOUT"), default=30.0, min_val=0.0),
        smtp_host=_resolve_str("JARVIS_SMTP_HOST", "smtp.gmail.com"),
        smtp_port=_parse_int(
            _resolve_raw_setting("JARVIS_SMTP_PORT"),
            default=587,
            min_val=1,
            max_val=65535,
        ),
        smtp_user=_resolve_str("JARVIS_SMTP_USER", "", allow_empty_env=True),
        smtp_password=_resolve_str("JARVIS_SMTP_PASSWORD", "", allow_empty_env=True),
        default_email_to=_resolve_str("JARVIS_DEFAULT_EMAIL_TO", "", allow_empty_env=True),
        default_country_code=_resolve_str("JARVIS_DEFAULT_COUNTRY_CODE", "+91"),
        contacts=_parse_contacts(_resolve_raw_setting("JARVIS_CONTACTS_JSON")),
        voice_enabled=_parse_bool(_resolve_raw_setting("JARVIS_VOICE_ENABLED"), default=True),
        stt_timeout=_parse_float(_resolve_raw_setting("JARVIS_STT_TIMEOUT"), default=5.0, min_val=0.0),
        stt_phrase_limit=_parse_float(
            _resolve_raw_setting("JARVIS_STT_PHRASE_LIMIT"),
            default=8.0,
            min_val=0.0,
        ),
    )


def _format_env_value(value: str) -> str:
    if value == "":
        return ""
    if _UNQUOTED_SAFE_PATTERN.match(value):
        return value
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _extract_line_key(raw_line: str) -> Optional[Tuple[str, str]]:
    stripped = raw_line.strip()
    if not stripped or stripped.startswith("#"):
        return None
    export_match = EXPORT_PREFIX_PATTERN.match(stripped)
    export_prefix = "export " if export_match else ""
    body = stripped[len(export_match.group(0)) :].lstrip() if export_match else stripped
    if "=" not in body:
        return None
    key_part, _ = body.split("=", 1)
    key = key_part.strip()
    if not ENV_KEY_PATTERN.match(key):
        return None
    return export_prefix, key


def save_env_config(updates: Dict[str, str], env_path: Optional[Path] = None) -> Path:
    target = Path(env_path) if env_path is not None else DEFAULT_ENV_PATH

    normalized_updates: Dict[str, str] = {}
    for raw_key, raw_val in updates.items():
        clean_key = str(raw_key).strip()
        if not ENV_KEY_PATTERN.match(clean_key):
            raise ValueError(f"Invalid environment variable name: {raw_key!r}")
        normalized_updates[clean_key] = "" if raw_val is None else str(raw_val)

    target.parent.mkdir(parents=True, exist_ok=True)

    existing_lines: List[str] = []
    if target.exists() and target.is_file():
        existing_text = _read_env_text(target)
        if existing_text:
            existing_lines = _LINE_SPLIT_PATTERN.split(existing_text)
            if existing_lines and existing_lines[-1] == "":
                existing_lines.pop()

    out_lines: List[str] = []
    written_keys = set()

    for line in existing_lines:
        extracted = _extract_line_key(line)
        if extracted is None:
            out_lines.append(line)
            continue

        export_prefix, key = extracted
        if key in normalized_updates:
            if key in written_keys:
                continue
            formatted = _format_env_value(normalized_updates[key])
            out_lines.append(f"{export_prefix}{key}={formatted}")
            written_keys.add(key)
        else:
            out_lines.append(line)

    for key, val in normalized_updates.items():
        if key not in written_keys:
            out_lines.append(f"{key}={_format_env_value(val)}")
            written_keys.add(key)

    content = ("\n".join(out_lines) + "\n") if out_lines else ""
    target.write_text(content, encoding="utf-8")
    return target
