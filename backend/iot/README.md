# Smart Campus IoT

This directory contains the canonical Raspberry Pi Pico W / MicroPython
simulation sources for lockers 001–005. It is separate from the Django IoT
implementation: Django continues to own authentication, persistence, API
validation, dashboard queries, and backend-side software simulation.

## Current status

- Each firmware has `API_ENABLED = False`; the simulations do not send readings
  to Django.
- The ingestion adapter targets `POST /api/sensors/readings/` and uses
  per-locker `X-IoT-Token` authentication when explicitly enabled.
- Live API readiness has not been verified here. The prior investigation found
  database schema issues that can cause the endpoint to return HTTP 503. Do not
  enable transmission until the backend schema and authentication are verified.
- No live Wokwi run or physical-hardware test has been performed during this
  audit.

## Wokwi transport security status

The current `sensor_api.py` adapter intentionally permits only
`http://host.wokwi.internal:8000` for local Gateway testing. It rejects HTTPS,
other hosts, and public URLs. All five `API_ENABLED` values remain `False`.
The cloud Wokwi sources are public and currently contain disabled transmission,
a placeholder URL, and no token; local ignored `secrets.py` files are not
injected into those cloud projects.

Wokwi documents outbound Internet connectivity through its Public Gateway,
but notes that Public Gateway traffic is monitored and should not carry private
or sensitive data. Wokwi's Private Gateway provides a local/private network
path, but is a separate local development mode, not a public production
endpoint. MicroPython on Wokwi copies project files into the simulated board's
flash, so adding a token-bearing file to a public project would expose it in
the project source/filesystem. No secure cloud-project secret-injection
mechanism is configured here.

Although HTTPS is technically available in some Pico W MicroPython setups,
the common `urequests` path defaults to disabled certificate verification.
Proper TLS requires a tested `CERT_REQUIRED` path, hostname/SNI validation, a
trusted CA, and a valid device clock. The project adapter does not implement
that public HTTPS transport. The deployment Caddyfile is parameterized by
`DOMAIN`, but no `DOMAIN` or deployment hostname is configured locally.
The Locker 001 Wokwi REPL was inspected on its exact diagram firmware
(`micropython-20241129-v1.24.1`): `ssl`, `CERT_REQUIRED`, `SSLContext`,
`load_verify_locations`, and `verify_mode` are available, but no public TLS
handshake or certificate-chain validation was performed. Its initial
`time.gmtime()` year was 2021, so trusted time must be established before
certificate validity checks; the current adapter's HTTP Date synchronization
is only for the local Gateway path.
The production settings also require a non-wildcard `DJANGO_ALLOWED_HOSTS`,
`DJANGO_SECRET_KEY` (at least 50 characters), `REDIS_URL`, and server-side IoT
secrets. No public deployment URL or externally reachable health/sensor
endpoint is configured in this checkout.

