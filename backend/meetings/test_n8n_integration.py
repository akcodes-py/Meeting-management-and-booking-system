"""Tests for the CedMeet <-> n8n integration (service token + webhook)."""

import hashlib
import hmac
import json
import secrets
from datetime import timedelta
from unittest import mock

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import User
from calendar_integration import services as google_services
from calendar_integration.models import CalendarConnection

from . import n8n_service
from .models import Booking, EventType


def make_booking(email="host@example.com", username="host", start_offset_hours=2):
    user = User.objects.create_user(
        email=email, password="pass12345", name="Host", username=username
    )
    event_type = EventType.objects.create(
        user=user, slug="intro", title="Intro Call", duration=30
    )
    start = timezone.now() + timedelta(hours=start_offset_hours)
    return Booking.objects.create(
        event_type=event_type,
        invitee_name="Jane",
        invitee_email="jane@example.com",
        start_time=start,
        end_time=start + timedelta(minutes=30),
        status=Booking.Status.CONFIRMED,
        cancellation_token=secrets.token_urlsafe(32),
    )


class FakeResponse:
    def __init__(self, ok=True, status_code=200, data=None):
        self.ok = ok
        self.status_code = status_code
        self._data = data or {}

    def json(self):
        return self._data


@override_settings(N8N_SERVICE_TOKEN="test-service-token")
class N8nRemindersDueTests(APITestCase):
    url = "/api/v1/integrations/n8n/reminders-due/"

    def test_service_token_claims_all_hosts(self):
        make_booking()
        make_booking(email="other@example.com", username="other")
        res = self.client.post(
            self.url, {}, format="json",
            HTTP_X_CEDMEET_SERVICE_TOKEN="test-service-token",
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.data["bookings"]), 2)
        self.assertEqual(res.data["bookings"][0]["event_title"], "Intro Call")
        # Second claim returns nothing (already marked reminded).
        res2 = self.client.post(
            self.url, {}, format="json",
            HTTP_X_CEDMEET_SERVICE_TOKEN="test-service-token",
        )
        self.assertEqual(res2.data["bookings"], [])

    def test_missing_or_wrong_token_is_401(self):
        make_booking()
        self.assertEqual(self.client.post(self.url, {}, format="json").status_code, 401)
        res = self.client.post(
            self.url, {}, format="json", HTTP_X_CEDMEET_SERVICE_TOKEN="wrong"
        )
        self.assertEqual(res.status_code, 401)


@override_settings(
    N8N_WEBHOOK_URL="http://n8n.test/webhook/cedmeet-booking-events",
    N8N_WEBHOOK_SECRET="test-webhook-secret",
)
class N8nWebhookDispatchTests(APITestCase):
    def test_notify_posts_signed_compact_json(self):
        booking = make_booking()
        with mock.patch(
            "meetings.n8n_service.requests.post",
            return_value=FakeResponse(True, 200),
        ) as mock_post:
            self.assertTrue(n8n_service.notify_booking_event(booking, "booking.created"))
        kwargs = mock_post.call_args.kwargs
        body = kwargs["data"]
        expected = hmac.new(b"test-webhook-secret", body, hashlib.sha256).hexdigest()
        self.assertEqual(kwargs["headers"]["X-CedMeet-Signature"], expected)
        payload = json.loads(body)
        self.assertEqual(payload["event"], "booking.created")
        self.assertEqual(payload["booking"]["event_title"], "Intro Call")

    @override_settings(N8N_WEBHOOK_URL="")
    def test_notify_noop_without_url(self):
        booking = make_booking()
        self.assertFalse(n8n_service.notify_booking_event(booking, "booking.created"))


class GoogleUserinfoTests(APITestCase):
    @mock.patch("calendar_integration.services.requests.get")
    @mock.patch("calendar_integration.services.requests.post")
    def test_save_connection_stores_google_email(self, mock_post, mock_get):
        mock_post.return_value = FakeResponse(
            True, 200,
            {"access_token": "at", "refresh_token": "rt", "expires_in": 3600},
        )
        mock_get.return_value = FakeResponse(True, 200, {"email": "host@gmail.com"})
        user = User.objects.create_user(
            email="host@example.com", password="pass12345", name="Host", username="host"
        )
        connection = google_services.save_connection_for_user(user.id, "code-123")
        self.assertEqual(connection.google_account_email, "host@gmail.com")
        self.assertEqual(CalendarConnection.objects.get(user=user).google_account_email, "host@gmail.com")
