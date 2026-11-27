"""Jarvis CLI — Command-line interface for the assistant.

This is the original text/voice CLI. For the web UI, run app.py instead.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure project root is on path
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from jarvis.assistant import process_query
from jarvis.config import load_config
from jarvis.voice import listen, speak


def get_greeting() -> str:
    import datetime
    hour = datetime.datetime.now().hour
    if hour < 12:
        return "Good Morning!"
    elif hour < 18:
        return "Good Afternoon!"
    else:
        return "Good Evening!"


def main():
    config = load_config()
    greeting = get_greeting()
    bot = config.bot_name
    user = config.user_name

    print(f"\n{'='*50}")
    print(f"  {bot} — AI Personal Assistant v1.0.0")
    print(f"{'='*50}")
    print(f"\n{greeting}")

    speak(f"{greeting} I am {bot}. How may I assist you, {user}?", config)

    llm_note = f"LLM: {config.llm_model}" if config.has_llm_key() else "LLM: Not configured (keyword mode)"
    voice_note = "Voice: Enabled" if config.voice_enabled else "Voice: Disabled"
    print(f"  {llm_note}  |  {voice_note}")
    print(f"\nType your query or say 'stop' to exit.\n")

    while True:
        # Get input via voice or text
        if config.voice_enabled:
            print("🎤 Listening... (or type below and press Enter)")
            voice_result = listen(config)
            if voice_result.ok and voice_result.text:
                query = voice_result.text
                print(f"  You said: {query}")
            else:
                # Fall back to text input
                try:
                    query = input(f"  {user}: ").strip()
                except (EOFError, KeyboardInterrupt):
                    break
        else:
            try:
                query = input(f"  {user}: ").strip()
            except (EOFError, KeyboardInterrupt):
                break

        if not query:
            continue

        if query.lower() in ("stop", "exit", "quit", "bye"):
            speak("Goodbye! Have a great day.", config)
            print(f"\n  {bot}: Goodbye! 👋\n")
            break

        # Process through the assistant engine
        response = process_query(query, config=config)

        # Display response
        print(f"\n  {bot}: {response.reply}")

        # Show data if available
        if response.data:
            print(f"  📊 Data: {response.data}")
        if response.extracted_values:
            print(f"  🔍 Values: {response.extracted_values}")
        if response.error:
            print(f"  ⚠️  Error: {response.error}")

        # Show badges
        badges = []
        if response.used_llm:
            badges.append("AI")
        if response.action and response.action != "chat":
            badges.append(response.action)
        if badges:
            print(f"  [{' | '.join(badges)}]")

        print()

        # Speak the reply
        speak(response.reply, config)


if __name__ == "__main__":
    main()
