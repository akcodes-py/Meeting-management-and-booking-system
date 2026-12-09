"""
Email service — Google Calendar-style Gmail notifications.

Sends HTML + plain-text emails with a .ics calendar attachment so Gmail
shows "Add to Google Calendar / Yes / No" actions, just like Google Calendar.

Covered events:
  - Booking confirmed  -> invitee + host
  - Booking cancelled  -> invitee + host
  - Booking reminder   -> invitee + host (called from reminders_due / cron / n8n)

Provider is fully configurable via Django email settings (SMTP Gmail in prod,
console backend in dev). Failures are logged but never crash the booking flow.
"""

import logging
from datetime import datetime, timezone as dt_timezone
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils import timezone as django_timezone

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _host_tz(booking):
    try:
        return ZoneInfo(booking.event_type.user.timezone or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def _format_when(booking):
    """Human readable 'Tuesday, September 30, 2026 · 10:00 AM – 10:30 AM (Asia/Kolkata)'."""
    tz = _host_tz(booking)
    tz_name = getattr(booking.event_type.user, "timezone", "UTC") or "UTC"
    try:
        start = booking.start_time.astimezone(tz)
        end = booking.end_time.astimezone(tz)
    except Exception:
        start, end = booking.start_time, booking.end_time
    date_part = start.strftime("%A, %B %d, %Y")
    time_part = f"{start.strftime('%I:%M %p').lstrip('0')} – {end.strftime('%I:%M %p').lstrip('0')}"
    return f"{date_part} · {time_part} ({tz_name})"


def _format_when_short(booking):
    tz = _host_tz(booking)
    try:
        start = booking.start_time.astimezone(tz)
    except Exception:
        start = booking.start_time
    return start.strftime("%a, %b %d · %I:%M %p").lstrip("0").replace(" 0", " ")


def _ctx(booking):
    event_type = booking.event_type
    host = event_type.user
    location = event_type.location or "Google Meet"
    return {
        "title": event_type.title,
        "host_name": getattr(host, "name", "") or "Host",
        "host_email": getattr(host, "email", ""),
        "invitee_name": booking.invitee_name,
        "invitee_email": booking.invitee_email,
        "when": _format_when(booking),
        "when_short": _format_when_short(booking),
        "location": location,
        "meet_link": booking.meet_link or "",
        "booking_id": booking.id,
        "token": booking.cancellation_token or "",
        "frontend_url": getattr(settings, "FRONTEND_URL", "") or "",
        "from_email": getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@example.com"),
    }


def _escape(s):
    return (
        str(s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


# ---------------------------------------------------------------------------
# ICS calendar attachment (makes Gmail show Add-to-calendar actions)
# ---------------------------------------------------------------------------

def _to_utc_str(dt):
    try:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=dt_timezone.utc)
        else:
            dt = dt.astimezone(dt_timezone.utc)
    except Exception:
        dt = django_timezone.now()
    return dt.strftime("%Y%m%dT%H%M%SZ")


def _build_ics(booking, method="REQUEST", status="CONFIRMED"):
    """Minimal RFC5546 VEVENT so Gmail / Outlook render a calendar invite."""
    c = _ctx(booking)
    now = django_timezone.now()
    uid = f"booking-{booking.id}-{booking.cancellation_token or 'no-token'}@cedmeet.local"
    description = (
        f"{c['title']} with {c['host_name']}\\n"
        f"When: {c['when']}\\n"
        f"Guest: {c['invitee_name']} <{c['invitee_email']}>\\n"
        + (f"Meet: {c['meet_link']}\\n" if c["meet_link"] else "")
        + (f"Cancellation token: {c['token']}\\n" if c["token"] else "")
    )
    lines = [
        "BEGIN:VCALENDAR",
        "PRODID:-//CedMeet//EN",
        "VERSION:2.0",
        "CALSCALE:GREGORIAN",
        f"METHOD:{method}",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{_to_utc_str(now)}",
        f"DTSTART:{_to_utc_str(booking.start_time)}",
        f"DTEND:{_to_utc_str(booking.end_time)}",
        f"SUMMARY:{c['title']} with {c['host_name']}",
        f"DESCRIPTION:{description}",
        f"LOCATION:{c['meet_link'] or c['location']}",
        f"ORGANIZER;CN={c['host_name']}:mailto:{c['host_email']}",
        f"ATTENDEE;CN={c['invitee_name']};RSVP=TRUE:mailto:{c['invitee_email']}",
        f"STATUS:{status}",
        "SEQUENCE:1" if status == "CONFIRMED" else "SEQUENCE:2",
    ]
    if c["meet_link"]:
        lines.append(f"URL:{c['meet_link']}")
    lines += ["END:VEVENT", "END:VCALENDAR"]
    # ICS spec wants CRLF
    return "\r\n".join(lines)


# ---------------------------------------------------------------------------
# Low-level sender
# ---------------------------------------------------------------------------

def _send(to_email, subject, text_body, html_body=None, ics_content=None):
    if not to_email:
        return
    try:
        msg = EmailMultiAlternatives(
            subject, text_body, settings.DEFAULT_FROM_EMAIL, [to_email]
        )
        if html_body:
            msg.attach_alternative(html_body, "text/html")
        if ics_content:
            msg.attach("invite.ics", ics_content, "text/calendar")
        msg.send(fail_silently=False)
    except Exception:
        logger.exception("Failed to send email to %s", to_email)


# ---------------------------------------------------------------------------
# Google-style HTML layout
# ---------------------------------------------------------------------------

def _html_shell(badge, badge_color, title, intro, rows_html, cta_html="", footer_html=""):
    return f"""\
<html><body style="margin:0;padding:0;background:#f1f3f4;font-family:Roboto,Arial,sans-serif;">
<div style="max-width:600px;margin:24px auto;background:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #dadce0;">
  <div style="background:{badge_color};color:#fff;padding:18px 24px;font-size:15px;font-weight:600;">{_escape(badge)}</div>
  <div style="padding:24px;">
    <div style="font-size:20px;font-weight:600;color:#202124;margin-bottom:8px;">{_escape(title)}</div>
    <div style="font-size:14px;color:#5f6368;margin-bottom:16px;">{intro}</div>
    <table style="width:100%;border-collapse:collapse;font-size:14px;color:#202124;">
      {rows_html}
    </table>
    {cta_html}
  </div>
  <div style="padding:16px 24px;background:#f8f9fa;font-size:12px;color:#80868b;border-top:1px solid #dadce0;">{footer_html}</div>
</div>
</body></html>"""


def _row(label, value):
    return (
        '<tr><td style="padding:8px 12px 8px 0;color:#5f6368;white-space:nowrap;'
        f'vertical-align:top;width:110px;">{_escape(label)}</td>'
        f'<td style="padding:8px 0;">{value}</td></tr>'
    )


def _rows_for_booking(c, kind="confirmed"):
    meet = (
        f'<a href="{_escape(c["meet_link"])}" style="color:#1a73e8;">{_escape(c["meet_link"])}</a>'
        if c["meet_link"]
        else _escape("See your calendar invite")
    )
    rows = _row("📅 When", _escape(c["when"]))
    rows += _row("📍 Where", _escape(c["location"]))
    rows += _row("👤 Host", f"{_escape(c['host_name'])} &lt;{_escape(c['host_email'])}&gt;")
    rows += _row("🧑 Guest", f"{_escape(c['invitee_name'])} &lt;{_escape(c['invitee_email'])}&gt;")
    rows += _row("🎥 Meet link", meet)
    return rows


def _cta_join(c):
    if not c["meet_link"]:
        return ""
    return (
        '<div style="margin:20px 0 4px;">'
        f'<a href="{_escape(c["meet_link"])}" '
        'style="display:inline-block;background:#1a73e8;color:#fff;text-decoration:none;'
        'padding:12px 24px;border-radius:24px;font-weight:600;font-size:14px;">Join Google Meet</a>'
        "</div>"
    )


# ---------------------------------------------------------------------------
# Public API — confirmation / cancellation / reminder (invitee + host)
# ---------------------------------------------------------------------------

def send_booking_confirmation(booking):
    """Notify invitee AND host that a meeting was scheduled (Google-style)."""
    # select_related may not have run — be defensive
    try:
        booking.event_type
        booking.event_type.user
    except Exception:
        pass
    c = _ctx(booking)
    ics = _build_ics(booking, method="REQUEST", status="CONFIRMED")

    # ---- Invitee ----
    subject_guest = f"Invitation: {c['title']} @ {c['when_short']}"
    text_guest = (
        f"Hi {c['invitee_name']},\n\n"
        f"Your meeting \"{c['title']}\" with {c['host_name']} is confirmed.\n\n"
        f"When: {c['when']}\n"
        f"Where: {c['location']}\n"
        f"Host: {c['host_name']} <{c['host_email']}>\n"
        + (f"Join: {c['meet_link']}\n" if c["meet_link"] else "")
        + f"\nA calendar invite (.ics) is attached — open it to add to Google Calendar.\n"
        + (f"\nCancellation token (keep safe): {c['token']}\n" if c["token"] else "")
        + "\nThanks!\n"
    )
    html_guest = _html_shell(
        "✅ Meeting confirmed",
        "#1a73e8",
        c["title"],
        f"Hi {_escape(c['invitee_name'])}, your meeting with <b>{_escape(c['host_name'])}</b> is booked.",
        _rows_for_booking(c),
        _cta_join(c),
        (
            "A calendar invite (<b>invite.ics</b>) is attached — open it to add to Google Calendar. "
            + (f"Cancellation token: <code>{_escape(c['token'])}</code>" if c["token"] else "")
        ),
    )
    _send(c["invitee_email"], subject_guest, text_guest, html_guest, ics)

    # ---- Host ----
    subject_host = f"New booking: {c['title']} with {c['invitee_name']} @ {c['when_short']}"
    text_host = (
        f"Hi {c['host_name']},\n\n"
        f"{c['invitee_name']} <{c['invitee_email']}> just booked \"{c['title']}\".\n\n"
        f"When: {c['when']}\n"
        f"Where: {c['location']}\n"
        + (f"Join: {c['meet_link']}\n" if c["meet_link"] else "")
        + "\nThe event was added to your Google Calendar with a Meet link.\n"
    )
    html_host = _html_shell(
        "📩 New booking received",
        "#188038",
        f"{c['title']} — {c['invitee_name']}",
        f"<b>{_escape(c['invitee_name'])}</b> (&lt;{_escape(c['invitee_email'])}&gt;) just booked your event.",
        _rows_for_booking(c),
        _cta_join(c),
        "The event was added to your Google Calendar with a Meet link.",
    )
    _send(c["host_email"], subject_host, text_host, html_host, ics)


def send_booking_cancellation(booking):
    """Notify invitee AND host that a meeting was cancelled."""
    c = _ctx(booking)
    ics = _build_ics(booking, method="CANCEL", status="CANCELLED")

    subject_guest = f"Cancelled: {c['title']} @ {c['when_short']}"
    text_guest = (
        f"Hi {c['invitee_name']},\n\n"
        f"Your meeting \"{c['title']}\" with {c['host_name']} was cancelled.\n\n"
        f"When was: {c['when']}\n"
        f"The calendar event was removed. Sorry for any inconvenience.\n"
    )
    html_guest = _html_shell(
        "❌ Meeting cancelled",
        "#d93025",
        c["title"],
        f"Hi {_escape(c['invitee_name'])}, this meeting was cancelled and removed from the calendar.",
        _rows_for_booking(c),
        "",
        "If this was a mistake, please book a new slot from the host's booking link.",
    )
    _send(c["invitee_email"], subject_guest, text_guest, html_guest, ics)

    subject_host = f"Cancelled: {c['title']} with {c['invitee_name']}"
    text_host = (
        f"Hi {c['host_name']},\n\n"
        f"The booking \"{c['title']}\" with {c['invitee_name']} <{c['invitee_email']}> "
        f"scheduled for {c['when']} was cancelled.\n"
        f"The Google Calendar event was deleted.\n"
    )
    html_host = _html_shell(
        "❌ Booking cancelled",
        "#d93025",
        f"{c['title']} — {c['invitee_name']}",
        "This booking was cancelled and the calendar event deleted.",
        _rows_for_booking(c),
        "",
        "The slot is now free for other invitees.",
    )
    _send(c["host_email"], subject_host, text_host, html_host, ics)


def send_booking_reminder(booking):
    """Reminder to invitee AND host that a meeting is starting soon."""
    c = _ctx(booking)
    ics = _build_ics(booking, method="REQUEST", status="CONFIRMED")

    subject_guest = f"Reminder: {c['title']} @ {c['when_short']} — starting soon"
    text_guest = (
        f"Hi {c['invitee_name']},\n\n"
        f"Reminder: your meeting \"{c['title']}\" with {c['host_name']} is coming up.\n\n"
        f"When: {c['when']}\n"
        f"Where: {c['location']}\n"
        + (f"Join: {c['meet_link']}\n" if c["meet_link"] else "")
        + "\nSee you there!\n"
    )
    html_guest = _html_shell(
        "⏰ Reminder — starting soon",
        "#f9ab00",
        c["title"],
        f"Hi {_escape(c['invitee_name'])}, your meeting with <b>{_escape(c['host_name'])}</b> is coming up.",
        _rows_for_booking(c),
        _cta_join(c),
        "Please join on time. Reply to the host if you need to reschedule.",
    )
    _send(c["invitee_email"], subject_guest, text_guest, html_guest, ics)

    subject_host = f"Reminder: {c['title']} with {c['invitee_name']} @ {c['when_short']}"
    text_host = (
        f"Hi {c['host_name']},\n\n"
        f"Reminder: \"{c['title']}\" with {c['invitee_name']} <{c['invitee_email']}> "
        f"starts at {c['when']}.\n"
        + (f"Join: {c['meet_link']}\n" if c["meet_link"] else "")
    )
    html_host = _html_shell(
        "⏰ Reminder — upcoming meeting",
        "#f9ab00",
        f"{c['title']} — {c['invitee_name']}",
        "This meeting starts soon.",
        _rows_for_booking(c),
        _cta_join(c),
        "",
    )
    _send(c["host_email"], subject_host, text_host, html_host, ics)
