import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.utils import timezone

from lockers.models import FIVE_LOCKER_CODES, Locker, LockerSensorReading
from lockers.sensor_simulator import build_sensor_payload

SENSOR_READINGS_URL = "http://backend:8000/api/sensors/readings/"
HARDWARE_SOURCES = ("PHYSICAL", "PICO_W", "WOKWI_SIMULATED")
HARDWARE_FRESHNESS = timedelta(seconds=15)
HTTP_TIMEOUT_SECONDS = 5
MAX_WORKERS = 10


def _post_reading(locker_code, payload, token):
    request = Request(
        SENSOR_READINGS_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-IoT-Token": token,
        },
        method="POST",
    )
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
            response_status = response.status
    except HTTPError as error:
        return locker_code, error.code, "HTTP error"
    except (TimeoutError, URLError, OSError):
        return locker_code, None, "connection error"
    if response_status not in (200, 201):
        return locker_code, response_status, "unexpected response status"
    return locker_code, response_status, None


class Command(BaseCommand):
    help = "Publish independent, clearly labelled software sensor readings for lockers 001 through 005."

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=int, default=10)
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("The locker sensor simulator is development-only.")
        if not os.getenv("APP_IOT_SHARED_SECRET"):
            raise CommandError("APP_IOT_SHARED_SECRET must be configured for authenticated sensor ingestion.")
        if options["interval"] < 1:
            raise CommandError("--interval must be at least one second.")

        interval = options["interval"]
        while True:
            started_at = time.monotonic()
            close_old_connections()
            lockers = list(Locker.objects.filter(code__in=FIVE_LOCKER_CODES).order_by("code"))
            expected_codes = set(FIVE_LOCKER_CODES)
            actual_codes = {locker.code for locker in lockers}
            if actual_codes != expected_codes:
                raise CommandError(
                    "Expected lockers 001 through 005; the configured locker inventory differs."
                )

            now = timezone.now()
            hardware_cutoff = now - HARDWARE_FRESHNESS
            active_hardware_ids = set(
                LockerSensorReading.objects.filter(
                    locker_id__in=[locker.pk for locker in lockers],
                    source__in=HARDWARE_SOURCES,
                    received_at__gte=hardware_cutoff,
                ).values_list("locker_id", flat=True)
            )
            token = os.environ["APP_IOT_SHARED_SECRET"]
            submissions = []
            skipped_hardware = 0
            invalid_inputs = []
            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
                for locker in lockers:
                    if locker.pk in active_hardware_ids:
                        skipped_hardware += 1
                        continue
                    try:
                        payload = build_sensor_payload(locker, timezone.now())
                    except ValueError as error:
                        invalid_inputs.append((locker.code, str(error)))
                        continue
                    submissions.append(
                        executor.submit(_post_reading, locker.code, payload, token)
                    )

                accepted = 0
                failures = []
                for submission in as_completed(submissions):
                    locker_code, response_status, error = submission.result()
                    if error is None:
                        accepted += 1
                    else:
                        failures.append((locker_code, response_status, error))

            close_old_connections()
            self.stdout.write(
                "Software simulation cycle: {}/5 readings accepted; {} active hardware lockers skipped.".format(
                    accepted, skipped_hardware
                )
            )
            for locker_code, response_status, error in failures:
                self.stderr.write(
                    "Locker {} sensor POST failed ({}{}).".format(
                        locker_code,
                        "HTTP {}".format(response_status) if response_status else "network",
                        ": {}".format(error) if error else "",
                    )
                )
            for locker_code, reason in invalid_inputs:
                self.stderr.write(
                    "Locker {} simulation input rejected: {}.".format(locker_code, reason)
                )

            if options["once"]:
                if failures or invalid_inputs:
                    raise CommandError("The one-shot simulation cycle had rejected readings.")
                return

            time.sleep(max(0, interval - (time.monotonic() - started_at)))
