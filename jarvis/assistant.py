"""Core assistant engine that ties together LLM, actions, and voice.

Provides a single ``process_query`` entry point used by both the CLI
and the web UI.
"""

from __future__ import annotations

import logging
from typing import Optional

from .actions import execute_action
from .config import AppConfig, load_config
from .llm import query_llm
from .models import AssistantResponse, AssistantState

logger = logging.getLogger(__name__)

# Keyword-based fallback mapping (used when LLM is unavailable)
KEYWORD_INTENTS = {
    "wikipedia": "wikipedia",
    "youtube": "youtube",
    "spotify": "spotify",
    "instagram": "instagram",
    "google": "google_search",
    "search": "google_search",
    "whatsapp": "whatsapp",
    "email": "email",
    "time": "time",
}


def _keyword_fallback(query: str) -> tuple[str, dict]:
    """Simple keyword-based intent detection as fallback."""
    q = query.lower().strip()
    for keyword, intent in KEYWORD_INTENTS.items():
        if keyword in q:
            params = {}
            if intent == "wikipedia":
                params["query"] = q.replace("wikipedia", "").replace("search", "").strip()
            elif intent == "google_search":
                params["query"] = q.replace("search on google", "").replace("google search", "").replace("search", "").strip()
            elif intent == "youtube":
                cleaned = q.replace("play on youtube", "").replace("youtube", "").replace("open", "").strip()
                if cleaned:
                    params["query"] = cleaned
            return intent, params
    return "chat", {}


def process_query(
    query: str,
    config: Optional[AppConfig] = None,
    use_llm: bool = True,
) -> AssistantResponse:
    """Process a user query and return an AssistantResponse.

    1. If LLM is configured and ``use_llm`` is True, send the query to the LLM
       for intent classification and parameter extraction.
    2. Otherwise fall back to keyword matching.
    3. Execute the detected action and return the result.
    """
    if config is None:
        config = load_config()

    if not query or not query.strip():
        return AssistantResponse(
            ok=False,
            state=AssistantState.ERROR,
            reply="I didn't catch that. Could you please say something?",
            error="empty_query",
        )

    query = query.strip()
    used_llm = False
    intent = "chat"
    parameters = {}
    extracted_values = {}
    llm_answer = ""
    llm_error: Optional[str] = None

    # Try LLM first
    if use_llm and config.has_llm_key():
        llm_result = query_llm(query, config)
        if llm_result.ok and llm_result.extraction:
            used_llm = True
            intent = llm_result.extraction.intent
            parameters = llm_result.extraction.parameters
            extracted_values = llm_result.extraction.extracted_values
            llm_answer = llm_result.extraction.answer
        elif not llm_result.ok:
            llm_error = llm_result.error
            logger.warning("LLM query failed: %s — falling back to keywords", llm_error)

    # Keyword fallback
    if not used_llm:
        intent, parameters = _keyword_fallback(query)

    # Handle chat intent (no action to execute)
    if intent == "chat":
        if llm_error and not llm_answer:
            return AssistantResponse(
                ok=False,
                state=AssistantState.ERROR,
                reply=f"LLM connection failed: {llm_error}",
                action="chat",
                extracted_values=extracted_values,
                error=llm_error,
                used_llm=False,
            )
        reply = llm_answer if llm_answer else f"I'm not sure how to help with that. You said: \"{query}\""
        return AssistantResponse(
            ok=True,
            state=AssistantState.IDLE,
            reply=reply,
            action="chat",
            extracted_values=extracted_values,
            used_llm=used_llm,
        )

    # Execute the action
    result = execute_action(intent, parameters, config)

    reply = llm_answer if llm_answer else result.message

    return AssistantResponse(
        ok=result.ok,
        state=AssistantState.IDLE if result.ok else AssistantState.ERROR,
        reply=reply,
        action=result.action,
        data=result.data,
        extracted_values=extracted_values,
        error=result.error,
        used_llm=used_llm,
    )
