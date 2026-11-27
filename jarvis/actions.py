"""Action handlers for Jarvis assistant.

Each action function takes the config and parameters dict, performs the action,
and returns an ActionResult.
"""

from __future__ import annotations

import datetime
import logging
import smtplib
import webbrowser
from typing import Any, Dict

from .config import AppConfig
from .models import ActionResult

logger = logging.getLogger(__name__)


def action_time(**_kwargs: Any) -> ActionResult:
    """Return the current time formatted nicely."""
    now = datetime.datetime.now()
    time_str = now.strftime("%I:%M %p")
    return ActionResult(
        ok=True,
        action="time",
        message=f"The current time is {time_str}",
        data={"time": time_str, "hour": now.hour, "minute": now.minute},
    )


def action_wikipedia(query: str = "", **_kwargs: Any) -> ActionResult:
    """Look up a topic on Wikipedia and return a summary."""
    if not query or not query.strip():
        return ActionResult(ok=False, action="wikipedia", message="Please provide a topic to search on Wikipedia.", error="empty_query")

    try:
        import wikipedia
    except ImportError:
        return ActionResult(ok=False, action="wikipedia", message="Wikipedia library is not installed.", error="missing_dependency")

    try:
        # Clean the query
        clean_query = query.replace("wikipedia", "").replace("Wikipedia", "").strip()
        if not clean_query:
            clean_query = query.strip()
        results = wikipedia.summary(clean_query, sentences=3)
        return ActionResult(
            ok=True,
            action="wikipedia",
            message=f"According to Wikipedia: {results}",
            data={"query": clean_query, "summary": results},
        )
    except wikipedia.exceptions.DisambiguationError as e:
        options = e.options[:5] if e.options else []
        return ActionResult(
            ok=False,
            action="wikipedia",
            message=f"Multiple results found. Did you mean: {', '.join(options)}?",
            data={"suggestions": options},
            error="disambiguation",
        )
    except wikipedia.exceptions.PageError:
        return ActionResult(ok=False, action="wikipedia", message=f"No Wikipedia page found for '{query}'.", error="not_found")
    except Exception as exc:
        logger.exception("Wikipedia lookup failed")
        return ActionResult(ok=False, action="wikipedia", message=f"Wikipedia search failed: {exc}", error="exception")


def action_google_search(query: str = "", **_kwargs: Any) -> ActionResult:
    """Search Google for a query."""
    if not query or not query.strip():
        return ActionResult(ok=False, action="google_search", message="Please provide something to search for.", error="empty_query")

    try:
        import pywhatkit
        pywhatkit.search(query)
        return ActionResult(
            ok=True,
            action="google_search",
            message=f"Searching Google for: {query}",
            data={"query": query},
        )
    except Exception as exc:
        # Fallback to webbrowser
        try:
            import urllib.parse
            url = f"https://www.google.com/search?q={urllib.parse.quote_plus(query)}"
            webbrowser.open(url)
            return ActionResult(
                ok=True,
                action="google_search",
                message=f"Searching Google for: {query}",
                data={"query": query, "url": url},
            )
        except Exception as exc2:
            return ActionResult(ok=False, action="google_search", message=f"Google search failed: {exc2}", error="exception")


def action_youtube(query: str = "", **_kwargs: Any) -> ActionResult:
    """Open YouTube or play a specific video."""
    if query and query.strip():
        try:
            import pywhatkit
            pywhatkit.playonyt(query)
            return ActionResult(
                ok=True,
                action="youtube",
                message=f"Playing on YouTube: {query}",
                data={"query": query},
            )
        except Exception:
            url = f"https://www.youtube.com/results?search_query={query.replace(' ', '+')}"
            webbrowser.open(url)
            return ActionResult(ok=True, action="youtube", message=f"Searching YouTube for: {query}", data={"query": query, "url": url})
    else:
        webbrowser.open("https://www.youtube.com")
        return ActionResult(ok=True, action="youtube", message="Opening YouTube.", data={"url": "https://www.youtube.com"})


def action_spotify(**_kwargs: Any) -> ActionResult:
    """Open Spotify."""
    webbrowser.open("https://open.spotify.com")
    return ActionResult(ok=True, action="spotify", message="Opening Spotify.", data={"url": "https://open.spotify.com"})


def action_instagram(**_kwargs: Any) -> ActionResult:
    """Open Instagram."""
    webbrowser.open("https://www.instagram.com")
    return ActionResult(ok=True, action="instagram", message="Opening Instagram.", data={"url": "https://www.instagram.com"})


