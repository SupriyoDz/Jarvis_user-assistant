"""Jarvis Web UI — Flask-based professional assistant interface.

Run with: python app.py
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
from pathlib import Path

from flask import Flask, jsonify, render_template, request

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from jarvis.assistant import process_query
from jarvis.config import load_config
from jarvis.models import AssistantState
from jarvis.voice import listen, speak

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

app = Flask(__name__, template_folder="templates", static_folder="static")
app.config["JSON_SORT_KEYS"] = False

# Load config once at startup
_config = load_config()


@app.route("/")
def index():
    return render_template("index.html", config=_config)


@app.route("/api/chat", methods=["POST"])
def api_chat():
    """Process a text query and return the assistant response."""
    data = request.get_json(silent=True) or {}
    query = data.get("query", "").strip()

    if not query:
        return jsonify({"ok": False, "error": "No query provided", "reply": "Please type or say something."}), 400

    try:
        response = process_query(query, config=_config)
        result = response.to_dict()

        # Speak the reply if voice is enabled
        if _config.voice_enabled and response.reply:
            threading.Thread(target=speak, args=(response.reply, _config), daemon=True).start()

        return jsonify(result)
    except Exception as exc:
        logger.exception("Error processing query")
        return jsonify({"ok": False, "error": str(exc), "reply": "Something went wrong. Please try again."}), 500


@app.route("/api/voice", methods=["POST"])
def api_voice():
    """Listen for voice input and return the transcribed text."""
    try:
        result = listen(config=_config)
        return jsonify({"ok": result.ok, "text": result.text, "error": result.error})
    except Exception as exc:
        logger.exception("Voice input error")
        return jsonify({"ok": False, "text": "", "error": str(exc)}), 500


@app.route("/api/status", methods=["GET"])
def api_status():
    """Return assistant status and config summary."""
    return jsonify({
        "ok": True,
        "version": "1.0.0",
        "bot_name": _config.bot_name,
        "user_name": _config.user_name,
        "llm_configured": _config.has_llm_key(),
        "llm_model": _config.llm_model,
        "voice_enabled": _config.voice_enabled,
        "smtp_configured": _config.has_smtp_credentials(),
    })


if __name__ == "__main__":
    port = int(os.environ.get("JARVIS_PORT", 5000))
    print(f"\n✨ Jarvis Assistant v1.0.0")
    print(f"🌐 Open http://localhost:{port} in your browser")
    print(f"🤖 LLM: {'Configured (' + _config.llm_model + ')' if _config.has_llm_key() else 'Not configured — using keyword mode'}")
    print(f"🎤 Voice: {'Enabled' if _config.voice_enabled else 'Disabled'}")
    print()
    app.run(host="0.0.0.0", port=port, debug=False)
