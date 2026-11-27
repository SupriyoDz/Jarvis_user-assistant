# Jarvis — AI Personal Assistant

A professional, LLM-powered personal assistant with a clean web UI, voice support, and modular action system.

![Python 3.9+](https://img.shields.io/badge/Python-3.9+-blue)
![Flask](https://img.shields.io/badge/Flask-Web_UI-green)
![OpenAI Compatible](https://img.shields.io/badge/LLM-OpenAI_Compatible-orange)

## ✨ Features

- **🤖 LLM-Powered Intelligence** — Uses any OpenAI-compatible API (GPT-4o, Claude, local Ollama, etc.) to understand natural language and extract structured data
- **🌐 Professional Web UI** — Modern, responsive interface with dark/light themes, real-time status indicators, and data visualization
- **🎤 Voice Input/Output** — Speech-to-text and text-to-speech support with graceful fallback
- **📚 Smart Actions** — Wikipedia lookup, Google search, YouTube, Spotify, Instagram, WhatsApp messaging, email, and more
- **⚡ Keyword Fallback** — Works even without LLM configured using keyword-based intent matching
- **🔒 Secure Config** — All credentials loaded from `.env` file, never hardcoded

## 🚀 Quick Start

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure

Copy `.env.example` to `.env` and fill in your settings:

```bash
cp .env.example .env
```

Key settings:
- `JARVIS_LLM_API_KEY` — Your OpenAI API key (or compatible provider)
- `JARVIS_LLM_BASE_URL` — API endpoint (default: `https://api.openai.com/v1`)
- `JARVIS_LLM_MODEL` — Model name (default: `gpt-4o-mini`)
- `JARVIS_SMTP_USER` / `JARVIS_SMTP_PASSWORD` — For email functionality
- `JARVIS_VOICE_ENABLED` — Enable/disable voice (`true`/`false`)

### 3. Run

**Web UI (Recommended):**
```bash
python app.py
```
Then open [http://localhost:5000](http://localhost:5000) in your browser.

**CLI Mode:**
```bash
python main.py
```

## 📁 Project Structure

```
Jarvis_user-assistant/
├── app.py                  # Flask web server
├── main.py                 # CLI interface
├── requirements.txt        # Python dependencies
├── .env.example            # Configuration template
├── jarvis/
│   ├── __init__.py         # Package exports
│   ├── config.py           # Configuration & .env parsing
│   ├── models.py           # Data models & types
│   ├── llm.py              # LLM integration (OpenAI-compatible)
│   ├── actions.py          # Action handlers (Wikipedia, YouTube, etc.)
│   ├── assistant.py        # Core assistant engine
│   └── voice.py            # Voice I/O (TTS & STT)
├── templates/
│   └── index.html          # Web UI template
└── static/
    ├── css/style.css       # Professional stylesheet
    └── js/app.js           # Frontend JavaScript
```

## 🤖 How It Works

1. **User sends a query** (text or voice)
2. **LLM analyzes** the query and returns structured JSON with intent, parameters, and a natural language answer
3. **Action engine** dispatches to the appropriate handler based on the detected intent
4. **Response** is displayed in the UI with any retrieved data/values
5. **Voice output** speaks the response (if enabled)

If no LLM is configured, the system falls back to keyword-based intent detection.

## 🔧 Supported Actions

| Action | Trigger Examples | What It Does |
|--------|-----------------|--------------|
| Time | "What time is it?" | Shows current time |
| Wikipedia | "Tell me about quantum physics" | Searches Wikipedia |
| Google Search | "Search for Python tutorials" | Opens Google search |
| YouTube | "Play lo-fi music on YouTube" | Plays/opens YouTube |
| Spotify | "Open Spotify" | Opens Spotify |
| Instagram | "Open Instagram" | Opens Instagram |
| WhatsApp | "Send a WhatsApp message" | Sends a message |
| Email | "Email John about the meeting" | Sends email via SMTP |
| Chat | Any general question | LLM-powered conversation |

## License

MIT
