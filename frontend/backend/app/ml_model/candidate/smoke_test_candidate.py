"""Integration smoke checks for production and opt-in candidate model bundles.

Fixtures use the first labelled examples from the repository datasets. They are
only wiring checks, not held-out evaluation or claims about factual truth.
"""

from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path


CANDIDATE_DIR = Path(__file__).resolve().parent
BACKEND_DIR = CANDIDATE_DIR.parents[2]


def _first_article(filename: str) -> str:
    with (BACKEND_DIR / filename).open("r", encoding="utf-8-sig", newline="") as handle:
        row = next(csv.DictReader(handle))
    return f"{row.get('title') or ''} {row.get('text') or ''}"


def main() -> None:
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    from app import main as backend
    from app.preprocessing import clean_text as shared_candidate_cleaner

    bundles = {
        version: backend.load_model_bundle(version)
        for version in ("production", "candidate")
    }
    fixtures = {0: _first_article("Fake.csv"), 1: _first_article("True.csv")}
    response_fields = {
        "prediction", "confidence", "fake_probability", "real_probability",
        "explanation", "keywords",
    }
    results = {}

    for version, bundle in bundles.items():
        if version == "candidate":
            assert bundle.cleaner is shared_candidate_cleaner
            assert bundle.model_path == CANDIDATE_DIR / "fake_news_model.pkl"
            assert bundle.vectorizer_path == CANDIDATE_DIR / "tfidf_vectorizer.pkl"
        assert bundle.model.classes_.tolist() == [0, 1]
        assert bundle.model.coef_.shape[1] == len(bundle.vectorizer.get_feature_names_out())

        short = backend.run_prediction("A short claim with fewer than thirty words.", model_bundle=bundle)
        assert set(short) == response_fields
        assert short["prediction"] == "UNKNOWN"
        assert short["confidence"] == short["fake_probability"] == short["real_probability"] == 0.0
        assert short["keywords"] == []

        class_indices = {int(label): i for i, label in enumerate(bundle.model.classes_)}
        fixture_results = {}
        for expected_label, raw_text in fixtures.items():
            result = backend.run_prediction(raw_text, model_bundle=bundle)
            expected_name = "FAKE" if expected_label == 0 else "REAL"
            assert result["prediction"] == expected_name, (version, expected_name, result["prediction"])
            assert set(result) == response_fields
            assert abs(result["fake_probability"] + result["real_probability"] - 1.0) < 1e-8
            confidence_probability = result["fake_probability"] if expected_label == 0 else result["real_probability"]
            assert math.isclose(result["confidence"], confidence_probability, rel_tol=1e-7, abs_tol=1e-8)

            features = bundle.vectorizer.transform([bundle.cleaner(raw_text)])
            probabilities = bundle.model.predict_proba(features)[0]
            assert int(bundle.model.predict(features)[0]) == expected_label
            assert math.isclose(result["fake_probability"], float(probabilities[class_indices[0]]), rel_tol=1e-7, abs_tol=1e-8)
            assert math.isclose(result["real_probability"], float(probabilities[class_indices[1]]), rel_tol=1e-7, abs_tol=1e-8)
            assert isinstance(result["keywords"], list) and result["keywords"]
            assert {"word", "influence"}.issubset(result["keywords"][0])
            fixture_results[expected_name] = {
                "confidence": result["confidence"],
                "probability_sum": result["fake_probability"] + result["real_probability"],
                "keyword_count": len(result["keywords"]),
            }
        results[version] = {
            "model_path": str(bundle.model_path),
            "vectorizer_path": str(bundle.vectorizer_path),
            "cleaner": f"{bundle.cleaner.__module__}.{bundle.cleaner.__name__}",
            "classes": bundle.model.classes_.tolist(),
            "short_claim": "UNKNOWN with zero scores",
            "fixtures": fixture_results,
        }

    print(json.dumps({
        "status": "PASS",
        "active_default_version": backend.MODEL_VERSION,
        "response_fields": sorted(response_fields),
        "configurations": results,
        "note": "Dataset examples are smoke fixtures only; this does not establish model quality or factual truth.",
    }, indent=2))


if __name__ == "__main__":
    main()
