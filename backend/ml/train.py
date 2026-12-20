import argparse
import json
from collections import Counter
from pathlib import Path

import joblib
import sklearn
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from .dataset import (
    FEATURE_COLUMNS,
    generate_synthetic_readings,
    load_dataset,
    read_observed_csv,
    write_dataset,
)


BASE_DIR = Path(__file__).resolve().parent
DATASET_PATH = BASE_DIR / "data" / "sensor_dataset.csv"
ARTIFACT_DIR = BASE_DIR / "artifacts"
RANDOM_STATE = 42


def _feature_transformer() -> ColumnTransformer:
    return ColumnTransformer(
        [
            ("numeric", StandardScaler(), [0, 1, 2, 3]),
            (
                "source",
                OneHotEncoder(handle_unknown="ignore"),
                [4],
            ),
        ]
    )


def _binary_metrics(expected, predicted) -> dict[str, object]:
    return {
        "accuracy": float(accuracy_score(expected, predicted)),
        "precision": float(precision_score(expected, predicted, zero_division=0)),
        "recall": float(recall_score(expected, predicted, zero_division=0)),
        "f1": float(f1_score(expected, predicted, zero_division=0)),
        "confusionMatrix": confusion_matrix(expected, predicted, labels=[0, 1]).tolist(),
    }


def train_models(
    rows: list[dict[str, object]],
    artifact_dir: Path,
) -> dict[str, object]:
    if len(rows) < 10:
        raise ValueError("At least 10 labelled rows are required for an 80/20 split.")

    features = [
        [row[key] for key in FEATURE_COLUMNS]
        for row in rows
    ]
    occupancy_labels = [int(row["availability_label"]) for row in rows]
    anomaly_labels = [int(row["anomaly_label"]) for row in rows]
    if any(label not in (0, 1) for label in occupancy_labels + anomaly_labels):
        raise ValueError("Training labels must be binary values 0 or 1.")
    if len(set(occupancy_labels)) != 2 or len(set(anomaly_labels)) != 2:
        raise ValueError("Training data must include both occupancy and anomaly labels.")

    indices = list(range(len(rows)))
    train_indices, test_indices = train_test_split(
        indices,
        test_size=0.2,
        random_state=RANDOM_STATE,
        stratify=occupancy_labels,
    )
    x_train = [features[index] for index in train_indices]
    x_test = [features[index] for index in test_indices]
    y_occupancy_train = [occupancy_labels[index] for index in train_indices]
    y_occupancy_test = [occupancy_labels[index] for index in test_indices]
    y_anomaly_train = [anomaly_labels[index] for index in train_indices]
    y_anomaly_test = [anomaly_labels[index] for index in test_indices]

    occupancy_model = Pipeline(
        [
            ("features", _feature_transformer()),
            (
                "classifier",
                RandomForestClassifier(
                    n_estimators=100,
                    class_weight="balanced",
                    random_state=RANDOM_STATE,
                ),
            ),
        ]
    )
    occupancy_model.fit(x_train, y_occupancy_train)
    occupancy_predictions = occupancy_model.predict(x_test)

    anomaly_model = Pipeline(
        [
            ("features", _feature_transformer()),
            (
                "detector",
                IsolationForest(
                    n_estimators=100,
                    contamination="auto",
                    random_state=RANDOM_STATE,
                ),
            ),
        ]
    )
    anomaly_model.fit(x_train)
    anomaly_predictions = [
        int(prediction == -1)
        for prediction in anomaly_model.predict(x_test)
    ]

    artifact_dir.mkdir(parents=True, exist_ok=True)
    occupancy_path = artifact_dir / "random_forest_occupancy.joblib"
    anomaly_path = artifact_dir / "isolation_forest_anomaly.joblib"
    joblib.dump(occupancy_model, occupancy_path)
    joblib.dump(anomaly_model, anomaly_path)

    source_counts = Counter(str(row["source"]) for row in rows)
    dataset_kind_counts = Counter(str(row["dataset_kind"]) for row in rows)
    test_metrics = {
        "split": {
            "trainRows": len(train_indices),
            "testRows": len(test_indices),
            "testSize": 0.2,
            "randomState": RANDOM_STATE,
            "stratifiedBy": "availability_label",
        },
        "dataset": {
            "totalRows": len(rows),
            "sourceCounts": dict(sorted(source_counts.items())),
            "datasetKindCounts": dict(sorted(dataset_kind_counts.items())),
        },
        "environment": {
            "scikitLearn": sklearn.__version__,
            "joblib": joblib.__version__,
        },
        "randomForestOccupancy": {
            **_binary_metrics(y_occupancy_test, occupancy_predictions),
            "labels": ["AVAILABLE", "OCCUPIED"],
        },
        "isolationForestAnomaly": {
            **_binary_metrics(y_anomaly_test, anomaly_predictions),
            "labels": ["NORMAL", "ANOMALY"],
            "evaluationLabelsSource": "anomaly_label column in held-out test rows",
        },
        "modelArtifacts": [
            occupancy_path.name,
            anomaly_path.name,
        ],
    }
    (artifact_dir / "metrics.json").write_text(
        json.dumps(test_metrics, indent=2) + "\n",
        encoding="utf-8",
    )
    return test_metrics


def main() -> None:
    parser = argparse.ArgumentParser(description="Train exactly two locker sensor models.")
    parser.add_argument(
        "--observed-csv",
        type=Path,
        help="Optional owner-provided sensor export with source and labels.",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DATASET_PATH,
        help="Path to the combined labelled training CSV.",
    )
    parser.add_argument(
        "--artifact-dir",
        type=Path,
        default=ARTIFACT_DIR,
        help="Output directory for the two model files and test metrics.",
    )
    arguments = parser.parse_args()

    rows = generate_synthetic_readings()
    if arguments.observed_csv:
        rows.extend(read_observed_csv(arguments.observed_csv))
    write_dataset(arguments.dataset, rows)
    metrics = train_models(load_dataset(arguments.dataset), arguments.artifact_dir)
    print(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    main()
