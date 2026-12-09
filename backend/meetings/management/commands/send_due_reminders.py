"""Send Gmail reminders for upcoming bookings (cron alternative to n8n).

Usage:
    python manage.py send_due_reminders
    python manage.py send_due_reminders --window-hours 24

Marks bookings as reminded (atomic claim per host) and sends
Google-style reminder emails to invitee + host.
"""

from django.core.management.base import BaseCommand

from accounts.models import User
from meetings import email_service, services
from meetings.models import Booking


class Command(BaseCommand):
    help = "Send Gmail reminders for bookings starting within the reminder window."

    def add_arguments(self, parser):
        parser.add_argument(
            "--window-hours",
            type=int,
            default=None,
            help="Override BOOKING_REMINDER_WINDOW_HOURS.",
        )

    def handle(self, *args, **options):
        window = options.get("window_hours")
        total = 0
        for user in User.objects.filter(is_active=True).iterator():
            claimed = services.claim_due_reminders(user, window_hours=window)
            if not claimed:
                continue
            bookings = list(
                Booking.objects.select_related("event_type__user").filter(
                    pk__in=[b.pk for b in claimed]
                )
            )
            for booking in bookings:
                try:
                    email_service.send_booking_reminder(booking)
                    total += 1
                except Exception as exc:  # noqa: BLE001 — keep cron running
                    self.stderr.write(f"Failed reminder for booking {booking.pk}: {exc}")
        self.stdout.write(f"Sent {total} reminder(s).")
