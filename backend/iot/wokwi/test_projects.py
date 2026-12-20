import ast
import contextlib
import gc
import hashlib
import io
import json
import re
import subprocess
import tomllib
import types
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
ROOT = PROJECT_ROOT / "backend" / "iot" / "wokwi"
LEGACY_ROOT = PROJECT_ROOT / "backend" / "iot" / "pico_w"
LOCKER_CODES = ("001", "002", "003", "004", "005")
LOCKER_LOCATIONS = {
    "001": "GJB Block",
    "002": "SJCE Block",
    "003": "Central Library Block",
    "004": "Laboratory Block",
    "005": "Administrative Block",
}
EXPECTED_WIRES = {
    "GP18": "ultrasonic:TRIG",
    "GP19": "ultrasonic:ECHO",
    "GP21": "door:2",
    "GP14": "green:A",
    "GP15": "red:A",
    "GP27": "buzzer:1",
}


def _literal_assignments(path):
    tree = ast.parse(path.read_text())
    assignments = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    try:
                        assignments[target.id] = ast.literal_eval(node.value)
                    except (TypeError, ValueError):
                        pass
    return assignments


def _sensor_api():
    path = ROOT / "locker_001" / "sensor_api.py"
    module = types.ModuleType("wokwi_sensor_api")
    exec(compile(path.read_text(), str(path), "exec"), module.__dict__)
    return module


def _firmware_functions(code, api):
    class TestPin:
        def __init__(self, value=0):
            self._value = value
            self.fail_reads = False

        def value(self, value=None):
            if value is not None:
                self._value = value
            if self.fail_reads:
                raise OSError("simulated test pin read error")
            return self._value

    class TestMachine:
        def __init__(self):
            self.pulse_us = 1500

        def time_pulse_us(self, pin, level, timeout):
            return self.pulse_us

    class TestWlan:
        connected = False

        def isconnected(self):
            return self.connected

    class TestTime:
        @staticmethod
        def sleep_us(duration):
            return None

        @staticmethod
        def ticks_ms():
            return 123456

    namespace = {
        "LOCKER_CODE": code,
        "LOCKER_LOCATION": LOCKER_LOCATIONS[code],
        "SOURCE": "WOKWI_SIMULATION",
        "OCCUPIED_DISTANCE_CM": 15.0,
        "SENSOR_TIMEOUT_US": 30000,
        "API_ENABLED": False,
        "API_BASE_URL": "",
        "IOT_TOKEN": "",
        "machine": TestMachine(),
        "time": TestTime(),
        "trigger": TestPin(),
        "echo": TestPin(),
        "door_sensor": TestPin(),
        "green_led": TestPin(),
        "red_led": TestPin(),
        "buzzer": TestPin(),
        "send_reading": api.send_reading,
        "wlan": TestWlan(),
        "gc": gc,
    }
    source = ROOT / f"locker_{code}" / "main.py"
    tree = ast.parse(source.read_text())
    firmware_functions = {
        "read_distance",
        "read_door",
        "_door_open_from_raw",
        "detect_occupancy",
        "calculate_status",
        "update_indicators",
        "collect_readings",
        "print_readings",
        "send_to_django",
    }
    definitions = [
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in firmware_functions
    ]
    exec(
        compile(ast.Module(body=definitions, type_ignores=[]), str(source), "exec"),
        namespace,
    )
    return namespace


