"""Deliver alerts by email (SMTP) and text (Twilio, or a free carrier email-to-text address)."""
import logging
import smtplib
import ssl
from email.message import EmailMessage

import requests

from .config import env

log = logging.getLogger(__name__)


def format_alert(a) -> tuple[str, str, str]:
    """Return (subject, long body, short SMS body)."""
    arrow = "BUY" if a.direction == "long" else "SHORT"
    pct_target = (a.target / a.entry - 1) * 100
    pct_stop = (a.stop / a.entry - 1) * 100
    subject = f"{arrow} {a.ticker} @ {a.entry:.2f} | conf {a.confidence:.0f}"
    body = (
        f"{arrow} {a.ticker}  ({a.setup})\n"
        f"Time:   {a.time} ET\n"
        f"Entry:  {a.entry:.2f}\n"
        f"Stop:   {a.stop:.2f} ({pct_stop:+.1f}%)\n"
        f"Target: {a.target:.2f} ({pct_target:+.1f}%)\n"
        f"Confidence: {a.confidence:.0f}/100 (technical {a.technical_score:.0f}, fundamental {a.fundamental_score:.0f})\n"
        f"Volume: {a.rel_volume:.1f}x normal, RSI {a.rsi:.0f}\n\n"
        f"Why: {a.reason}\n\n"
        "Information only, not financial advice. This app never places trades."
    )
    sms = f"{arrow} {a.ticker} {a.entry:.2f} stop {a.stop:.2f} tgt {a.target:.2f} conf {a.confidence:.0f}. {a.setup}"
    return subject, body, sms


def send_email(subject: str, body: str, to: str | None = None) -> None:
    host = env("SMTP_HOST", "smtp.gmail.com")
    port = int(env("SMTP_PORT", "465"))
    user, password = env("SMTP_USER"), env("SMTP_PASSWORD")
    to = to or env("ALERT_EMAIL_TO") or user
    if not (user and password and to):
        raise RuntimeError("Email not configured: set SMTP_USER, SMTP_PASSWORD and ALERT_EMAIL_TO")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, env("SMTP_FROM", user), to
    msg.set_content(body)
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=30) as s:
            s.login(user, password)
            s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=30) as s:
            s.starttls(context=ssl.create_default_context())
            s.login(user, password)
            s.send_message(msg)


def send_sms(text: str) -> None:
    """Twilio if configured; otherwise a carrier email-to-text address (SMS_GATEWAY_ADDRESS)."""
    sid, token = env("TWILIO_ACCOUNT_SID"), env("TWILIO_AUTH_TOKEN")
    from_, to = env("TWILIO_FROM"), env("ALERT_SMS_TO")
    if sid and token and from_ and to:
        r = requests.post(
            f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
            data={"From": from_, "To": to, "Body": text[:1500]},
            auth=(sid, token),
            timeout=30,
        )
        r.raise_for_status()
        return
    gateway = env("SMS_GATEWAY_ADDRESS")
    if gateway:
        send_email("", text[:160], to=gateway)
        return
    raise RuntimeError("Text not configured: set Twilio variables or SMS_GATEWAY_ADDRESS")


def deliver(alert, cfg: dict) -> list[str]:
    """Send an alert on every enabled channel. Returns the channels that worked."""
    subject, body, sms = format_alert(alert)
    sent = []
    if cfg["alerts"].get("email"):
        try:
            send_email(subject, body)
            sent.append("email")
        except Exception as e:
            log.error("email failed for %s: %s", alert.ticker, e)
    if cfg["alerts"].get("sms"):
        try:
            send_sms(sms)
            sent.append("sms")
        except Exception as e:
            log.error("text failed for %s: %s", alert.ticker, e)
    return sent
