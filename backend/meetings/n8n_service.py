"""
CedMeet -> n8n webhook dispatch.

When a booking is created or cancelled, CedMeet POSTs a signed JSON event to
``N8N_WEBHOOK_URL`` (the n8n Webhook node in
``n8n/cedmeet-booking-events.workflow.json``). The payload is HMAC-SHA256
signed with ``N8N_WEBHOOK_SECRET`` (header ``X-CedMeet-Signature``) so the
workflow can verify it came from CedMeet.

Dispatch is best-effort and never breaks the booking flow: if no webhook URL
is configured, or n8n is down, the error is logged and swallowed. Django's own
confirmation/cancellation emails are unaffected.
"""

import hashlib
import hmac
import json
import logging

import requests
from django.conf import settings

from .serializers import BookingSerializer

logger = logging.getLogger(__name__)


def _sign(body: bytes) -> str:
    secret = (getattr(settings, "N8N_WEBHOOK_SECRET", "") or "").encode()
    return hmac.new(secret, body, hashlib.sha256).hexdigest()


def notify_booking_event(booking, event: str) -> bool:
    """POST a booking event to n8n. Returns True when delivered."""
    url = getattr(settings, "N8N_WEBHOOK_URL", "") or ""
    if not url:
        return False
    payload = {
        "event": event,  # booking.created | booking.cancelled
        "source": "cedmeet",
        "booking": BookingSerializer(booking).data,
    }
    body = json.dumps(payload, default=str, separators=(",", ":")).encode()
    headers = {
        "Content-Type": "application/json",
        "X-CedMeet-Signature": _sign(body),
        "X-CedMeet-Event": event,
    }
    try:
        response = requests.post(url, data=body, headers=headers, timeout=5)
        if not response.ok:
            logger.warning("n8n webhook %s returned HTTP %s", event, response.status_code)
            return False
        return True
    except Exception:
        logger.exception("Failed to dispatch %s to n8n webhook", event)
        return False