def action_open_website(url: str = "", **_kwargs: Any) -> ActionResult:
    """Open a specified website URL."""
    if not url or not url.strip():
        return ActionResult(ok=False, action="open_website", message="No URL provided.", error="empty_url")
    clean_url = url.strip()
    if not clean_url.startswith(("http://", "https://")):
        clean_url = "https://" + clean_url
    webbrowser.open(clean_url)
    return ActionResult(ok=True, action="open_website", message=f"Opening {clean_url}", data={"url": clean_url})


def action_whatsapp(number: str = "", message: str = "", config: AppConfig | None = None, **_kwargs: Any) -> ActionResult:
    """Send a WhatsApp message."""
    if not number or not number.strip():
        return ActionResult(ok=False, action="whatsapp", message="Please provide a phone number.", error="missing_number")
    if not message or not message.strip():
        return ActionResult(ok=False, action="whatsapp", message="Please provide a message to send.", error="missing_message")

    try:
        import pywhatkit
        clean_number = str(number).strip()
        if config and not clean_number.startswith("+"):
            clean_number = f"{config.default_country_code}{clean_number}"
        pywhatkit.sendwhatmsg_instantly(clean_number, message)
        return ActionResult(
            ok=True,
            action="whatsapp",
            message=f"WhatsApp message sent to {clean_number}.",
            data={"number": clean_number, "message": message},
        )
    except Exception as exc:
        return ActionResult(ok=False, action="whatsapp", message=f"Failed to send WhatsApp message: {exc}", error="exception")


def action_email(to: str = "", content: str = "", config: AppConfig | None = None, **_kwargs: Any) -> ActionResult:
    """Send an email via SMTP."""
    if config is None:
        return ActionResult(ok=False, action="email", message="Configuration not available.", error="no_config")
    if not config.has_smtp_credentials():
        return ActionResult(ok=False, action="email", message="SMTP credentials are not configured. Set them in your .env file.", error="no_credentials")

    # Resolve recipient
    recipient = to.strip() if to else ""
    if not recipient:
        return ActionResult(ok=False, action="email", message="No recipient specified.", error="missing_recipient")

    # Check if 'to' is a contact name
    if "@" not in recipient:
        contact_email = config.contacts.get(recipient.lower(), "")
        if contact_email:
            recipient = contact_email
        elif config.default_email_to:
            recipient = config.default_email_to
        else:
            return ActionResult(
                ok=False,
                action="email",
                message=f"No email address found for '{to}'. Add them to JARVIS_CONTACTS_JSON.",
                error="unknown_contact",
            )

    if not content or not content.strip():
        return ActionResult(ok=False, action="email", message="No email content provided.", error="missing_content")

    try:
        with smtplib.SMTP(config.smtp_host, config.smtp_port) as server:
            server.ehlo()
            server.starttls()
            server.login(config.smtp_user, config.smtp_password)
            # Build a proper email message
            email_msg = f"Subject: Message from Jarvis\n\n{content}"
            server.sendmail(config.smtp_user, recipient, email_msg)
        return ActionResult(
            ok=True,
            action="email",
            message=f"Email sent to {recipient}.",
            data={"to": recipient, "content": content},
        )
    except smtplib.SMTPAuthenticationError:
        return ActionResult(ok=False, action="email", message="SMTP authentication failed. Check your credentials.", error="auth_failed")
    except Exception as exc:
        logger.exception("Email send failed")
        return ActionResult(ok=False, action="email", message=f"Failed to send email: {exc}", error="exception")


# Action registry mapping intent names to handler functions
ACTION_REGISTRY: Dict[str, Any] = {
    "time": action_time,
    "wikipedia": action_wikipedia,
    "google_search": action_google_search,
    "youtube": action_youtube,
    "spotify": action_spotify,
    "instagram": action_instagram,
    "open_website": action_open_website,
    "whatsapp": action_whatsapp,
    "email": action_email,
}


def execute_action(intent: str, parameters: Dict[str, Any], config: AppConfig) -> ActionResult:
    """Look up and execute an action by intent name."""
    handler = ACTION_REGISTRY.get(intent)
    if handler is None:
        return ActionResult(
            ok=False,
            action=intent,
            message=f"Unknown action: {intent}",
            error="unknown_action",
        )
    try:
        return handler(config=config, **parameters)
    except TypeError as exc:
        logger.warning("Action %s parameter error: %s", intent, exc)
        return handler(config=config)
    except Exception as exc:
        logger.exception("Action %s failed", intent)
        return ActionResult(ok=False, action=intent, message=f"Action failed: {exc}", error="exception")