class PicoWWokwiProjectTests(unittest.TestCase):
    def test_exactly_five_independent_canonical_projects_are_configured(self):
        projects = sorted(
            path.name
            for path in ROOT.iterdir()
            if path.is_dir() and path.name.startswith("locker_")
        )
        self.assertEqual(projects, [f"locker_{code}" for code in LOCKER_CODES])
        self.assertFalse(
            any((LEGACY_ROOT / f"locker_{code}").exists() for code in LOCKER_CODES)
        )
        self.assertEqual(list(LEGACY_ROOT.rglob("main.py")), [])
        self.assertEqual(list(LEGACY_ROOT.rglob("diagram.json")), [])

    def test_sources_diagrams_and_secret_examples_match_each_locker(self):
        normalized_firmware = set()
        adapter_hashes = set()
        for code in LOCKER_CODES:
            project = ROOT / f"locker_{code}"
            self.assertTrue(
                {
                    "main.py", "diagram.json", "sensor_api.py",
                    "secrets.py.example", "wokwi.toml",
                }
                <= {path.name for path in project.iterdir()}
            )
            self.assertEqual(
                tomllib.loads((project / "wokwi.toml").read_text()),
                {"net": {"gateway": "ws://localhost:9011"}},
            )

            firmware_path = project / "main.py"
            firmware = firmware_path.read_text()
            ast.parse(firmware)
            settings = _literal_assignments(firmware_path)
            self.assertEqual(settings["LOCKER_CODE"], code)
            self.assertEqual(settings["LOCKER_LOCATION"], LOCKER_LOCATIONS[code])
            self.assertFalse(settings["API_ENABLED"])
            self.assertEqual(settings["SOURCE"], "WOKWI_SIMULATION")
            self.assertIn("from sensor_api import send_reading", firmware)
            self.assertEqual(
                {
                    "TRIG_PIN": settings["TRIG_PIN"],
                    "ECHO_PIN": settings["ECHO_PIN"],
                    "DOOR_PIN": settings["DOOR_PIN"],
                    "GREEN_LED_PIN": settings["GREEN_LED_PIN"],
                    "RED_LED_PIN": settings["RED_LED_PIN"],
                    "BUZZER_PIN": settings["BUZZER_PIN"],
                },
                {
                    "TRIG_PIN": 18,
                    "ECHO_PIN": 19,
                    "DOOR_PIN": 21,
                    "GREEN_LED_PIN": 14,
                    "RED_LED_PIN": 15,
                    "BUZZER_PIN": 27,
                },
            )

            diagram = json.loads((project / "diagram.json").read_text())
            parts = {part["id"]: part for part in diagram["parts"]}
            part_types = [part["type"] for part in diagram["parts"]]
            self.assertEqual(part_types.count("board-pi-pico-w"), 1)
            self.assertEqual(part_types.count("wokwi-hc-sr04"), 1)
            self.assertEqual(part_types.count("wokwi-slide-switch"), 1)
            self.assertEqual(part_types.count("wokwi-led"), 2)
            self.assertEqual(part_types.count("wokwi-resistor"), 2)
            self.assertEqual(part_types.count("wokwi-buzzer"), 1)
            self.assertTrue(parts["pico"]["attrs"]["env"].endswith("v1.24.1"))
            self.assertEqual(parts["ultrasonic"]["attrs"]["distance"], "153")
            self.assertEqual(parts["rgreen"]["attrs"]["value"], "220")
            self.assertEqual(parts["rred"]["attrs"]["value"], "220")

            actual_wires = {}
            for first, second, *_ in diagram["connections"]:
                for pico_pin, component_pin in ((first, second), (second, first)):
                    if pico_pin.startswith("pico:GP"):
                        actual_wires[pico_pin.split(":", 1)[1]] = component_pin
            self.assertEqual(actual_wires, EXPECTED_WIRES)

            example_path = project / "secrets.py.example"
            example = _literal_assignments(example_path)
            self.assertEqual(example["LOCKER_CODE"], code)
            self.assertEqual(example["WIFI_SSID"], "Wokwi-GUEST")
            self.assertEqual(example["WIFI_PASSWORD"], "")
            self.assertEqual(
                example["API_BASE_URL"], "http://host.wokwi.internal:8000"
            )
            self.assertEqual(example["IOT_TOKEN"], "")
            self.assertEqual(
                set(example),
                {"WIFI_SSID", "WIFI_PASSWORD", "API_BASE_URL", "IOT_TOKEN", "LOCKER_CODE"},
            )

            normalized = re.sub(
                r'(?m)^LOCKER_CODE = ".*"$|^LOCKER_LOCATION = ".*"$',
                "<locker-specific setting>",
                firmware,
            )
            normalized_firmware.add(normalized)
            adapter_hashes.add(
                hashlib.sha256((project / "sensor_api.py").read_bytes()).digest()
            )

        self.assertEqual(len(normalized_firmware), 1)
        self.assertEqual(len(adapter_hashes), 1)

    def test_only_canonical_projects_have_active_wokwi_diagrams(self):
        expected = {
            (ROOT / f"locker_{code}" / "diagram.json").resolve()
            for code in LOCKER_CODES
        }
        actual = {
            path.resolve()
            for path in PROJECT_ROOT.rglob("diagram.json")
            if ".backups" not in path.parts
        }
        self.assertEqual(actual, expected)

    def test_sensor_adapter_builds_the_django_contract(self):
        api = _sensor_api()
        timestamp = "2026-12-19T06:28:00Z"
        payload = api.build_payload(
            "001",
            {
                "door_open": True,
                "ultrasonic_health": "HEALTHY",
                "magnetic_health": "HEALTHY",
                "distance_cm": 12.5,
                "occupancy": "OCCUPIED",
            },
            timestamp,
        )
        self.assertEqual(
            set(payload),
            {
                "event_id", "locker_id", "door_status", "ultrasonic_status",
                "distance_cm", "magnetic_status", "magnetic_contact_status",
                "availability", "source", "timestamp",
            },
        )
        self.assertEqual(payload["event_id"], "LOCKER_001:" + timestamp)
        self.assertEqual(payload["locker_id"], "LOCKER_001")
        self.assertEqual(payload["door_status"], "OPEN")
        self.assertEqual(payload["magnetic_contact_status"], "OPEN")
        self.assertEqual(payload["availability"], "OCCUPIED")
        self.assertEqual(payload["source"], "PICO_W")
        adapter_source = (ROOT / "locker_001" / "sensor_api.py").read_text()
        self.assertIn('"X-IoT-Token"', adapter_source)
        self.assertNotIn('"Authorization"', adapter_source)

        payload = api.build_payload(
            "005",
            {
                "door_open": True,
                "ultrasonic_health": "UNHEALTHY",
                "magnetic_health": "HEALTHY",
                "distance_cm": None,
                "occupancy": "UNKNOWN",
            },
            timestamp,
        )
        self.assertEqual(payload["locker_id"], "LOCKER_005")
        self.assertEqual(payload["ultrasonic_status"], "UNHEALTHY")
        self.assertIsNone(payload["distance_cm"])
        self.assertEqual(payload["availability"], "OCCUPIED")

        payload = api.build_payload(
            "001",
            {
                "door_open": True,
                "ultrasonic_health": "HEALTHY",
                "magnetic_health": "HEALTHY",
                "distance_cm": 42.0,
                "occupancy": "EMPTY",
            },
            timestamp,
        )
        self.assertEqual(payload["availability"], "OCCUPIED")

    def test_sensor_adapter_sends_the_django_contract_and_token_header(self):
        api = _sensor_api()
        timestamp = "2026-12-19T06:28:00Z"
        payload = api.build_payload(
            "003",
            {
                "door_open": False,
                "ultrasonic_health": "HEALTHY",
                "magnetic_health": "HEALTHY",
                "distance_cm": 42.0,
                "occupancy": "EMPTY",
            },
            timestamp,
        )
        captured = {}

        def capture_request(method, base_url, path, headers=None, body=""):
            captured.update(
                method=method,
                base_url=base_url,
                path=path,
                headers=headers,
                body=body,
            )
            return 201, {}

        api._http_request = capture_request
        token = "t" * 32
        result = api.post_reading(
            "http://host.wokwi.internal:8000",
            token,
            payload,
        )

        self.assertEqual(result, 201)
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["path"], "/api/sensors/readings/")
        self.assertEqual(
            captured["headers"],
            {"Content-Type": "application/json", "X-IoT-Token": token},
        )
        self.assertEqual(json.loads(captured["body"]), payload)

    def test_sensor_adapter_is_limited_to_local_gateway_http(self):
        api = _sensor_api()
        self.assertEqual(
            api._local_http_authority(
                "http://host.wokwi.internal:8000/api/sensors/readings/",
                api.READINGS_API_PATH,
            ),
            ("host.wokwi.internal", 8000),
        )
        for url in (
            "https://api.example.invalid/api/sensors/readings/",
            "http://api.example.invalid:8000/api/sensors/readings/",
            "http://127.0.0.1:8000/api/sensors/readings/",
        ):
            with self.subTest(url_scheme=url.split(":", 1)[0]):
                with self.assertRaises(RuntimeError):
                    api._local_http_authority(url, api.READINGS_API_PATH)

    def test_sensor_adapter_retries_transient_transport_failures(self):
        api = _sensor_api()
        reading = {
            "door_open": False,
            "ultrasonic_health": "HEALTHY",
            "magnetic_health": "HEALTHY",
            "distance_cm": 25.0,
            "occupancy": "EMPTY",
        }
        payload = api.build_payload("001", reading, "2026-12-20T00:00:00Z")
        attempts = []
        outcomes = [OSError("temporary offline"), (201, {})]

        def transient_request(*args, **kwargs):
            attempts.append((args, kwargs))
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        api._http_request = transient_request
        api.sleep_ms = lambda duration: None
        self.assertEqual(
            api.post_reading(
                "http://host.wokwi.internal:8000", "t" * 32, payload
            ),
            201,
        )
        self.assertEqual(len(attempts), 2)

        attempts.clear()

        def permanent_failure(*args, **kwargs):
            attempts.append((args, kwargs))
            raise OSError("offline")

        api._http_request = permanent_failure
        with self.assertRaisesRegex(RuntimeError, "failed after 3 attempts"):
            api.post_reading(
                "http://host.wokwi.internal:8000", "t" * 32, payload
            )
        self.assertEqual(len(attempts), api.MAX_HTTP_ATTEMPTS)

    def test_all_locker_adapters_keep_local_gateway_only_and_transmission_disabled(self):
        for code in LOCKER_CODES:
            project = ROOT / f"locker_{code}"
            settings = _literal_assignments(project / "main.py")
            adapter = (project / "sensor_api.py").read_text()
            self.assertFalse(settings["API_ENABLED"])
            self.assertIn('"X-IoT-Token"', adapter)
            self.assertIn("Sensor API requests require local HTTP", adapter)
            self.assertIn("host.wokwi.internal:8000", adapter)

    def test_all_public_project_firmware_keeps_transmission_disabled(self):
        for code in LOCKER_CODES:
            settings = _literal_assignments(ROOT / f"locker_{code}" / "main.py")
            self.assertFalse(settings["API_ENABLED"])

    def test_transmission_stays_disabled_without_network_access(self):
        api = _sensor_api()
        requests = []

        def reject_http_request(*args, **kwargs):
            requests.append((args, kwargs))
            raise AssertionError("HTTP request must not be made while API is disabled")

        api._http_request = reject_http_request
        output = io.StringIO()
        for code in LOCKER_CODES:
            firmware = _firmware_functions(code, api)
            reading = firmware["collect_readings"]()
            self.assertEqual(reading["locker_code"], code)
            self.assertAlmostEqual(reading["distance_cm"], 25.72)
            self.assertFalse(reading["parcel_detected"])
            self.assertEqual(reading["parcel_status"], "PARCEL NOT DETECTED")
            self.assertEqual(reading["door_sensor_raw"], 0)
            self.assertEqual(reading["door_status"], "CLOSED")
            self.assertEqual(reading["availability"], "AVAILABLE")

            # Parcel detected (<=15 cm), door closed and door open.
            firmware["machine"].pulse_us = 580
            firmware["door_sensor"].value(0)
            detected_closed = firmware["collect_readings"]()
            self.assertTrue(detected_closed["parcel_detected"])
            self.assertEqual(detected_closed["occupancy"], "OCCUPIED")
            self.assertEqual(detected_closed["availability"], "OCCUPIED")

            firmware["door_sensor"].value(1)
            detected_open = firmware["collect_readings"]()
            self.assertTrue(detected_open["parcel_detected"])
            self.assertEqual(detected_open["door_status"], "OPEN")
            self.assertEqual(detected_open["occupancy"], "OCCUPIED")
            self.assertEqual(detected_open["availability"], "DOOR_OPEN")

            # Door state remains independent from ultrasonic parcel detection.
            firmware["machine"].pulse_us = 1500
            firmware["door_sensor"].value(1)
            open_door_reading = firmware["collect_readings"]()
            self.assertTrue(open_door_reading["door_open"])
            self.assertEqual(open_door_reading["door_status"], "OPEN")
            self.assertFalse(open_door_reading["parcel_detected"])
            self.assertEqual(open_door_reading["occupancy"], "EMPTY")
            self.assertEqual(open_door_reading["availability"], "DOOR_OPEN")

            # Closing after parcel removal restores empty/available state.
            firmware["door_sensor"].value(0)
            removed = firmware["collect_readings"]()
            self.assertFalse(removed["parcel_detected"])
            self.assertEqual(removed["door_status"], "CLOSED")
            self.assertEqual(removed["availability"], "AVAILABLE")

            # Invalid ultrasonic input is a fault, not a successful empty reading.
            firmware["machine"].pulse_us = -1
            invalid_ultrasonic = firmware["collect_readings"]()
            self.assertIsNone(invalid_ultrasonic["parcel_detected"])
            self.assertEqual(invalid_ultrasonic["occupancy"], "UNKNOWN")
            self.assertEqual(invalid_ultrasonic["availability"], "SENSOR_FAULT")
            self.assertEqual(invalid_ultrasonic["ultrasonic_health"], "UNHEALTHY")

            # Unexpected and unreadable door inputs fail closed while retaining
            # the independent ultrasonic EMPTY result.
            firmware["machine"].pulse_us = 1500
            firmware["door_sensor"].value(2)
            invalid_door = firmware["collect_readings"]()
            self.assertFalse(invalid_door["parcel_detected"])
            self.assertEqual(invalid_door["occupancy"], "EMPTY")
            self.assertEqual(invalid_door["door_status"], "UNKNOWN")
            self.assertEqual(invalid_door["availability"], "SENSOR_FAULT")
            self.assertEqual(invalid_door["magnetic_health"], "UNHEALTHY")

            firmware["door_sensor"].value(0)
            firmware["door_sensor"].fail_reads = True
            unreadable_door = firmware["collect_readings"]()
            self.assertEqual(unreadable_door["door_status"], "UNKNOWN")
            self.assertEqual(unreadable_door["availability"], "SENSOR_FAULT")
            firmware["door_sensor"].fail_reads = False

            with contextlib.redirect_stdout(output):
                firmware["print_readings"](reading)
                result = firmware["send_to_django"](reading)
            self.assertFalse(result)
            self.assertIn("Locker: " + code, output.getvalue())

        self.assertIn("API disabled: sensor data not transmitted", output.getvalue())
        self.assertEqual(requests, [])
        self.assertIn(
            "iot/wokwi/locker_*/secrets.py",
            (PROJECT_ROOT / "backend" / ".gitignore").read_text(),
        )

    def test_invalid_sensor_values_and_communication_fail_closed(self):
        api = _sensor_api()
        firmware = _firmware_functions("001", api)

        # A pulse corresponding to a parcel inside the 15 cm threshold.
        firmware["machine"].pulse_us = 500
        firmware["door_sensor"].value(0)
        parcel_closed = firmware["collect_readings"]()
        self.assertTrue(parcel_closed["parcel_detected"])
        self.assertEqual(parcel_closed["availability"], "OCCUPIED")

        # Opening the door alone never affects the ultrasonic parcel result.
        firmware["machine"].pulse_us = 1500
        firmware["door_sensor"].value(1)
        door_only = firmware["collect_readings"]()
        self.assertFalse(door_only["parcel_detected"])
        self.assertEqual(door_only["occupancy"], "EMPTY")
        self.assertEqual(door_only["availability"], "DOOR_OPEN")

        # Removing the parcel then closing the door returns the empty state.
        firmware["door_sensor"].value(0)
        removed = firmware["collect_readings"]()
        self.assertFalse(removed["parcel_detected"])
        self.assertEqual(removed["availability"], "AVAILABLE")

        # Invalid distance remains unknown/fault, never silently empty.
        firmware["machine"].pulse_us = 30000
        invalid_distance = firmware["collect_readings"]()
        self.assertIsNone(invalid_distance["parcel_detected"])
        self.assertEqual(invalid_distance["occupancy"], "UNKNOWN")
        self.assertEqual(invalid_distance["availability"], "SENSOR_FAULT")

        # Invalid and unreadable door values fail closed, while occupancy
        # remains derived from the valid independent ultrasonic sample.
        firmware["machine"].pulse_us = 1500
        firmware["door_sensor"].value(7)
        invalid_door = firmware["collect_readings"]()
        self.assertEqual(invalid_door["door_status"], "UNKNOWN")
        self.assertEqual(invalid_door["occupancy"], "EMPTY")
        self.assertEqual(invalid_door["availability"], "SENSOR_FAULT")

        firmware["door_sensor"].fail_reads = True
        unreadable_door = firmware["collect_readings"]()
        self.assertIsNone(unreadable_door["door_sensor_raw"])
        self.assertEqual(unreadable_door["door_status"], "UNKNOWN")
        self.assertEqual(unreadable_door["availability"], "SENSOR_FAULT")

        # Offline Wi-Fi and transport exceptions must not be reported as success.
        firmware["API_ENABLED"] = True
        firmware["API_BASE_URL"] = "http://host.wokwi.internal:8000"
        firmware["IOT_TOKEN"] = "t" * 32
        api.clock_is_valid = lambda: True
        firmware["wlan"].connected = False
        self.assertFalse(firmware["send_to_django"](removed))
        firmware["wlan"].connected = True
        api.post_reading = lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError("test transport failure")
        )
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertFalse(firmware["send_to_django"](removed))
        self.assertIn("Telemetry error:", output.getvalue())

    def test_private_secrets_are_ignored_and_not_tracked(self):
        repo_root = Path(
            subprocess.run(
                ["git", "-C", str(PROJECT_ROOT), "rev-parse", "--show-toplevel"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
        )
        for code in LOCKER_CODES:
            relative_path = (
                ROOT / f"locker_{code}" / "secrets.py"
            ).relative_to(repo_root)
            ignored = subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo_root),
                    "check-ignore",
                    "-q",
                    "--no-index",
                    str(relative_path),
                ],
                check=False,
            )
            self.assertEqual(ignored.returncode, 0)
            tracked = subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo_root),
                    "ls-files",
                    "--error-unmatch",
                    str(relative_path),
                ],
                check=False,
                capture_output=True,
            )
            self.assertNotEqual(tracked.returncode, 0)


if __name__ == "__main__":
    unittest.main()
