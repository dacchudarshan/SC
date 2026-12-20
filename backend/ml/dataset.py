import csv
import math
import random
from collections.abc import Iterable, Mapping
from pathlib import Path


FEATURE_COLUMNS = (
    "distance_cm",
    "door_open",
    "ultrasonic_healthy",
    "magnetic_healthy",
    "source",
)
LABEL_COLUMNS = ("availability_label", "anomaly_label")
DATASET_COLUMNS = (
    "locker_code",
    *FEATURE_COLUMNS,
    *LABEL_COLUMNS,
    "dataset_kind",
)


def generate_synthetic_readings(count: int = 500, seed: int = 42) -> list[dict[str, object]]:
    generator = random.Random(seed)
    rows = []
    for index in range(count):
        occupied = generator.randrange(2)
        anomaly = generator.random() < 0.12
        distance = generator.uniform(3.0, 18.0) if occupied else generator.uniform(25.0, 180.0)
        door_open = int(occupied and generator.random() < 0.08)
        ultrasonic_healthy = 0 if anomaly and index % 2 == 0 else 1
        magnetic_healthy = 0 if anomaly and index % 2 == 1 else 1
        if anomaly and index % 7 == 0:
            distance = generator.choice((0.5, 401.0))
        rows.append(
            {
                "locker_code": f"{index % 5 + 1:03d}",
                "distance_cm": round(distance, 2),
                "door_open": door_open,
                "ultrasonic_healthy": ultrasonic_healthy,
                "magnetic_healthy": magnetic_healthy,
                "source": "SYNTHETIC",
                "availability_label": occupied,
                "anomaly_label": int(anomaly),
                "dataset_kind": "SYNTHETIC",
            }
        )
    return rows


def normalize_observed_reading(reading: Mapping[str, object]) -> dict[str, object]:
    distance = reading.get("distance_cm")
    if distance is None:
        distance = -1.0
    availability = reading.get("availability")
    source = reading.get("source")
    ultrasonic_status = reading.get("ultrasonic_status")
    magnetic_status = reading.get("magnetic_status")
    if not isinstance(source, str) or not source:
        raise ValueError("Observed readings require a non-empty source label.")
    if availability not in {"AVAILABLE", "OCCUPIED"}:
        raise ValueError("Observed readings require AVAILABLE or OCCUPIED availability.")
    if not isinstance(distance, (int, float)):
        raise ValueError("Observed reading distance must be numeric or null.")
    if not math.isfinite(distance):
        raise ValueError("Observed reading distance must be finite.")
    anomaly = (
        reading.get("overall_health") == "FAULT"
        or ultrasonic_status != "HEALTHY"
        or magnetic_status != "HEALTHY"
        or not 2 <= distance <= 400
    )
    locker_code = reading.get("locker_code", "UNKNOWN")
    return {
        "locker_code": str(locker_code),
        "distance_cm": float(distance),
        "door_open": int(reading.get("door_status") == "OPEN"),
        "ultrasonic_healthy": int(ultrasonic_status == "HEALTHY"),
        "magnetic_healthy": int(magnetic_status == "HEALTHY"),
        "source": source,
        "availability_label": int(availability == "OCCUPIED"),
        "anomaly_label": int(anomaly),
        "dataset_kind": "OBSERVED",
    }


def read_observed_csv(path: Path) -> list[dict[str, object]]:
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        required = {
            "locker_code",
            "distance_cm",
            "door_status",
            "ultrasonic_status",
            "magnetic_status",
            "availability",
            "source",
            "overall_health",
        }
        missing = required.difference(reader.fieldnames or ())
        if missing:
            raise ValueError(
                "Observed CSV is missing required columns: " + ", ".join(sorted(missing))
            )
        return [
            normalize_observed_reading(
                {
                    **row,
                    "distance_cm": (
                        float(row["distance_cm"]) if row["distance_cm"] else None
                    ),
                }
            )
            for row in reader
        ]


def write_dataset(path: Path, rows: Iterable[Mapping[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=DATASET_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def load_dataset(path: Path) -> list[dict[str, object]]:
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != list(DATASET_COLUMNS):
            raise ValueError("Training dataset columns do not match the expected schema.")
        rows = []
        for row in reader:
            rows.append(
                {
                    "locker_code": row["locker_code"],
                    "distance_cm": float(row["distance_cm"]),
                    "door_open": int(row["door_open"]),
                    "ultrasonic_healthy": int(row["ultrasonic_healthy"]),
                    "magnetic_healthy": int(row["magnetic_healthy"]),
                    "source": row["source"],
                    "availability_label": int(row["availability_label"]),
                    "anomaly_label": int(row["anomaly_label"]),
                    "dataset_kind": row["dataset_kind"],
                }
            )
    if not rows:
        raise ValueError("Training dataset must contain at least one row.")
    if any(row["availability_label"] not in (0, 1) or row["anomaly_label"] not in (0, 1) for row in rows):
        raise ValueError("Training labels must be binary values 0 or 1.")
    if any(not math.isfinite(row["distance_cm"]) for row in rows):
        raise ValueError("Training distances must be finite.")
    return rows
