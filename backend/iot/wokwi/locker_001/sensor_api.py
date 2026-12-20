import json
import time

try:
    import usocket as socket
except ImportError:
    import socket


HTTP_TIMEOUT_SECONDS = 15
MAX_HTTP_ATTEMPTS = 3
RETRY_DELAY_MS = 1000
HEALTH_API_PATH = "/api/health/"
READINGS_API_PATH = "/api/sensors/readings/"
API_PAYLOAD_FIELDS = (
    "event_id",
    "locker_id",
    "door_status",
    "ultrasonic_status",
    "distance_cm",
    "magnetic_status",
    "magnetic_contact_status",
    "availability",
    "source",
    "timestamp",
)


def sleep_ms(duration):
    sleep_function = getattr(time, "sleep_ms", None)
    if sleep_function is None:
        time.sleep(duration / 1000.0)
    else:
        sleep_function(duration)


def locker_id(code):
    normalized = str(code).strip()
    if not normalized.isdigit() or not 1 <= int(normalized) <= 5:
        raise ValueError("LOCKER_CODE must be between 001 and 005")
    return "LOCKER_%03d" % int(normalized)


def reading_timestamp():
    parts = time.gmtime(time.time())
    return "%04d-%02d-%02dT%02d:%02d:%02dZ" % (
        parts[0], parts[1], parts[2], parts[3], parts[4], parts[5]
    )


def build_payload(code, reading, timestamp=None):
    locker = locker_id(code)
    timestamp = timestamp or reading_timestamp()
    door_status = "OPEN" if reading["door_open"] else "CLOSED"
    ultrasonic_status = (
        "HEALTHY"
        if reading["ultrasonic_health"] == "HEALTHY"
        else "UNHEALTHY"
    )
    magnetic_status = (
        "HEALTHY"
        if reading["magnetic_health"] == "HEALTHY"
        else "UNHEALTHY"
    )
    magnetic_contact_status = door_status
    availability = (
        "AVAILABLE"
        if (
            reading["occupancy"] == "EMPTY"
            and not reading["door_open"]
            and reading["ultrasonic_health"] == "HEALTHY"
            and reading["magnetic_health"] == "HEALTHY"
        )
        else "OCCUPIED"
    )
    return {
        "event_id": locker + ":" + timestamp,
        "locker_id": locker,
        "door_status": door_status,
        "ultrasonic_status": ultrasonic_status,
        "distance_cm": reading["distance_cm"],
        "magnetic_status": magnetic_status,
        "magnetic_contact_status": magnetic_contact_status,
        "availability": availability,
        "source": "PICO_W",
        "timestamp": timestamp,
    }


def _local_http_authority(url, expected_path):
    prefix = "http://"
    if not url.startswith(prefix):
        raise RuntimeError("Sensor API requests require local HTTP")
    authority, separator, path = url[len(prefix):].partition("/")
    if (
        authority != "host.wokwi.internal:8000"
        or not separator
        or path != expected_path.lstrip("/")
    ):
        raise RuntimeError("Sensor API must use the local Wokwi Gateway route")
    return "host.wokwi.internal", 8000


def _http_request(method, base_url, path, headers=None, body=""):
    expected_paths = {
        "GET": HEALTH_API_PATH,
        "POST": READINGS_API_PATH,
    }
    if method not in expected_paths or path != expected_paths[method]:
        raise RuntimeError("Unsupported local sensor API route")
    url = base_url.strip().rstrip("/") + path
    host, port = _local_http_authority(url, path)
    address_info = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    if not address_info:
        raise OSError("Sensor API hostname did not resolve")
    family, socket_type, protocol, _, address = address_info[0]
    raw_socket = socket.socket(family, socket_type, protocol)
    try:
        raw_socket.settimeout(HTTP_TIMEOUT_SECONDS)
        raw_socket.connect(address)
        body_bytes = body.encode("utf-8")
        request_lines = [
            method + " " + path + " HTTP/1.1",
            "Host: " + host + ":" + str(port),
            "Connection: close",
        ]
        for name, value in (headers or {}).items():
            if "\r" in name or "\n" in name or "\r" in value or "\n" in value:
                raise RuntimeError("Invalid HTTP header characters")
            request_lines.append(name + ": " + value)
        if method == "POST":
            request_lines.append("Content-Length: " + str(len(body_bytes)))
        request = ("\r\n".join(request_lines) + "\r\n\r\n").encode("utf-8")
        request += body_bytes
        sent = 0
        while sent < len(request):
            written = raw_socket.send(request[sent:])
            if not written:
                raise OSError("Sensor API socket closed during request")
            sent += written

        response = b""
        while len(response) <= 4096:
            chunk = raw_socket.recv(min(256, 4097 - len(response)))
            if not chunk:
                break
            response += chunk
        header_end = response.find(b"\r\n\r\n")
        if header_end < 0:
            raise RuntimeError("Invalid HTTP response from sensor API")
        response_lines = response[:header_end].split(b"\r\n")
        status_parts = response_lines[0].decode("utf-8").split()
        if len(status_parts) < 2:
            raise RuntimeError("Invalid HTTP response from sensor API")
        status_code = int(status_parts[1])
        response_headers = {}
        for line in response_lines[1:]:
            if b":" not in line:
                continue
            name, value = line.split(b":", 1)
            response_headers[name.decode("utf-8").lower()] = (
                value.strip().decode("utf-8")
            )
        return status_code, response_headers
    finally:
        try:
            raw_socket.close()
        except OSError:
            pass