The Caddy template now routes only `POST /api/sensors/readings/`,
`GET`/`HEAD /api/health/` (needed by the adapter's clock synchronization), and
the existing `/ws/*` channel. All other paths, including Django admin, remain
404. Sensor POST bodies are capped at 16 KiB and proxy connect/header/read/write
timeouts are bounded. Certificate issuance remains automatic only after a
real `DOMAIN`, public DNS, and inbound ports 80/443 are configured. The body
limit directive requires Caddy v2.10+; no Caddy binary/version is installed in
this environment, so the production Caddyfile has not been parsed or deployed.

**Current recommendation:** use Option C only for local simulation testing via
the Wokwi Private Gateway and local adapter. Do not send tokens/readings through
the monitored Public Gateway or enable API transmission. A production direct
HTTPS path (Option A) can be reconsidered only after the HTTPS endpoint is
deployed and reachable, certificate verification is demonstrated on the
project's exact MicroPython firmware, and credentials can be provided without
being embedded in public project files. A relay (Option B) would still need a
secure per-device provisioning mechanism and is not currently configured.

### Local Gateway startup and safe checks

1. From the project root, load the existing environment and start Django on
   loopback only:

   ```sh
   set -a
   source .env
   set +a
   cd backend
   ./.venv-repair/bin/python manage.py runserver 127.0.0.1:8000
   ```

   Do not bind the development server to `0.0.0.0`; this keeps it off public
   and LAN interfaces. The Private Gateway must be running on the same host
   and the Wokwi editor must be switched to that Private Gateway for
   `host.wokwi.internal` to reach the local service. This checkout had no
   Gateway process listening on TCP port 9011 at the last check.

2. Verify the host-side health route with `curl
   http://127.0.0.1:8000/api/health/`. A read-only GET through the Private
   Gateway to `/api/health/` can verify its host routing without sending a
   sensor reading.

3. Keep `API_ENABLED = False` for all lockers while `.env` points at TiDB
   Cloud. Do not use the live database for a POST test. For a controlled local
   persistence test, first establish an isolated test database and use a
   disposable test token; the ordinary Django sensor/authentication tests
   already use an isolated SQLite test database.

4. A future local Locker 001 test must use the local project files and its
   existing ignored `secrets.py` with the Private Gateway; do not copy its
   token into a public Wokwi project. Only after the server points at an
   isolated database should one local firmware flag be deliberately enabled,
   then returned to `False` immediately after the test.

Credential options considered: local ignored `secrets.py` is suitable only for
the local/private simulation workflow; the existing public cloud projects have
no verified private runtime-variable or secret-injection facility. Marking a
project unlisted or relying on an access link is not an acceptable substitute
for protected credentials. For physical Pico W devices, provision each token
locally out-of-band and use a certificate-validating HTTPS client. For cloud
simulations, do not transmit private tokens until Wokwi provides a verified
protected credential mechanism or an operator supplies another authenticated
device-provisioning path.

## Locker projects

| Locker | Location | Wokwi project |
| --- | --- | --- |
| 001 | GJB Block | [Wokwi 483761797400164353](https://wokwi.com/projects/483761797400164353) |
| 002 | SJCE Block | [Wokwi 483766736568539137](https://wokwi.com/projects/483766736568539137) |
| 003 | Central Library Block | [Wokwi 483809465682662401](https://wokwi.com/projects/483809465682662401) |
| 004 | Laboratory Block | [Wokwi 483810519699916801](https://wokwi.com/projects/483810519699916801) |
| 005 | Administrative Block | [Wokwi 483810868831722497](https://wokwi.com/projects/483810868831722497) |

The local source for each project lives in its matching
[`wokwi/locker_00x/`](./wokwi/) directory. The remote Wokwi projects are source
references; local changes are not automatically synchronized back to those
URLs.

## Directory layout

```text
backend/iot/
├── README.md
└── wokwi/
    ├── test_projects.py
    ├── locker_001/
    │   ├── main.py
    │   ├── sensor_api.py
    │   ├── diagram.json
    │   ├── wokwi.toml         # local Private Gateway endpoint
    │   ├── secrets.py.example
    │   └── secrets.py          # local, ignored by Git
    ├── locker_002/             # same project files
    ├── locker_003/             # same project files
    ├── locker_004/             # same project files
    └── locker_005/             # same project files
```

There is no IoT-specific `requirements.txt`: the firmware uses MicroPython
modules, and the host-side checks use Python's standard library. The project
[`requirements.txt`](../../requirements.txt) is for the Django project, not
the firmware. Each locker folder has a `wokwi.toml` that points Wokwi for VS
Code to the local Private Gateway at `ws://localhost:9011`; it does not
configure the public Wokwi project links. The backend [`.gitignore`](../.gitignore)
excludes private locker `secrets.py` files and Python bytecode.

## Hardware and GPIO

Each diagram describes a Raspberry Pi Pico W running MicroPython 1.24.1 and
contains an HC-SR04 ultrasonic sensor, a slide switch representing the locker
door contact, green and red LEDs with 220-ohm resistors, and a buzzer.

| Pico W pin | Component / role |
| --- | --- |
| GP18 | HC-SR04 TRIG |
| GP19 | HC-SR04 ECHO |
| GP21 | Door slide switch; internal pull-up |
| GP14 | Green LED |
| GP15 | Red LED |
| GP27 | Buzzer |

The slide switch ON position connects GP21 to ground and means **door closed**;
OFF/high means **door open**. The same wiring is present in all five diagrams.

**Physical-hardware warning:** the diagram connects HC-SR04 ECHO directly to
GP19. A typical HC-SR04 ECHO output is 5 V, while Pico W GPIO is 3.3 V only.
Use a suitable level shifter or voltage divider before connecting real
hardware. Wokwi wiring is not evidence that a physical connection is safe.

## Firmware behavior

The firmware sends a 10-microsecond trigger pulse and measures ECHO with a
30,000-microsecond timeout. It calculates distance using the speed of sound,
rejects results below 2 cm or above 400 cm, and treats a valid distance of
15 cm or less as occupied.

- A valid reading at a greater distance reports empty/available when the door
  is closed.
- A valid reading at or below 15 cm reports occupied.
- An open door reports `DOOR_OPEN` in the local reading.
- An invalid distance reports unknown occupancy and `SENSOR_FAULT`.
- Green indicates available; red indicates occupied, door open, or sensor
  fault. The buzzer sounds for door-open and sensor-fault states.

The slide switch reports contact state, not independent electrical sensor
health. Firmware currently labels the magnetic contact as healthy without
performing a separate health test.

## Wi-Fi, API, and secrets

The simulation defaults to the Wokwi network (`Wokwi-GUEST`, blank password).
At startup it tries to connect for up to 40 seconds, then continues the local
sensor loop even if Wi-Fi is unavailable. The firmware prints readings every
second. Its optional send interval is two seconds, but transmission remains
disabled by default.

When enabled, `sensor_api.py` maps the firmware reading into the Django
contract:

- URL: `http://host.wokwi.internal:8000/api/sensors/readings/`
- Header: `X-IoT-Token: <locker-specific token>`
- Source: `PICO_W`
- Locker IDs: `LOCKER_001` through `LOCKER_005`
- Payload: `event_id`, `locker_id`, `door_status`, `ultrasonic_status`,
  `distance_cm`, `magnetic_status`, `magnetic_contact_status`, `availability`,
  `source`, and UTC `timestamp`

The local status can be `DOOR_OPEN` or `SENSOR_FAULT`, but the Django contract
accepts only `AVAILABLE` or `OCCUPIED` for `availability`. The adapter reports
`AVAILABLE` only when occupancy is `EMPTY`, the door is closed, and both
sensors are healthy; unknown occupancy, an open door, or unhealthy sensors
fail closed as `OCCUPIED`. Door and health details are still sent separately.

### Transport boundary and production status

The checked-in adapter is intentionally restricted to plain HTTP through
Wokwi's local gateway at `host.wokwi.internal:8000`. It rejects HTTPS and any
other host; this path is for local-only simulation testing and is not a public
production transport. The repository's Caddy configuration is parameterized
by `DOMAIN`, but no public domain is configured in the local environment, and
the five linked cloud Wokwi projects currently have telemetry disabled with
placeholder URL/empty token settings.

Wokwi documents outbound Internet access through its Public IoT Gateway, but
also states that Public Gateway traffic is monitored and should not carry
private or sensitive data. MicroPython HTTPS support alone is not sufficient:
the running firmware must validate the server certificate and hostname, have a
trusted CA and valid clock, and the per-locker credential must be provisioned
without embedding it in a public project. The standard Pico W `urequests`
path documented for Pico W has SSL verification disabled by default. The
current firmware does not implement public TLS or a remote secret-injection
mechanism. Do not enable transmission or put tokens in public Wokwi files.

The current supported mode is therefore local-only testing through the Wokwi
Gateway. A production path needs a real HTTPS hostname and a verified TLS
client plus a secure per-device credential provisioning method. A separate
relay would only be appropriate if its hosting and credential lifecycle are
approved; it is not present or configured in this project.

For an enabled Django deployment, the per-locker token must match the
corresponding server-side `APP_IOT_DEVICE_TOKEN_001` through
`APP_IOT_DEVICE_TOKEN_005` setting. The adapter requires at least 32 token
bytes. The example file has no credentials; each local private `secrets.py`
contains configuration and is ignored by Git. Preserve existing private files.
On a new checkout only, copy that locker's `secrets.py.example` to
`secrets.py`, then configure values locally. Never commit or upload a private
`secrets.py`.

The Django API, its token authentication, database models, and backend software
simulator remain under `backend/`; they are not duplicated in this directory.
The separate Django software simulator is not a Wokwi firmware source.

## Open and run a simulation

Open the relevant project link from the table above in Wokwi. Each remote
project runs its own `main.py` and `diagram.json`; the canonical local source
is in its matching `wokwi/locker_00x/` directory. The firmware connects to
`Wokwi-GUEST` for sensor simulation, while API transmission remains disabled.
To run a local project, open its folder in the Wokwi editor and upload its
`main.py`, `sensor_api.py`, and `diagram.json` files. Do not upload private
`secrets.py` files to public project settings.

## Run the tests

Run the host tests from the backend directory:

```sh
cd backend
.venv/bin/python iot/wokwi/test_projects.py
```

The suite checks the five independent project folders, Python syntax, diagram
JSON and GPIO wiring, locker identity, API payload and authentication header,
disabled transmission, private-secret ignore status, and duplicate active
Wokwi diagrams. It does not connect to Django or Wokwi.
