"""Voice input/output module for Jarvis assistant.

Provides text-to-speech (TTS) and speech-to-text (STT) capabilities
with graceful fallback when hardware or libraries are unavailable.
"""

from __future__ import annotations

import logging
import threading
from typing import Optional

from .config import AppConfig
from .models import VoiceResult

logger = logging.getLogger(__name__)

_tts_engine = None
_tts_lock = threading.Lock()


def _get_tts_engine():
    """Lazily initialize the TTS engine."""
    global _tts_engine
    if _tts_engine is None:
        with _tts_lock:
            if _tts_engine is None:
                try:
                    import pyttsx3
                    _tts_engine = pyttsx3.init("sapi5")
                    voices = _tts_engine.getProperty("voices")
                    if voices:
                        _tts_engine.setProperty("voice", voices[0].id)
                    _tts_engine.setProperty("rate", 175)
                except Exception as exc:
                    logger.warning("TTS engine initialization failed: %s", exc)
                    _tts_engine = None
    return _tts_engine


def speak(text: str, config: Optional[AppConfig] = None) -> bool:
    """Speak the given text using TTS. Returns True on success."""
    if config and not config.voice_enabled:
        return False

    engine = _get_tts_engine()
    if engine is None:
        logger.info("TTS unavailable, skipping speech: %s", text[:80])
        return False

    try:
        with _tts_lock:
            engine.say(text)
            engine.runAndWait()
        return True
    except Exception as exc:
        logger.warning("TTS speak failed: %s", exc)
        return False


def listen(config: Optional[AppConfig] = None) -> VoiceResult:
    """Listen for speech input using the microphone. Returns a VoiceResult."""
    if config and not config.voice_enabled:
        return VoiceResult(ok=False, error="Voice input is disabled.")

    try:
        import speech_recognition as sr
    except ImportError:
        return VoiceResult(ok=False, error="speech_recognition library is not installed.")

    recognizer = sr.Recognizer()
    timeout = config.stt_timeout if config else 5.0
    phrase_limit = config.stt_phrase_limit if config else 8.0

    try:
        with sr.Microphone() as source:
            recognizer.adjust_for_ambient_noise(source, duration=0.5)
            audio = recognizer.listen(source, timeout=timeout, phrase_time_limit=phrase_limit)
    except sr.WaitTimeoutError:
        return VoiceResult(ok=False, error="Listening timed out. Please try again.")
    except OSError as exc:
        return VoiceResult(ok=False, error=f"Microphone not available: {exc}")
    except Exception as exc:
        return VoiceResult(ok=False, error=f"Audio capture failed: {exc}")

    try:
        text = recognizer.recognize_google(audio, language="en-in")
        return VoiceResult(ok=True, text=text)
    except sr.UnknownValueError:
        return VoiceResult(ok=False, error="Could not understand the audio. Please try again.")
    except sr.RequestError as exc:
        return VoiceResult(ok=False, error=f"Speech recognition service error: {exc}")
    except Exception as exc:
        return VoiceResult(ok=False, error=f"Speech recognition failed: {exc}")
