from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class AssistantState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"
    ERROR = "error"

    def __str__(self) -> str:
        return self.value


@dataclass
class ActionResult:
    ok: bool
    action: str
    message: str
    data: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None


@dataclass
class LLMExtraction:
    intent: str
    parameters: Dict[str, Any] = field(default_factory=dict)
    extracted_values: Dict[str, Any] = field(default_factory=dict)
    answer: str = ""
    missing_fields: List[str] = field(default_factory=list)
    raw_text: str = ""


@dataclass
class LLMResult:
    ok: bool
    extraction: Optional[LLMExtraction] = None
    error: Optional[str] = None
    status_code: Optional[int] = None
    model_used: str = ""


@dataclass
class VoiceResult:
    ok: bool
    text: str = ""
    error: Optional[str] = None


@dataclass
class AssistantResponse:
    ok: bool
    state: AssistantState = AssistantState.IDLE
    reply: str = ""
    action: str = ""
    data: Dict[str, Any] = field(default_factory=dict)
    extracted_values: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    used_llm: bool = False

    def to_dict(self) -> Dict[str, Any]:
        payload = asdict(self)
        payload["state"] = (
            self.state.value
            if isinstance(self.state, AssistantState)
            else str(self.state)
        )
        return payload