def _parse_http_date(value):
    parts = value.strip().split()
    if len(parts) != 6 or parts[5] != "GMT":
        raise ValueError("Django health response has an invalid Date header")

    weekdays = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    months = (
        "Jan", "Feb", "Mar", "Apr", "May", "Jun",
        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    )
    weekday_name = parts[0].rstrip(",")
    if weekday_name not in weekdays or parts[2] not in months:
        raise ValueError("Django health response has an invalid Date header")

    day = int(parts[1])
    year = int(parts[3])
    hour, minute, second = [int(value) for value in parts[4].split(":")]
    if (
        not 1 <= day <= 31
        or not 0 <= hour <= 23
        or not 0 <= minute <= 59
        or not 0 <= second <= 60
        or year < 2024
    ):
        raise ValueError("Django health response has an invalid Date header")
    return (
        year,
        months.index(parts[2]) + 1,
        day,
        weekdays.index(weekday_name),
        hour,
        minute,
        second,
        0,
    )


def synchronize_clock(base_url):
    status_code, headers = _http_request("GET", base_url, HEALTH_API_PATH)
    if status_code != 200:
        raise RuntimeError("Django health check returned HTTP " + str(status_code))
    date_header = headers.get("date")
    if not date_header:
        raise RuntimeError("Django health response is missing its Date header")
    try:
        import machine
    except ImportError:
        raise RuntimeError("MicroPython machine module is unavailable")
    machine.RTC().datetime(_parse_http_date(date_header))


def clock_is_valid():
    try:
        return time.gmtime()[0] >= 2024
    except Exception:
        return False


def post_reading(base_url, token, payload):
    if len(token.encode("utf-8")) < 32:
        raise RuntimeError("Per-locker IoT token must contain at least 32 bytes")
    for field in API_PAYLOAD_FIELDS:
        if field not in payload:
            raise RuntimeError("Reading is missing required field: " + field)
    headers = {
        "Content-Type": "application/json",
        "X-IoT-Token": token,
    }
    body = json.dumps({field: payload[field] for field in API_PAYLOAD_FIELDS})
    for attempt in range(1, MAX_HTTP_ATTEMPTS + 1):
        try:
            status_code, _ = _http_request(
                "POST", base_url, READINGS_API_PATH, headers, body
            )
        except Exception as error:
            if attempt == MAX_HTTP_ATTEMPTS:
                raise RuntimeError(
                    "Sensor API transport failed after %d attempts: %s"
                    % (attempt, error)
                )
            sleep_ms(RETRY_DELAY_MS)
            continue
        if 200 <= status_code < 300:
            return status_code
        if status_code == 401:
            raise RuntimeError("Sensor API authentication failed with HTTP 401")
        if (status_code == 429 or status_code >= 500) and attempt < MAX_HTTP_ATTEMPTS:
            sleep_ms(RETRY_DELAY_MS)
            continue
        raise RuntimeError("Sensor API returned HTTP " + str(status_code))
    raise RuntimeError("Sensor API delivery failed")


def send_reading(enabled, base_url, token, code, reading, wlan):
    if not enabled:
        print("API disabled: sensor data not transmitted")
        return False
    if not wlan.isconnected():
        print("No WiFi: telemetry not sent")
        return False
    if not base_url or not token:
        raise RuntimeError("Sensor API URL or per-locker token is not configured")
    if not clock_is_valid():
        synchronize_clock(base_url)
    payload = build_payload(code, reading)
    status_code = post_reading(base_url, token, payload)
    print("Django API status:", status_code, "for", payload["locker_id"])
    return True
