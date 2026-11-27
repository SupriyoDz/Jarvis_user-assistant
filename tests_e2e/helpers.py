"""Shared E2E test infrastructure and external-boundary fakes.

IMPORTANT:
- Uses Python 3.9 standard library ONLY at module import time.
- Zero top-level ``jarvis.*`` imports so ``unittest discover`` collects cleanly
  even while implementation milestones are built concurrently.
- Never mocks Jarvis SUT classes or functions; only injects external boundaries
  (clock, webbrowser, wikipedia, pywhatkit, smtplib, pyttsx3, STT, HTTP transport).
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta
import importlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple, Union
import unittest


PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent
PYTHON_EXE: Path = Path(sys.executable)

DUMMY_API_KEY: str = "dummy-test-key-not-real"
DUMMY_SMTP_PASSWORD: str = "dummy-smtp-password-not-real"
DUMMY_EMAIL: str = "assistant-test@example.com"
DUMMY_RECIPIENT_EMAIL: str = "recipient-test@example.com"
DUMMY_PHONE: str = "+919999900000"

PRESERVED_ENV_VARS: Tuple[str, ...] = (
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "PATH",
    "TEMP",
    "TMP",
    "TCL_LIBRARY",
    "TK_LIBRARY",
    "USERPROFILE",
    "HOME",
    "HOMEDRIVE",
    "HOMEPATH",
    "WINDIR",
    "OS",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
)

# E2E harness control variables that must survive clean_env_vars unless overridden.
HARNESS_ENV_VARS: Tuple[str, ...] = (
    "JARVIS_E2E_STRICT",
    "JARVIS_E2E_LIVE_LLM",
    "JARVIS_LIVE_LLM_API_KEY",
)


def is_strict_mode() -> bool:
    """Return True when missing SUT modules/attributes must fail instead of skip."""
    return os.environ.get("JARVIS_E2E_STRICT", "").strip() == "1"


def _ensure_project_root_on_sys_path() -> None:
    root_str = str(PROJECT_ROOT)
    norm_root = os.path.normcase(os.path.abspath(root_str))
    norm_sys_path = {
        os.path.normcase(os.path.abspath(entry or "."))
        for entry in sys.path
        if isinstance(entry, str)
    }
    if norm_root not in norm_sys_path:
        sys.path.append(root_str)


def _find_spec_safe(dotted_name: str) -> Optional[Any]:
    """Walk parent packages with find_spec without masking import errors."""
    _ensure_project_root_on_sys_path()
    parts = dotted_name.split(".")
    for idx in range(1, len(parts) + 1):
        prefix = ".".join(parts[:idx])
        spec = importlib.util.find_spec(prefix)
        if spec is None:
            return None
    return importlib.util.find_spec(dotted_name)


def require_module(dotted_name: str) -> types.ModuleType:
    """Import a SUT module when present, or skip/fail when pending implementation.

    Does NOT catch SyntaxError/ImportError once the module spec exists, so
    broken implementation code fails immediately rather than silently skipping.
    """
    spec = _find_spec_safe(dotted_name)
    if spec is None:
        if is_strict_mode():
            raise AssertionError(f"Required module missing in strict E2E mode: {dotted_name}")
        raise unittest.SkipTest(f"Pending implementation: {dotted_name}")
    return importlib.import_module(dotted_name)


def require_attr(dotted_name: str, attr_name: str) -> Any:
    """Resolve an attribute on a SUT module, skipping/failing if missing."""
    mod = require_module(dotted_name)
    if not hasattr(mod, attr_name):
        if is_strict_mode():
            raise AssertionError(
                f"Required attribute missing in strict E2E mode: {dotted_name}.{attr_name}"
            )
        raise unittest.SkipTest(f"Pending attribute implementation: {dotted_name}.{attr_name}")
    return getattr(mod, attr_name)


def live_llm_enabled() -> bool:
    """Return True only when live LLM execution is explicitly enabled with a real key."""
    if os.environ.get("JARVIS_E2E_LIVE_LLM", "").strip() != "1":
        return False
    for var_name in ("JARVIS_LIVE_LLM_API_KEY", "JARVIS_LLM_API_KEY", "OPENAI_API_KEY"):
        val = os.environ.get(var_name, "").strip()
        if not val:
            continue
        lowered = val.lower()
        if lowered.startswith(("dummy-", "test-", "placeholder", "your-")):
            continue
        return True
    return False


@contextlib.contextmanager
def clean_env_vars(
    overrides: Optional[Dict[str, Optional[str]]] = None,
) -> Iterator[Dict[str, str]]:
    """Temporarily clear Jarvis/OpenAI env vars while keeping OS/Tk essentials."""
    original_env = os.environ.copy()
    try:
        preserved_upper = {name.upper() for name in PRESERVED_ENV_VARS}
        harness_upper = {name.upper() for name in HARNESS_ENV_VARS}
        for key in list(os.environ.keys()):
            upper = key.upper()
            if upper in preserved_upper or upper in harness_upper:
                continue
            if upper.startswith("JARVIS_") or upper == "OPENAI_API_KEY":
                os.environ.pop(key, None)

        if overrides:
            for key, value in overrides.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = str(value)

        yield os.environ
    finally:
        os.environ.clear()
        os.environ.update(original_env)


def write_temp_env(
    directory: Path,
    values: Dict[str, str],
    filename: str = ".env",
) -> Path:
    """Write an isolated .env file inside ``directory`` and return its Path."""
    directory.mkdir(parents=True, exist_ok=True)
    env_path = directory / filename
    lines = [f"{key}={value}" for key, value in values.items()]
    env_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return env_path


def build_test_config(
    tmp_dir: Optional[Path] = None,
    env_values: Optional[Dict[str, str]] = None,
    env_vars: Optional[Dict[str, Optional[str]]] = None,
    overrides: Optional[Dict[str, str]] = None,
) -> Any:
    """Build an AppConfig using ``jarvis.config.load_config`` in clean isolation."""
    load_config = require_attr("jarvis.config", "load_config")

    if tmp_dir is not None:
        if env_values is not None:
            env_path = write_temp_env(tmp_dir, env_values)
        else:
            env_path = tmp_dir / ".env"
        with clean_env_vars(env_vars):
            return load_config(env_path=env_path, overrides=overrides)

    with tempfile.TemporaryDirectory() as temp_root:
        temp_path = Path(temp_root)
        if env_values is not None:
            env_path = write_temp_env(temp_path, env_values)
        else:
            env_path = temp_path / ".env"
        with clean_env_vars(env_vars):
            return load_config(env_path=env_path, overrides=overrides)


class FixedClock:
    """Deterministic callable clock for time-based tests."""

    def __init__(self, initial: Optional[datetime] = None) -> None:
        self._current: datetime = initial or datetime(2026, 11, 27, 9, 30, 0)

    @property
    def now(self) -> datetime:
        return self._current

    def set(self, dt: datetime) -> None:
        self._current = dt

    def advance(
        self,
        seconds: float = 0.0,
        minutes: float = 0.0,
        hours: float = 0.0,
    ) -> datetime:
        self._current = self._current + timedelta(
            seconds=seconds,
            minutes=minutes,
            hours=hours,
        )
        return self._current

    def __call__(self) -> datetime:
        return self._current


class FakeWebBrowser:
    """Boundary fake for ``webbrowser.open``."""

    def __init__(
        self,
        return_value: bool = True,
        raise_exc: Optional[BaseException] = None,
    ) -> None:
        self.return_value = return_value
        self.raise_exc = raise_exc
        self.opened_urls: List[str] = []

    @property
    def calls(self) -> List[str]:
        return self.opened_urls

    def open(self, url: str, *args: Any, **kwargs: Any) -> bool:
        return self.__call__(url, *args, **kwargs)

    def __call__(self, url: str, *args: Any, **kwargs: Any) -> bool:
        if self.raise_exc is not None:
            raise self.raise_exc
        self.opened_urls.append(url)
        return self.return_value


class _FakeWikipediaDisambiguationError(Exception):
    def __init__(
        self,
        title: str = "Ambiguous",
        may_refer_to: Optional[List[str]] = None,
    ) -> None:
        self.title = title
        self.options = may_refer_to or ["Option A", "Option B"]
        super().__init__(f'"{title}" may refer to: {", ".join(self.options)}')


class _FakeWikipediaPageError(Exception):
    def __init__(self, pageid: Any = None, *args: Any) -> None:
        self.pageid = pageid
        super().__init__(f'Page id "{pageid}" does not match any pages.')


class _FakeWikipediaExceptions:
    DisambiguationError = _FakeWikipediaDisambiguationError
    PageError = _FakeWikipediaPageError


class FakeWikipedia:
    """Boundary fake mirroring ``wikipedia`` module interface."""

    exceptions = _FakeWikipediaExceptions

    def __init__(
        self,
        responses: Optional[Dict[str, Any]] = None,
        default_summary: str = "Ada Lovelace was an English mathematician and writer.",
        raise_exc: Optional[BaseException] = None,
    ) -> None:
        self.responses: Dict[str, Any] = dict(responses or {})
        self.default_summary = default_summary
        self.raise_exc = raise_exc
        self.calls: List[Tuple[str, int]] = []

    def summary(
        self,
        query: str,
        sentences: int = 2,
        auto_suggest: bool = True,
        redirect: bool = True,
    ) -> str:
        self.calls.append((query, sentences))
        if self.raise_exc is not None:
            raise self.raise_exc

        result = self.responses.get(query)
        if result is None:
            result = self.responses.get(query.lower())
        if isinstance(result, BaseException):
            raise result
        if isinstance(result, str):
            return result
        return self.default_summary


class FakePyWhatKit:
    """Boundary fake mirroring lazy-loaded ``pywhatkit`` functions."""

    def __init__(self, raise_exc: Optional[BaseException] = None) -> None:
        self.raise_exc = raise_exc
        self.search_calls: List[str] = []
        self.playonyt_calls: List[str] = []
        self.whatsapp_calls: List[Dict[str, Any]] = []

    def search(self, topic: str) -> None:
        if self.raise_exc is not None:
            raise self.raise_exc
        self.search_calls.append(topic)

    def playonyt(self, topic: str, open_video: bool = True) -> None:
        if self.raise_exc is not None:
            raise self.raise_exc
        self.playonyt_calls.append(topic)

    def sendwhatmsg_instantly(
        self,
        phone_no: str,
        message: str,
        wait_time: int = 15,
        tab_close: bool = False,
        close_time: int = 3,
    ) -> None:
        if self.raise_exc is not None:
            raise self.raise_exc
        self.whatsapp_calls.append(
            {
                "phone_no": phone_no,
                "message": message,
                "wait_time": wait_time,
                "tab_close": tab_close,
                "close_time": close_time,
            }
        )


class FakePyWhatKitLoader:
    """Boundary fake for lazy ``pywhatkit`` module loader."""

    def __init__(
        self,
        module: Optional[FakePyWhatKit] = None,
        raise_exc: Optional[BaseException] = None,
    ) -> None:
        self.module = module or FakePyWhatKit()
        self.raise_exc = raise_exc
        self.calls: int = 0

    def __call__(self) -> FakePyWhatKit:
        self.calls += 1
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.module


class FakeSMTPConnection:
    """Boundary fake for ``smtplib.SMTP`` connection & context manager."""

    def __init__(
        self,
        raise_exc: Optional[BaseException] = None,
        raise_on_login: Optional[BaseException] = None,
        raise_on_send: Optional[BaseException] = None,
    ) -> None:
        self.raise_exc = raise_exc
        self.raise_on_login = raise_on_login
        self.raise_on_send = raise_on_send
        self.ehlo_calls: int = 0
        self.starttls_calls: int = 0
        self.login_calls: List[Tuple[str, str]] = []
        self.sent_messages: List[Any] = []
        self.sendmail_calls: List[Tuple[str, Any, Any]] = []
        self.entered: bool = False
        self.exited: bool = False
        self.closed: bool = False

    def __enter__(self) -> FakeSMTPConnection:
        self.entered = True
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        self.exited = True
        self.closed = True
        return False

    def ehlo(self, *args: Any, **kwargs: Any) -> Tuple[int, bytes]:
        self.ehlo_calls += 1
        return (250, b"OK")

    def starttls(self, context: Any = None) -> Tuple[int, bytes]:
        self.starttls_calls += 1
        if self.raise_exc is not None:
            raise self.raise_exc
        return (220, b"Ready to start TLS")

    def login(self, user: str, password: str) -> Tuple[int, bytes]:
        self.login_calls.append((user, password))
        if self.raise_on_login is not None:
            raise self.raise_on_login
        if self.raise_exc is not None:
            raise self.raise_exc
        return (235, b"Authentication successful")

    def send_message(
        self,
        msg: Any,
        from_addr: Optional[str] = None,
        to_addrs: Optional[Any] = None,
    ) -> Dict[str, Any]:
        if self.raise_on_send is not None:
            raise self.raise_on_send
        if self.raise_exc is not None:
            raise self.raise_exc
        self.sent_messages.append(msg)
        return {}

    def sendmail(
        self,
        from_addr: str,
        to_addrs: Any,
        msg: Any,
    ) -> Dict[str, Any]:
        if self.raise_on_send is not None:
            raise self.raise_on_send
        if self.raise_exc is not None:
            raise self.raise_exc
        self.sendmail_calls.append((from_addr, to_addrs, msg))
        return {}

    def quit(self) -> Tuple[int, bytes]:
        self.closed = True
        return (221, b"Bye")

    def close(self) -> None:
        self.closed = True


class FakeSMTPFactory:
    """Boundary fake factory mirroring ``smtplib.SMTP(host, port)``."""

    def __init__(
        self,
        connection: Optional[FakeSMTPConnection] = None,
        raise_exc: Optional[BaseException] = None,
    ) -> None:
        self.connection = connection or FakeSMTPConnection()
        self.raise_exc = raise_exc
        self.calls: List[Tuple[str, int]] = []

    def __call__(self, host: str, port: int = 587, *args: Any, **kwargs: Any) -> FakeSMTPConnection:
        self.calls.append((host, port))
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.connection


class FakeVoiceInfo:
    """Minimal voice descriptor matching ``pyttsx3`` voice objects."""

    def __init__(self, voice_id: str, name: str = "FakeVoice") -> None:
        self.id = voice_id
        self.name = name
        self.languages: List[str] = ["en-US"]


class FakeTTSEngine:
    """Boundary fake mirroring ``pyttsx3.Engine``."""

    def __init__(
        self,
        voices: Optional[List[FakeVoiceInfo]] = None,
        raise_on_say: Optional[BaseException] = None,
        raise_on_run: Optional[BaseException] = None,
    ) -> None:
        if voices is None:
            self.voices: List[FakeVoiceInfo] = [
                FakeVoiceInfo("fake-voice-0", "David"),
                FakeVoiceInfo("fake-voice-1", "Zira"),
            ]
        else:
            self.voices = list(voices)
        self.raise_on_say = raise_on_say
        self.raise_on_run = raise_on_run
        self.rate: int = 175
        self.volume: float = 1.0
        self.selected_voice: Optional[str] = self.voices[0].id if self.voices else None
        self.spoken_texts: List[str] = []
        self.properties_set: List[Tuple[str, Any]] = []
        self.run_and_wait_calls: int = 0
        self.stopped: bool = False

    def getProperty(self, name: str) -> Any:
        if name == "voices":
            return list(self.voices)
        if name == "rate":
            return self.rate
        if name == "volume":
            return self.volume
        if name == "voice":
            return self.selected_voice
        return None

    def setProperty(self, name: str, value: Any) -> None:
        self.properties_set.append((name, value))
        if name == "rate":
            self.rate = int(value)
        elif name == "volume":
            self.volume = float(value)
        elif name == "voice":
            self.selected_voice = str(value)

    def say(self, text: str) -> None:
        if self.raise_on_say is not None:
            raise self.raise_on_say
        self.spoken_texts.append(text)

    def runAndWait(self) -> None:
        self.run_and_wait_calls += 1
        if self.raise_on_run is not None:
            raise self.raise_on_run

    def stop(self) -> None:
        self.stopped = True


class FakeTTSFactory:
    """Boundary fake factory mirroring lazy ``pyttsx3.init(...)``."""

    def __init__(
        self,
        engine: Optional[FakeTTSEngine] = None,
        raise_exc: Optional[BaseException] = None,
    ) -> None:
        self.engine = engine or FakeTTSEngine()
        self.raise_exc = raise_exc
        self.calls: List[Tuple[Tuple[Any, ...], Dict[str, Any]]] = []

    def __call__(self, *args: Any, **kwargs: Any) -> FakeTTSEngine:
        self.calls.append((args, dict(kwargs)))
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.engine


class _FakeSTTWaitTimeoutError(Exception):
    pass


class _FakeSTTUnknownValueError(Exception):
    pass


class _FakeSTTRequestError(Exception):
    pass


class _FakeMicrophoneContext:
    def __init__(self, raise_exc: Optional[BaseException] = None) -> None:
        self.raise_exc = raise_exc

    def __enter__(self) -> _FakeMicrophoneContext:
        if self.raise_exc is not None:
            raise self.raise_exc
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        return False


class FakeSTTAdapter:
    """Boundary fake supporting both speech_recognition-style and direct-callable STT."""

    WaitTimeoutError = _FakeSTTWaitTimeoutError
    UnknownValueError = _FakeSTTUnknownValueError
    RequestError = _FakeSTTRequestError

    def __init__(
        self,
        text: Optional[str] = "what time is it",
        raise_on_listen: Optional[BaseException] = None,
        raise_on_recognize: Optional[BaseException] = None,
        raise_on_mic: Optional[BaseException] = None,
    ) -> None:
        self.text = text
        self.raise_on_listen = raise_on_listen
        self.raise_on_recognize = raise_on_recognize
        self.raise_on_mic = raise_on_mic
        self.energy_threshold: int = 300
        self.pause_threshold: float = 0.8
        self.listen_calls: List[Dict[str, Any]] = []
        self.recognize_calls: int = 0

    def Recognizer(self) -> FakeSTTAdapter:
        return self

    def Microphone(self, *args: Any, **kwargs: Any) -> _FakeMicrophoneContext:
        return _FakeMicrophoneContext(raise_exc=self.raise_on_mic)

    def adjust_for_ambient_noise(self, source: Any, duration: float = 0.5) -> None:
        return None

    def listen(
        self,
        source: Any,
        timeout: Optional[float] = None,
        phrase_time_limit: Optional[float] = None,
    ) -> str:
        self.listen_calls.append(
            {"timeout": timeout, "phrase_time_limit": phrase_time_limit}
        )
        if self.raise_on_listen is not None:
            raise self.raise_on_listen
        return "fake-audio-data"

    def recognize_google(self, audio_data: Any, language: str = "en-US") -> Optional[str]:
        self.recognize_calls += 1
        if self.raise_on_recognize is not None:
            raise self.raise_on_recognize
        return self.text

    def __call__(
        self,
        timeout: Optional[float] = None,
        phrase_time_limit: Optional[float] = None,
    ) -> Optional[str]:
        with self.Microphone() as source:
            audio = self.listen(source, timeout=timeout, phrase_time_limit=phrase_time_limit)
        return self.recognize_google(audio)


class FakeSTTFactory:
    """Boundary fake factory for VoiceService STT."""

    def __init__(
        self,
        text: Optional[str] = "what time is it",
        raise_exc: Optional[BaseException] = None,
        raise_on_listen: Optional[BaseException] = None,
        raise_on_recognize: Optional[BaseException] = None,
        raise_on_mic: Optional[BaseException] = None,
        adapter: Optional[FakeSTTAdapter] = None,
    ) -> None:
        self.raise_exc = raise_exc
        self.adapter = adapter or FakeSTTAdapter(
            text=text,
            raise_on_listen=raise_on_listen,
            raise_on_recognize=raise_on_recognize,
            raise_on_mic=raise_on_mic,
        )
        self.calls: int = 0

    def __call__(self, *args: Any, **kwargs: Any) -> FakeSTTAdapter:
        self.calls += 1
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.adapter


class FakeLLMTransport:
    """Boundary fake implementing the ``LLMTransport`` callable contract."""

    def __init__(
        self,
        responses: Optional[
            Sequence[Union[Tuple[int, Dict[str, Any]], BaseException]]
        ] = None,
    ) -> None:
        self._queue: List[Union[Tuple[int, Dict[str, Any]], BaseException]] = list(
            responses or []
        )
        self.requests: List[Dict[str, Any]] = []

    @staticmethod
    def make_openai_json_response(
        extraction_dict: Dict[str, Any],
        model: str = "gpt-4o-mini",
    ) -> Dict[str, Any]:
        return {
            "id": "chatcmpl-e2e-test",
            "object": "chat.completion",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(extraction_dict),
                    },
                    "finish_reason": "stop",
                }
            ],
        }

    @staticmethod
    def make_openai_text_response(
        content: str,
        model: str = "gpt-4o-mini",
    ) -> Dict[str, Any]:
        return {
            "id": "chatcmpl-e2e-test",
            "object": "chat.completion",
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": content,
                    },
                    "finish_reason": "stop",
                }
            ],
        }

    def enqueue_response(self, status_code: int, body: Dict[str, Any]) -> None:
        self._queue.append((status_code, body))

    def enqueue_extraction(
        self,
        extraction_dict: Dict[str, Any],
        status_code: int = 200,
    ) -> None:
        self._queue.append((status_code, self.make_openai_json_response(extraction_dict)))

    def enqueue_exception(self, exc: BaseException) -> None:
        self._queue.append(exc)

    def __call__(
        self,
        url: str,
        headers: Dict[str, str],
        payload: Dict[str, Any],
        timeout: float,
    ) -> Tuple[int, Dict[str, Any]]:
        self.requests.append(
            {
                "url": url,
                "headers": dict(headers),
                "payload": payload,
                "timeout": timeout,
            }
        )
        if not self._queue:
            raise AssertionError("FakeLLMTransport queue exhausted with no configured response")
        next_item = self._queue.pop(0)
        if isinstance(next_item, BaseException):
            raise next_item
        return next_item


def pump_tk_events(
    root: Any,
    predicate: Optional[Callable[[], bool]] = None,
    timeout_sec: float = 3.0,
    poll_interval: float = 0.02,
) -> bool:
    """Pump tkinter events until ``predicate()`` becomes True or timeout expires."""
    import time

    deadline = time.monotonic() + timeout_sec
    while True:
        root.update_idletasks()
        root.update()
        if predicate is None:
            return True
        if predicate():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(poll_interval)


def collect_widget_bboxes(widget: Any) -> List[Dict[str, Any]]:
    """Collect bounding boxes for all mapped descendant widgets in ``widget``."""
    widget.update_idletasks()
    results: List[Dict[str, Any]] = []

    def _walk(node: Any) -> None:
        try:
            mapped = bool(node.winfo_ismapped())
            width = int(node.winfo_width())
            height = int(node.winfo_height())
            if mapped and width > 0 and height > 0:
                x = int(node.winfo_rootx())
                y = int(node.winfo_rooty())
                results.append(
                    {
                        "widget": node,
                        "class": node.winfo_class(),
                        "name": str(node),
                        "x": x,
                        "y": y,
                        "width": width,
                        "height": height,
                        "x2": x + width,
                        "y2": y + height,
                    }
                )
        except Exception:
            pass
        for child in node.winfo_children():
            _walk(child)

    _walk(widget)
    return results


def run_cli(
    args: Sequence[str],
    stdin_text: Optional[str] = None,
    env_overrides: Optional[Dict[str, Optional[str]]] = None,
    cwd: Optional[Path] = None,
    timeout: float = 15.0,
) -> subprocess.CompletedProcess:
    """Invoke ``main.py`` in an isolated subprocess and return CompletedProcess."""
    cmd = [str(PYTHON_EXE), str(PROJECT_ROOT / "main.py"), *args]
    merged_overrides: Dict[str, Optional[str]] = {
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    }
    if env_overrides:
        merged_overrides.update(env_overrides)

    with clean_env_vars(merged_overrides) as env_dict:
        env_copy = dict(env_dict)

    return subprocess.run(
        cmd,
        input=stdin_text,
        text=True,
        capture_output=True,
        env=env_copy,
        cwd=str(cwd or PROJECT_ROOT),
        timeout=timeout,
    )
