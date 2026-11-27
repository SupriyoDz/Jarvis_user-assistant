"""Legacy compatibility shim; API keys are loaded externally via jarvis.config."""

from jarvis.config import load_config

api_data = load_config().llm_api_key
