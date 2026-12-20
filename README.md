# CampusLock — Smart Campus Delivery Locker

CampusLock is a software-based IoT prototype for campus parcel delivery. Its frontend is served directly by Django templates, HTML, CSS, and vanilla JavaScript, with a Django REST backend and MySQL/TiDB support. Locker availability and ultrasonic/magnetic sensor states are software-managed for local demonstrations; authenticated device telemetry remains the source of physical sensor state. Wokwi is a simulation, not physical hardware.

## Organized project layout

```text
SC/
├── backend/
│   ├── manage.py
│   ├── config/
│   ├── lockers/
│   ├── ml/
│   ├── cloud/
│   ├── local_service/
│   ├── frontend/
│   ├── iot/
│   ├── deploy/
│   ├── scripts/
│   └── database/
├── iot/
│   ├── README.md
│   └── wokwi/                 # five canonical Pico W projects
├── .env
├── requirements.txt
└── README.md
```

## Demo accounts
No shared demo accounts are seeded. Students can create individual accounts using Student Registration. Admin Registration is available only until the first Admin is created; the first registration is limited to the local computer, and the backend permanently blocks further registrations.
New student registrations use a unique SR number in the fixed `UP` + six-digit format (for example, `UP253303`). Existing account identifiers are not rewritten; students can still sign in or recover access using their registered email.

## Authentication configuration

Provision the first Admin through the local first-time Admin Registration form or protected backend configuration. If using configuration, set all four environment variables before starting the backend when no Admin exists:

```bash
APP_INITIAL_ADMIN_EMAIL=<complete-admin-email>
APP_INITIAL_ADMIN_NAME=<admin-name>
APP_INITIAL_ADMIN_PASSWORD=<private-password-of-at-least-12-characters>
APP_INITIAL_ADMIN_SECURITY_CODE=<private-six-digit-code>
APP_STUDENT_EMAIL_DOMAIN=jssstu.in
APP_JWT_SECRET=<private-random-value-at-least-32-bytes>
APP_OTP_ENCRYPTION_SECRET=<private-random-encryption-secret>
```

- Initial Admin provisioning hashes the password and security code and is skipped when an Admin already exists.
- The one-time registration state is stored in the database. Admin Registration uses the fixed `@jssstu.edu.in` domain.
- Leave all initial Admin variables unset when the database already contains an Admin.
- Never commit provisioning credentials or place them in frontend configuration.
- `APP_JWT_SECRET` and `APP_OTP_ENCRYPTION_SECRET` are required backend secrets. Generate private values locally; they are not checked into source control.
- `APP_OTP_ENCRYPTION_KEY` remains accepted as a compatibility alias when running older local configurations.
- Admin login requires password verification followed by a short-lived security challenge.

## Run locally

Requirements: Python 3.12+, native MySQL or TiDB for database development, and the dependencies in `requirements.txt`.

```bash
cd /path/to/SC
# Keep an existing .env; copy the example only if one does not exist.
test -f .env || cp .env.example .env
brew services start mysql
set -a
source .env
set +a
test -x backend/.venv/bin/python || python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r requirements.txt
cd backend
./.venv/bin/python manage.py check
./.venv/bin/python manage.py runserver 127.0.0.1:8000
```

