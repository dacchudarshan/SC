import json
import tempfile
from pathlib import Path

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from lockers.models import UserAccount
from ml.dataset import (
    generate_synthetic_readings,
    load_dataset,
    normalize_observed_reading,
    write_dataset,
)
from ml.train import train_models


class SensorDatasetTests(TestCase):
    def test_synthetic_dataset_is_deterministic_and_explicitly_labelled(self):
        first = generate_synthetic_readings(count=40, seed=7)
        second = generate_synthetic_readings(count=40, seed=7)

        self.assertEqual(first, second)
        self.assertEqual({row["dataset_kind"] for row in first}, {"SYNTHETIC"})
        self.assertEqual({row["source"] for row in first}, {"SYNTHETIC"})
        self.assertEqual({row["availability_label"] for row in first}, {0, 1})
        self.assertEqual({row["anomaly_label"] for row in first}, {0, 1})

    def test_observed_manual_and_pico_readings_keep_their_source_labels(self):
        reading = {
            "locker_code": "001",
            "distance_cm": 12.5,
            "door_status": "CLOSED",
            "ultrasonic_status": "HEALTHY",
            "magnetic_status": "HEALTHY",
            "overall_health": "HEALTHY",
            "availability": "OCCUPIED",
            "source": "PICO_W",
        }

        row = normalize_observed_reading(reading)

        self.assertEqual(row["dataset_kind"], "OBSERVED")
        self.assertEqual(row["source"], "PICO_W")
        self.assertEqual(row["availability_label"], 1)
        self.assertEqual(row["anomaly_label"], 0)

    def test_training_split_metrics_and_exactly_two_model_artifacts(self):
        rows = generate_synthetic_readings(count=100, seed=7)
        with tempfile.TemporaryDirectory() as directory:
            artifact_dir = Path(directory)
            metrics = train_models(rows, artifact_dir)

            self.assertEqual(metrics["split"]["trainRows"], 80)
            self.assertEqual(metrics["split"]["testRows"], 20)
            self.assertEqual(len(metrics["modelArtifacts"]), 2)
            self.assertEqual(
                {path.name for path in artifact_dir.glob("*.joblib")},
                set(metrics["modelArtifacts"]),
            )
            self.assertEqual(
                json.loads((artifact_dir / "metrics.json").read_text())["dataset"]["totalRows"],
                100,
            )

    def test_dataset_round_trip_preserves_labels(self):
        rows = generate_synthetic_readings(count=20, seed=9)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dataset.csv"
            write_dataset(path, rows)

            self.assertEqual(load_dataset(path), rows)


class SensorModelPredictionApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = UserAccount.objects.create(
            email="ml-admin@example.test",
            name="ML Admin",
            role=UserAccount.Role.ADMIN,
            password_hash="unused",
        )

    def test_model_artifacts_reload_and_serve_both_predictions(self):
        with tempfile.TemporaryDirectory() as directory:
            artifact_dir = Path(directory)
            train_models(generate_synthetic_readings(), artifact_dir)
            with override_settings(ML_ARTIFACT_DIR=artifact_dir):
                self.client.force_authenticate(user=self.admin)
                payload = {
                    "distance_cm": 12.5,
                    "door_status": "CLOSED",
                    "ultrasonic_status": "HEALTHY",
                    "magnetic_status": "HEALTHY",
                    "source": "PICO_W",
                }
                occupancy = self.client.post(
                    "/api/ml/predict/occupancy",
                    payload,
                    format="json",
                )
                anomaly = self.client.post(
                    "/api/ml/predict/anomaly",
                    payload,
                    format="json",
                )

        self.assertEqual(occupancy.status_code, 200)
        self.assertEqual(occupancy.data["model"], "RandomForestClassifier")
        self.assertIn(occupancy.data["availability"], {"AVAILABLE", "OCCUPIED"})
        self.assertEqual(
            occupancy.data["trainingData"]["datasetKindCounts"],
            {"SYNTHETIC": 500},
        )
        self.assertAlmostEqual(
            sum(occupancy.data["probabilities"].values()),
            1.0,
            places=5,
        )
        self.assertEqual(anomaly.status_code, 200)
        self.assertEqual(anomaly.data["model"], "IsolationForest")
        self.assertEqual(
            anomaly.data["trainingData"]["datasetKindCounts"],
            {"SYNTHETIC": 500},
        )
        self.assertIsInstance(anomaly.data["anomaly"], bool)
        self.assertIsInstance(anomaly.data["score"], float)

    def test_checked_in_artifact_is_reloadable_by_the_live_api(self):
        self.client.force_authenticate(user=self.admin)

        response = self.client.post(
            "/api/ml/predict/occupancy",
            {
                "distance_cm": 12.5,
                "door_status": "CLOSED",
                "ultrasonic_status": "HEALTHY",
                "magnetic_status": "HEALTHY",
                "source": "PICO_W",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["trainingData"]["datasetKindCounts"], {"SYNTHETIC": 500})

    def test_missing_model_artifact_returns_service_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            with (
                override_settings(ML_ARTIFACT_DIR=Path(directory)),
                self.assertLogs("ml.api", level="ERROR"),
            ):
                self.client.force_authenticate(user=self.admin)
                response = self.client.post(
                    "/api/ml/predict/occupancy",
                    {
                        "distance_cm": 12.5,
                        "door_status": "CLOSED",
                        "ultrasonic_status": "HEALTHY",
                        "magnetic_status": "HEALTHY",
                        "source": "PICO_W",
                    },
                    format="json",
                )

        self.assertEqual(response.status_code, 503)

    def test_artifacts_from_different_library_versions_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            artifact_dir = Path(directory)
            (artifact_dir / "metrics.json").write_text(
                json.dumps(
                    {
                        "environment": {
                            "scikitLearn": "0.0.0",
                            "joblib": "0.0.0",
                        }
                    }
                ),
                encoding="utf-8",
            )
            with (
                override_settings(ML_ARTIFACT_DIR=artifact_dir),
                self.assertLogs("ml.api", level="ERROR"),
            ):
                self.client.force_authenticate(user=self.admin)
                response = self.client.post(
                    "/api/ml/predict/occupancy",
                    {
                        "distance_cm": 12.5,
                        "door_status": "CLOSED",
                        "ultrasonic_status": "HEALTHY",
                        "magnetic_status": "HEALTHY",
                        "source": "PICO_W",
                    },
                    format="json",
                )

        self.assertEqual(response.status_code, 503)

    def test_student_cannot_use_model_prediction_api(self):
        student = UserAccount.objects.create(
            email="ml-student@example.test",
            name="ML Student",
            role=UserAccount.Role.STUDENT,
            password_hash="unused",
        )
        self.client.force_authenticate(user=student)

        response = self.client.post(
            "/api/ml/predict/occupancy",
            {
                "distance_cm": 12.5,
                "door_status": "CLOSED",
                "ultrasonic_status": "HEALTHY",
                "magnetic_status": "HEALTHY",
                "source": "PICO_W",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 403)
