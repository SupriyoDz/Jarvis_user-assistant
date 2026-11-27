"""LLM integration module for Jarvis assistant.

Uses an OpenAI-compatible API to understand natural language, classify intents,
extract structured parameters, and generate conversational answers.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, Optional

from .config import AppConfig
from .models import LLMExtraction, LLMResult

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You are Jarvis, a smart personal assistant. Analyze the user's request and respond with a JSON object.

Available actions:
- "wikipedia": Look up a topic on Wikipedia. Parameters: {"query": "topic"}
- "youtube": Open or play something on YouTube. Parameters: {"query": "optional search term"}
- "google_search": Search Google for something. Parameters: {"query": "search term"}
- "spotify": Open Spotify. Parameters: {}
- "instagram": Open Instagram. Parameters: {}
- "whatsapp": Send a WhatsApp message. Parameters: {"number": "phone number", "message": "text"}
- "email": Send an email. Parameters: {"to": "recipient name or address", "content": "email body"}
- "time": Tell the current time. Parameters: {}
- "open_website": Open a website URL. Parameters: {"url": "https://..."}
- "chat": General conversation / question answering. Parameters: {}

Respond ONLY with valid JSON in this exact format:
{
  "intent": "<action name>",
  "parameters": {<action parameters>},
  "extracted_values": {<any data values extracted from the query>},
  "answer": "<natural language response to show the user>",
  "missing_fields": [<list of required but missing parameter names>]
}

If the user is just chatting or asking a question that doesn't match an action, use intent "chat" and put your answer in the "answer" field.
"""


def _build_messages(user_text: str) -> list:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_text},
    ]


def _parse_llm_json(raw: str) -> Dict[str, Any]:
    """Extract JSON from LLM response, handling markdown code fences."""
    text = raw.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        # Remove first and last line (fences)
        lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return json.loads(text)


_FALLBACK_STATUS_CODES = {404, 429, 502, 503, 504}
_DEFAULT_GEMINI_FALLBACKS = [
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite-preview",
    "gemini-3.8-flash",
]


def _get_candidate_models(config: AppConfig) -> list[str]:
    """Build an ordered, deduplicated list of models to try."""
    candidates: list[str] = []
    for model in [config.llm_model, *config.llm_fallback_models]:
        cleaned = (model or "").strip()
        if cleaned and cleaned not in candidates:
            candidates.append(cleaned)

    if "generativelanguage.googleapis.com" in (config.llm_base_url or ""):
        for model in _DEFAULT_GEMINI_FALLBACKS:
            if model not in candidates:
                candidates.append(model)

    return candidates


def _extract_error_message(resp: Any) -> str:
    """Extract a human-readable error message from dict or list JSON responses."""
    try:
        err_body = resp.json()
        if isinstance(err_body, list) and err_body:
            err_body = err_body[0]
        if isinstance(err_body, dict):
            err_obj = err_body.get("error")
            if isinstance(err_obj, dict) and err_obj.get("message"):
                return str(err_obj["message"])
            if err_body.get("message"):
                return str(err_body["message"])
    except Exception:
        pass
    return resp.text[:300]


def query_llm(user_text: str, config: AppConfig) -> LLMResult:
    """Send a natural-language query to the LLM and return structured results.

    Automatically falls back to alternative models when the primary model
    is overloaded (503/429), unavailable (404), or times out.
    """
    if not config.has_llm_key():
        return LLMResult(
            ok=False,
            error="LLM API key is not configured. Set JARVIS_LLM_API_KEY in your .env file.",
        )

    try:
        import requests
    except ImportError:
        return LLMResult(ok=False, error="The 'requests' library is required but not installed.")

    url = f"{config.llm_base_url.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {config.llm_api_key}",
        "Content-Type": "application/json",
    }
    messages = _build_messages(user_text)
    candidates = _get_candidate_models(config)
    last_error = "No LLM models configured."
    last_status: Optional[int] = None

    for idx, model in enumerate(candidates):
        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0.3,
            "max_tokens": 1024,
        }
        has_next = idx < len(candidates) - 1

        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=config.llm_timeout)
        except requests.exceptions.Timeout:
            last_error = f"LLM request timed out for model '{model}'."
            last_status = None
            if has_next:
                logger.warning("%s Trying fallback model...", last_error)
                continue
            return LLMResult(ok=False, error=last_error, status_code=None)
        except requests.exceptions.ConnectionError:
            return LLMResult(ok=False, error="Cannot reach the LLM server. Check your network and LLM_BASE_URL.", status_code=None)
        except Exception as exc:
            logger.exception("LLM request failed")
            return LLMResult(ok=False, error=f"LLM request error: {exc}", status_code=None)

        if resp.status_code != 200:
            err_msg = _extract_error_message(resp)
            last_error = f"LLM API error ({resp.status_code}) on '{model}': {err_msg}"
            last_status = resp.status_code
            if resp.status_code in _FALLBACK_STATUS_CODES and has_next:
                logger.warning("%s — switching to next model...", last_error)
                time.sleep(0.5)
                continue
            return LLMResult(ok=False, error=last_error, status_code=last_status)

        try:
            body = resp.json()
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            return LLMResult(ok=False, error=f"Unexpected LLM response format: {exc}", status_code=resp.status_code)

        try:
            parsed = _parse_llm_json(content)
        except (json.JSONDecodeError, ValueError):
            extraction = LLMExtraction(
                intent="chat",
                answer=content,
                raw_text=content,
            )
            return LLMResult(ok=True, extraction=extraction, status_code=200, model_used=model)

        extraction = LLMExtraction(
            intent=parsed.get("intent", "chat"),
            parameters=parsed.get("parameters", {}),
            extracted_values=parsed.get("extracted_values", {}),
            answer=parsed.get("answer", ""),
            missing_fields=parsed.get("missing_fields", []),
            raw_text=content,
        )
        return LLMResult(ok=True, extraction=extraction, status_code=200, model_used=model)

    return LLMResult(ok=False, error=last_error, status_code=last_status)