Open `http://127.0.0.1:8000/`. Do not run migrations unless an authorized schema change is explicitly planned. Ensure `.env` contains the non-secret database settings in `.env.example` plus private local credentials; do not overwrite an existing `.env`. For a TiDB Cloud connection, set `DB_HOST`, `DB_PORT=4000`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`, `DB_SSL_MODE=VERIFY_IDENTITY`, and `DB_SSL_CA` to the CA file required by the cluster. Django rejects a missing CA file or a non-verifying TLS mode. TLS verification is never disabled. The database settings do not synchronize native MySQL and TiDB Cloud.

The local location-verification and door-control modes default to disabled. Setting either to `simulation` is only for local demonstrations and does not actuate physical hardware. The Locker & Sensors page labels software-generated readings separately from persisted device telemetry.

## Run with MySQL

```bash
docker compose up -d mysql backend
```

The Django settings use database `smart_lockers` with environment overrides (`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`). Set `APP_JWT_SECRET` and `APP_OTP_ENCRYPTION_SECRET` before starting the backend. For Docker Compose, put private `DB_PASSWORD`, `MYSQL_ROOT_PASSWORD`, `APP_JWT_SECRET`, and `APP_OTP_ENCRYPTION_SECRET` values in the ignored root `.env` file; Compose fails rather than using committed password defaults.

## Local and cloud observers

Admins can query `GET /api/observers/status` for local API/database status, locker telemetry freshness, sensor faults, and 24-hour source counts. The cloud observer reports `NOT_CONFIGURED` by default; it does not infer that the primary database is TiDB or claim cloud connectivity.

To configure a separate cloud MySQL/TiDB observer, set `CLOUD_DB_HOST`, `CLOUD_DB_NAME`, `CLOUD_DB_USER`, `CLOUD_DB_PASSWORD`, and `CLOUD_DB_SSL_CA` to owner-provided values and the actual CA file. `CLOUD_DB_SSL_MODE` must remain `VERIFY_IDENTITY`; an absent CA, missing settings, or non-verifying mode prevents the cloud connection from being configured. In containers, mount the CA file read-only at the path supplied by `CLOUD_DB_SSL_CA`. The observer is read-only and does not apply schema migrations.

## Sensor machine-learning models

The pipeline intentionally trains exactly two models: Random Forest occupancy classification and Isolation Forest anomaly detection. From `backend/`, run `./.venv/bin/python -m ml.train`; it deterministically generates `ml/data/sensor_dataset.csv`, applies an 80/20 split with seed 42, and saves the two reloadable models plus held-out metrics/confusion matrices under `ml/artifacts/`. The current checked-in dataset is entirely labelled `SYNTHETIC`; its scores are not real-device accuracy claims and predictions must not control locker allocation or physical doors.

To add actual owner-provided sensor exports, pass `--observed-csv /secure/path/to/readings.csv` with columns `locker_code,distance_cm,door_status,ultrasonic_status,magnetic_status,availability,source,overall_health`. Observed `PICO_W`, `MANUAL`, and other source labels remain distinct from synthetic rows. Admin-only predictions are available at `POST /api/ml/predict/occupancy` and `POST /api/ml/predict/anomaly`; the endpoints return 503 when the trained artifacts or matching sklearn/joblib versions are unavailable.

## Admin five-locker 3D view

The Admin Lockers page includes a supplemental Three.js view for exactly `LOCKER_001` through `LOCKER_005`. It displays API-reported state only, exposes sensor/connection details, and keeps the existing 2D locker management controls available. The prebuilt Django static bundle is served directly; WebGL/API failures are shown in the view rather than replaced with fabricated locker state.

## Wokwi IoT simulation

The canonical local simulations are five independent Raspberry Pi Pico W
projects under [`iot/wokwi/`](iot/wokwi/), mapped to lockers 001–005. Their
source URLs, GPIO wiring, setup, sensor logic, and tests are documented in
[`iot/README.md`](iot/README.md) and [`iot/wokwi/README.md`](iot/wokwi/README.md).

Each firmware keeps `API_ENABLED = False`. If separately enabled after the
Django endpoint, per-locker `X-IoT-Token` authentication, and live database
schema are verified, the adapter posts to `POST /api/sensors/readings/` with
`source: "PICO_W"`. Local private tokens belong in each ignored
`iot/wokwi/locker_00x/secrets.py`; do not commit or upload them. The backend
IoT API and software simulator remain separate under `backend/lockers/`.

## End-to-end workflow

1. Admin finds a student by SR number or email and registers a named parcel.
2. The backend automatically allocates an eligible software-managed locker, or Admin selects one that is available, enabled, clear according to its simulated ultrasonic sensor, and closed according to its simulated magnetic sensor. Physical hardware connectivity is not required for allocation.
3. Admin confirms placement using either the healthy simulated ultrasonic/magnetic states or, for a physical integration, authenticated hardware telemetry.
4. The Student dashboard displays every registered parcel and persistent notifications. Pickup codes are not shown until the student completes the configured location-verification step and CAPTCHA.
5. In local simulation mode, the authenticated student’s valid, unexpired, unused pickup code records the parcel as collected and releases the simulated locker. No physical door is actuated, and the simulated sensor state is clearly identified. Physical collection must use an actuator and sensor-confirmed closure.
7. Audit history records the operational events.

## API routes

- `GET /api/auth/admin/registration-status`
- `POST /api/auth/admin/register` (local computer only; one-time)
- `POST /api/auth/login/prepare`
- `POST /api/auth/login/verify`
- `POST /api/auth/admin/challenge`
- `POST /api/auth/student/register`
- `POST /api/auth/password-reset/start`
- `GET /api/auth/me`
- `GET/POST /api/lockers`
- `POST /api/lockers/{id}/simulation/check` (check one locker without changing physical telemetry)
- `PUT /api/lockers/{id}/simulation` (Admin software-only sensor state controls)
- `POST /api/lockers/{id}/door`
- `PUT /api/lockers/{id}/location` (`{"latitude":12.3,"longitude":76.6,"radiusMeters":50}`; Admin can also configure this on Locker & Sensors)
- `POST /api/lockers/{id}/health-check`
- `GET /api/parcels`
- `POST /api/parcels`
- `POST /api/parcels/{id}/allocate`
- `POST /api/allocations/manual`
- `POST /api/allocations/demo` (Wokwi profile only; configured simulated lockers only)
- `POST /api/parcels/{id}/confirm-placement`
- `GET /api/student/parcels`
- `GET /api/student/parcels/{id}/location-verification/mode`
- `POST /api/student/parcels/{id}/location-verification`
- `POST /api/student/parcels/{id}/otp`
- `POST /api/student/parcels/{id}/open`
- `POST /api/student/parcels/{id}/simulate-close` (testing simulation only)
- `POST /api/student/parcels/{id}/confirm-collection`
- `GET /api/student/notifications`
- `PATCH /api/student/notifications/{id}/read`
- `POST /api/sensors/readings/` (authenticated device sensor ingestion)
- `POST /api/iot/lockers/{code}/telemetry` (separate legacy telemetry route)
- `GET /api/alerts`
- `GET /api/history`

Django REST permissions enforce account roles on protected routes independent of the frontend role-selection control. IoT telemetry uses `X-IoT-Token` authentication. Location verification and door control default to disabled. Set them to `simulation` only for local academic demonstrations. Physical collection remains unavailable without a real configured actuator, recent authenticated hardware telemetry, and sensor-confirmed door closure.

Existing parcel rows are retained during schema updates; rows without a parcel name are labeled with their tracking code. Legacy plaintext pickup-code values are cleared at startup, and students must use the new location-verified flow for future codes.
