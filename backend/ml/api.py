import json
import logging
import pickle
from pathlib import Path

import joblib
import sklearn
from django.conf import settings
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from lockers.models import UserAccount

from .dataset import FEATURE_COLUMNS


logger = logging.getLogger(__name__)
MODEL_FILES = {
    "occupancy": "random_forest_occupancy.joblib",
    "anomaly": "isolation_forest_anomaly.joblib",
}


class ModelArtifactError(RuntimeError):
    pass


class SensorModelInputSerializer(serializers.Serializer):
    distance_cm = serializers.FloatField(
        required=False,
        allow_null=True,
        min_value=-1,
        max_value=1000,
    )
    door_status = serializers.ChoiceField(choices=("OPEN", "CLOSED"))
    ultrasonic_status = serializers.ChoiceField(choices=("HEALTHY", "UNHEALTHY"))
    magnetic_status = serializers.ChoiceField(choices=("HEALTHY", "UNHEALTHY"))
    source = serializers.ChoiceField(
        choices=(
            "PHYSICAL",
            "PICO_W",
            "WOKWI_SIMULATED",
            "SOFTWARE_SIMULATED",
            "MANUAL",
            "SYNTHETIC",
        )
    )


def load_model(artifact_dir: Path, model_name: str):
    artifact_name = MODEL_FILES[model_name]
    metrics_path = artifact_dir / "metrics.json"
    metadata = json.loads(metrics_path.read_text(encoding="utf-8"))
    environment = metadata["environment"]
    if (
        environment.get("scikitLearn") != sklearn.__version__
        or environment.get("joblib") != joblib.__version__
    ):
        raise ModelArtifactError(
            "Model artifacts were trained with different scikit-learn or joblib versions."
        )
    return joblib.load(artifact_dir / artifact_name), metadata


class SensorModelPredictionView(APIView):
    permission_classes = (IsAuthenticated,)
    model_name = ""

    def post(self, request):
        if request.user.role != UserAccount.Role.ADMIN:
            return Response(
                {"message": "Admin access required"},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = SensorModelInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        features = {
            "distance_cm": -1.0 if data.get("distance_cm") is None else data["distance_cm"],
            "door_open": int(data["door_status"] == "OPEN"),
            "ultrasonic_healthy": int(data["ultrasonic_status"] == "HEALTHY"),
            "magnetic_healthy": int(data["magnetic_status"] == "HEALTHY"),
            "source": data["source"],
        }
        model_input = [[features[column] for column in FEATURE_COLUMNS]]

        try:
            model, metadata = load_model(settings.ML_ARTIFACT_DIR, self.model_name)
        except (
            OSError,
            EOFError,
            ImportError,
            KeyError,
            ModelArtifactError,
            pickle.UnpicklingError,
            ValueError,
        ):
            logger.exception("Could not load the %s sensor model.", self.model_name)
            return Response(
                {"message": "The requested model is unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        if self.model_name == "occupancy":
            prediction = int(model.predict(model_input)[0])
            classes = list(model.named_steps["classifier"].classes_)
            probabilities = model.predict_proba(model_input)[0]
            return Response(
                {
                    "model": "RandomForestClassifier",
                    "availability": "OCCUPIED" if prediction else "AVAILABLE",
                    "probabilities": {
                        "AVAILABLE": float(probabilities[classes.index(0)]),
                        "OCCUPIED": float(probabilities[classes.index(1)]),
                    },
                    "trainingData": metadata["dataset"],
                }
            )

        prediction = int(model.predict(model_input)[0])
        score = float(model.score_samples(model_input)[0])
        return Response(
            {
                "model": "IsolationForest",
                "anomaly": prediction == -1,
                "score": score,
                "trainingData": metadata["dataset"],
            }
        )


class OccupancyPredictionView(SensorModelPredictionView):
    model_name = "occupancy"


class AnomalyPredictionView(SensorModelPredictionView):
    model_name = "anomaly"
