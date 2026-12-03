"""Sends alerts to a phone: ntfy push, iMessage text, and email. Use any or all of them.

Settings live in the "alerts" section of config.json:

    "alerts": {
      "ntfy_topic": "a-long-random-name",          push notification through the free ntfy app
      "imessage_to": ["+12505550123"],              text from this Mac's Messages app
      "email": {"to": ["you@example.com"], "username": "you@gmail.com", "password": "app password"}
    }
"""
import json
import smtplib
import subprocess
import urllib.request
from email.message import EmailMessage
from typing import List, Tuple

NTFY_PRIORITY = {"urgent": 5, "normal": 3, "low": 2}

IMESSAGE_SCRIPT = '''
on run argv
  tell application "Messages"
    set svc to 1st account whose service type = iMessage
    send (item 1 of argv) to participant (item 2 of argv) of svc
  end tell
end run
'''


def as_text(alert: dict) -> str:
    """One plain message: headline, details, and the link last so it is the tappable preview."""
    return "\n".join(part for part in (alert["title"], alert.get("body", ""), alert.get("url", "")) if part)


def ntfy_topics(settings: dict, alert: dict) -> List[str]:
    """Where a push goes. The main topic gets everything. A stock-only topic gets "in stock"
    alerts and nothing else, for people who do not need the warnings and summaries."""
    extra = settings.get("ntfy_stock_only_topics") or []
    extra = [extra] if isinstance(extra, str) else list(extra)
    topics = [settings["ntfy_topic"]] if settings.get("ntfy_topic") else []
    if alert.get("kind") == "stock":
        topics += [t for t in extra if t and t not in topics]
    return topics


def send_ntfy(settings: dict, alert: dict) -> None:
    errors = []
    for topic in ntfy_topics(settings, alert):
        payload = {"topic": topic, "title": alert["title"], "message": alert.get("body") or alert["title"],
                   "priority": NTFY_PRIORITY.get(alert.get("priority"), 3)}
        if alert.get("url"):
            payload["click"] = alert["url"]
        request = urllib.request.Request(settings.get("ntfy_server") or "https://ntfy.sh",
                                         data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(request, timeout=15).read()
        except Exception as error:  # noqa: BLE001 - still try the other topics
            errors.append(f"{type(error).__name__}: {error}")
    if errors:
        raise RuntimeError("; ".join(errors)[:180])


def send_imessage(settings: dict, alert: dict) -> None:
    recipients = settings["imessage_to"]
    for to in ([recipients] if isinstance(recipients, str) else recipients):
        res = subprocess.run(["/usr/bin/osascript", "-e", IMESSAGE_SCRIPT, as_text(alert), str(to).strip()],
                             capture_output=True, text=True, timeout=30)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or "Messages refused the text").strip()[:200])


def send_email(settings: dict, alert: dict) -> None:
    mail = settings["email"]
    to = [mail["to"]] if isinstance(mail["to"], str) else list(mail["to"])
    message = EmailMessage()
    message["Subject"] = alert["title"]
    message["From"] = mail.get("from") or mail["username"]
    message["To"] = ", ".join(to)
    message.set_content("\n\n".join(part for part in (alert.get("body", ""), alert.get("url", "")) if part) or alert["title"])
    with smtplib.SMTP_SSL(mail.get("smtp_host") or "smtp.gmail.com", int(mail.get("smtp_port") or 465), timeout=20) as smtp:
        smtp.login(mail["username"], mail["password"])
        smtp.send_message(message)


def channels(settings: dict) -> List[str]:
    """The alert channels that are filled in."""
    settings = settings or {}
    mail = settings.get("email") or {}
    return [name for name, on in (
        ("ntfy", bool(settings.get("ntfy_topic") or settings.get("ntfy_stock_only_topics"))),
        ("imessage", bool(settings.get("imessage_to"))),
        ("email", bool(mail.get("to") and mail.get("username") and mail.get("password"))),
    ) if on]


SENDERS = {"ntfy": send_ntfy, "imessage": send_imessage, "email": send_email}
# The daily summary and "can read it again" notes go to push only: nobody wants those as texts.
QUIET_KINDS = ("summary", "ok")


def send(settings: dict, alert: dict) -> List[Tuple[str, str]]:
    """Send one alert on every configured channel. Returns [(channel, '' or the error)]."""
    results = []
    active = channels(settings)
    for name in active:
        if alert.get("kind") in QUIET_KINDS and name != "ntfy" and "ntfy" in active:
            continue
        try:
            SENDERS[name](settings, alert)
            results.append((name, ""))
        except Exception as error:  # noqa: BLE001 - one channel failing must not stop the others
            results.append((name, f"{type(error).__name__}: {error}"[:200]))
    return results
