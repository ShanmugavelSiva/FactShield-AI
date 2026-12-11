"""Fair, duplicate-aware benchmark of the Git baseline and candidate pipeline.

This script trains both models from scratch on the same rows. It never loads or
writes production/candidate model artifacts. Reports are written to a new
timestamped folder under app/ml_model/benchmark_reports/.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.calibration import calibration_curve
from sklearn.feature_extraction.text import HashingVectorizer, TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import GroupShuffleSplit
from app.legacy_preprocessing import clean_text as legacy_clean_text
from app.preprocessing import clean_text as candidate_clean_text


SEED = 42
BASE_DIR = Path(__file__).resolve().parent
MODEL_DIR = BASE_DIR / "app" / "ml_model"
FAKE_FILE = BASE_DIR / "Fake.csv"
TRUE_FILE = BASE_DIR / "True.csv"

# The current candidate script's validation-time search space. Selection is
# performed on one shared validation set; the final test set is not consulted.
CANDIDATE_CONFIGS = [
    {"name": "word_30k_C1", "analyzer": "word", "ngram_range": (1, 2), "max_features": 30000, "min_df": 2, "max_df": 0.95, "C": 1.0, "class_weight": None},
    {"name": "word_50k_C0_5", "analyzer": "word", "ngram_range": (1, 2), "max_features": 50000, "min_df": 2, "max_df": 0.95, "C": 0.5, "class_weight": None},
    {"name": "word_50k_C2", "analyzer": "word", "ngram_range": (1, 2), "max_features": 50000, "min_df": 2, "max_df": 0.95, "C": 2.0, "class_weight": None},
    {"name": "word_unigrams_C1", "analyzer": "word", "ngram_range": (1, 1), "max_features": 50000, "min_df": 2, "max_df": 0.95, "C": 1.0, "class_weight": None},
    {"name": "word_50k_C2_balanced", "analyzer": "word", "ngram_range": (1, 2), "max_features": 50000, "min_df": 2, "max_df": 0.95, "C": 2.0, "class_weight": "balanced"},
    {"name": "charwb_3_5_C1", "analyzer": "char_wb", "ngram_range": (3, 5), "max_features": 50000, "min_df": 2, "max_df": 0.95, "C": 1.0, "class_weight": None},
    {"name": "charwb_3_5_C1_balanced", "analyzer": "char_wb", "ngram_range": (3, 5), "max_features": 50000, "min_df": 2, "max_df": 0.95, "C": 1.0, "class_weight": "balanced"},
]


def _load_shared_records() -> tuple[pd.DataFrame, list[dict], dict]:
    parts = []
    source_stats = {}
    for path, label, source in ((FAKE_FILE, 0, "Fake.csv"), (TRUE_FILE, 1, "True.csv")):
        frame = pd.read_csv(path)
        if not {"title", "text"}.issubset(frame.columns):
            raise ValueError(f"{source} must contain title and text columns")
        source_stats[source] = {
            "rows": int(len(frame)),
            "columns": frame.columns.tolist(),
            "missing_values": {key: int(value) for key, value in frame.isna().sum().items()},
            "empty_title_rows": int(frame.title.fillna("").astype(str).str.strip().eq("").sum()),
            "empty_text_rows": int(frame.text.fillna("").astype(str).str.strip().eq("").sum()),
        }
        frame = frame.reset_index(names="source_row")
        frame["source_file"] = source
        frame["label"] = label
        frame["raw_content"] = frame.title.fillna("").astype(str) + " " + frame.text.fillna("").astype(str)
        frame["legacy_text"] = frame.raw_content.map(legacy_clean_text)
        frame["candidate_text"] = frame.raw_content.map(candidate_clean_text)
        frame["article_word_count"] = frame.raw_content.str.split().str.len()
        parts.append(frame)
    data = pd.concat(parts, ignore_index=True)
    excluded: list[dict] = []

    # Reproduce the legacy preprocessing order: clean using its cleaner, remove
    # empty content, then keep the first occurrence of each cleaned article.
    for idx in data.index[data.legacy_text.eq("")]:
        row = data.loc[idx]
        excluded.append({"source_file": row.source_file, "source_row": int(row.source_row), "reason": "legacy_cleaner_empty"})
    data = data.loc[~data.legacy_text.eq("")].copy()
    conflict_counts = data.groupby("legacy_text").label.nunique()
    conflict_texts = set(conflict_counts[conflict_counts > 1].index)
    exact_conflict_rows = data[data.legacy_text.isin(conflict_texts)]
    duplicate_mask = data.legacy_text.duplicated(keep="first")
    for _, row in data.loc[duplicate_mask].iterrows():
        reason = "legacy_exact_duplicate_conflicting_label" if row.legacy_text in conflict_texts else "legacy_exact_duplicate_same_label"
        excluded.append({"source_file": row.source_file, "source_row": int(row.source_row), "reason": reason})
    data = data.loc[~duplicate_mask].copy().reset_index(drop=True)
    stats = {
        "input_rows": int(sum(item["rows"] for item in source_stats.values())),
        "input_class_counts": {"0": source_stats["Fake.csv"]["rows"], "1": source_stats["True.csv"]["rows"]},
        "source_quality": source_stats,
        "exact_conflicting_legacy_text_groups_before_legacy_dedup": int(len(conflict_texts)),
        "rows_in_exact_conflicting_legacy_text_groups": int(len(exact_conflict_rows)),
        "retained_rows_after_original_preprocessing_and_dedup": int(len(data)),
        "retained_class_counts": {str(key): int(value) for key, value in data.label.value_counts().sort_index().items()},
        "excluded_record_counts_by_reason": {},
    }
    for item in excluded:
        stats["excluded_record_counts_by_reason"][item["reason"]] = stats["excluded_record_counts_by_reason"].get(item["reason"], 0) + 1
    return data, excluded, stats


def _duplicate_groups(legacy_texts: list[str], candidate_texts: list[str]) -> tuple[np.ndarray, list[dict]]:
    """Deterministic exact and word-shingle SimHash grouping before splitting."""
    if len(legacy_texts) != len(candidate_texts):
        raise ValueError("Legacy and candidate views must contain the same records")
    size = len(legacy_texts)
    parent = list(range(size))

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: int, right: int) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    shingler = HashingVectorizer(analyzer="word", ngram_range=(3, 3), n_features=2**14, alternate_sign=False, binary=True, norm=None)
    matrix = shingler.transform(legacy_texts)
    projection_rng = np.random.RandomState(SEED)
    projection = projection_rng.choice(np.array([-1, 1], dtype=np.int8), size=(2**14, 64))
    projected = matrix @ projection
    signatures = np.zeros(size, dtype=np.uint64)
    for bit in range(64):
        signatures |= (projected[:, bit] >= 0).astype(np.uint64) << np.uint64(bit)

    exact_seen: dict[str, int] = {}
    candidate_exact_seen: dict[str, int] = {}
    bands: dict[tuple[int, int], list[int]] = {}
    pairs: set[tuple[int, int]] = set()
    for index, text in enumerate(legacy_texts):
        if text in exact_seen:
            union(index, exact_seen[text])
        else:
            exact_seen[text] = index
        candidate_text = candidate_texts[index]
        if candidate_text in candidate_exact_seen:
            union(index, candidate_exact_seen[candidate_text])
        else:
            candidate_exact_seen[candidate_text] = index
        signature = int(signatures[index])
        for band in range(8):
            key = (band, (signature >> (band * 8)) & 0xFF)
            for other in bands.get(key, ()):
                pairs.add((other, index))
            bands.setdefault(key, []).append(index)

    near_pairs = []
    for left, right in pairs:
        distance = int(signatures[left] ^ signatures[right]).bit_count()
        if distance <= 4:
            union(left, right)
            near_pairs.append({"left_retained_index": left, "right_retained_index": right, "simhash_hamming": distance})
    root_to_group: dict[int, int] = {}
    group_ids = np.empty(size, dtype=np.int64)
    for index in range(size):
        root = find(index)
        root_to_group.setdefault(root, len(root_to_group))
        group_ids[index] = root_to_group[root]
    return group_ids, near_pairs


def _make_splits(data: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, list[dict]]:
    group_ids, near_pairs = _duplicate_groups(data.legacy_text.tolist(), data.candidate_text.tolist())
    data = data.copy()
    data["duplicate_group"] = group_ids
    outer = GroupShuffleSplit(n_splits=1, test_size=0.15, random_state=SEED)
    train_val_idx, test_idx = next(outer.split(data, data.label, groups=data.duplicate_group))
    train_val = data.iloc[train_val_idx].reset_index(drop=True)
    test = data.iloc[test_idx].reset_index(drop=True)
    inner = GroupShuffleSplit(n_splits=1, test_size=0.1765, random_state=SEED + 1)
    train_idx, validation_idx = next(inner.split(train_val, train_val.label, groups=train_val.duplicate_group))
    train = train_val.iloc[train_idx].reset_index(drop=True)
    validation = train_val.iloc[validation_idx].reset_index(drop=True)

    group_sets = {"train": set(train.duplicate_group), "validation": set(validation.duplicate_group), "test": set(test.duplicate_group)}
    assert not (group_sets["train"] & group_sets["validation"])
    assert not (group_sets["train"] & group_sets["test"])
    assert not (group_sets["validation"] & group_sets["test"])
    for field in ("legacy_text", "candidate_text"):
        text_sets = {name: set(frame[field]) for name, frame in (("train", train), ("validation", validation), ("test", test))}
        assert not (text_sets["train"] & text_sets["validation"])
        assert not (text_sets["train"] & text_sets["test"])
        assert not (text_sets["validation"] & text_sets["test"])
    return train, validation, test, near_pairs


def _metric_report(y_true: np.ndarray, y_pred: np.ndarray, fake_probabilities: np.ndarray) -> dict:
    matrix = confusion_matrix(y_true, y_pred, labels=[0, 1])
    fake_as_fake, fake_as_real, real_as_fake, real_as_real = (int(value) for value in matrix.ravel())
    fake_count = fake_as_fake + fake_as_real
    real_count = real_as_fake + real_as_real
    frac_pos, mean_pred = calibration_curve((y_true == 0).astype(int), fake_probabilities, n_bins=10, strategy="quantile")
    return {
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "fake_precision": float(precision_score(y_true, y_pred, pos_label=0, zero_division=0)),
        "fake_recall": float(recall_score(y_true, y_pred, pos_label=0, zero_division=0)),
        "fake_f1": float(f1_score(y_true, y_pred, pos_label=0, zero_division=0)),
        "real_precision": float(precision_score(y_true, y_pred, pos_label=1, zero_division=0)),
        "real_recall": float(recall_score(y_true, y_pred, pos_label=1, zero_division=0)),
        "real_f1": float(f1_score(y_true, y_pred, pos_label=1, zero_division=0)),
        "macro_f1": float(f1_score(y_true, y_pred, average="macro", zero_division=0)),
        "weighted_f1": float(f1_score(y_true, y_pred, average="weighted", zero_division=0)),
        "confusion_matrix_actual_rows_predicted_columns_fake_real": matrix.tolist(),
        "real_as_fake_false_positive_rate": float(real_as_fake / real_count) if real_count else 0.0,
        "fake_as_real_false_negative_rate": float(fake_as_real / fake_count) if fake_count else 0.0,
        "roc_auc_fake": float(roc_auc_score((y_true == 0).astype(int), fake_probabilities)),
        "pr_auc_fake": float(average_precision_score((y_true == 0).astype(int), fake_probabilities)),
        "fake_probability_calibration": {
            "brier_score": float(np.mean((fake_probabilities - (y_true == 0).astype(float)) ** 2)),
            "mean_predicted_by_quantile_bin": mean_pred.tolist(),
            "observed_fake_fraction_by_quantile_bin": frac_pos.tolist(),
        },
    }


def _legacy_components() -> tuple[TfidfVectorizer, LogisticRegression]:
    """Original vectorizer and estimator parameters from Git commit 14a20d5."""
    return (
        TfidfVectorizer(max_features=50000, ngram_range=(1, 2), min_df=2, max_df=0.95, sublinear_tf=True),
        LogisticRegression(max_iter=2000, class_weight="balanced", random_state=42),
    )


def _candidate_components(config: dict) -> tuple[TfidfVectorizer, LogisticRegression]:
    vectorizer = TfidfVectorizer(
        analyzer=config["analyzer"], ngram_range=tuple(config["ngram_range"]),
        max_features=config["max_features"], min_df=config["min_df"],
        max_df=config["max_df"], sublinear_tf=True, strip_accents="unicode",
    )
    model = LogisticRegression(C=config["C"], max_iter=2000, class_weight=config["class_weight"], random_state=SEED, solver="liblinear")
    return vectorizer, model


def _fit_and_score(vectorizer: TfidfVectorizer, model: LogisticRegression, fit_text: list[str], y_fit: pd.Series, score_text: list[str], y_score: pd.Series) -> tuple[dict, np.ndarray, np.ndarray]:
    fit_matrix = vectorizer.fit_transform(fit_text)
    model.fit(fit_matrix, y_fit)
    score_matrix = vectorizer.transform(score_text)
    predictions = model.predict(score_matrix)
    fake_probability = model.predict_proba(score_matrix)[:, list(model.classes_).index(0)]
    return _metric_report(y_score.to_numpy(), predictions, fake_probability), predictions, fake_probability


def main() -> None:
    data, excluded_records, data_stats = _load_shared_records()
    train, validation, test, near_pairs = _make_splits(data)
    baseline_vectorizer, baseline_model = _legacy_components()
    baseline_validation, _, _ = _fit_and_score(
        baseline_vectorizer, baseline_model, train.legacy_text.tolist(), train.label,
        validation.legacy_text.tolist(), validation.label,
    )

    validation_search = []
    for config in CANDIDATE_CONFIGS:
        vectorizer, model = _candidate_components(config)
        metrics, _, _ = _fit_and_score(
            vectorizer, model, train.candidate_text.tolist(), train.label,
            validation.candidate_text.tolist(), validation.label,
        )
        validation_search.append({
            "config": config,
            "validation_metrics": metrics,
            "selection_score_macro_f1_minus_0_15_fpr": metrics["macro_f1"] - 0.15 * metrics["real_as_fake_false_positive_rate"],
        })
    selected = max(validation_search, key=lambda item: (item["selection_score_macro_f1_minus_0_15_fpr"], item["validation_metrics"]["pr_auc_fake"]))
    selected_config = selected["config"]

    # Once validation has selected the candidate configuration, both final
    # estimators are refit on exactly the same train+validation rows.
    development = pd.concat([train, validation], ignore_index=True)
    final_baseline_vectorizer, final_baseline_model = _legacy_components()
    baseline_test, baseline_predictions, baseline_probabilities = _fit_and_score(
        final_baseline_vectorizer, final_baseline_model, development.legacy_text.tolist(), development.label,
        test.legacy_text.tolist(), test.label,
    )
    final_candidate_vectorizer, final_candidate_model = _candidate_components(selected_config)
    candidate_test, candidate_predictions, candidate_probabilities = _fit_and_score(
        final_candidate_vectorizer, final_candidate_model, development.candidate_text.tolist(), development.label,
        test.candidate_text.tolist(), test.label,
    )

    def length_metrics(frame: pd.DataFrame, predictions: np.ndarray, probabilities: np.ndarray) -> dict:
        outputs = {}
        boundaries = (("under_100", 0, 100), ("100_to_299", 100, 300), ("300_to_599", 300, 600), ("600_plus", 600, float("inf")))
        for name, lower, upper in boundaries:
            mask = ((frame.article_word_count >= lower) & (frame.article_word_count < upper)).to_numpy()
            if not mask.any():
                continue
            metrics = _metric_report(frame.loc[mask, "label"].to_numpy(), predictions[mask], probabilities[mask])
            outputs[name] = {"rows": int(mask.sum()), **metrics}
        return outputs

    # Reuse final test predictions for article-length slices.
    baseline_test["by_article_length"] = length_metrics(test, baseline_predictions, baseline_probabilities)
    candidate_test["by_article_length"] = length_metrics(test, candidate_predictions, candidate_probabilities)
    group_sets = {name: set(frame.duplicate_group) for name, frame in (("train", train), ("validation", validation), ("test", test))}
    group_overlaps = {
        "train_validation": len(group_sets["train"] & group_sets["validation"]),
        "train_test": len(group_sets["train"] & group_sets["test"]),
        "validation_test": len(group_sets["validation"] & group_sets["test"]),
    }
    split_summary = {
        name: {
            "rows": int(len(frame)),
            "class_counts": {"FAKE_0": int((frame.label == 0).sum()), "REAL_1": int((frame.label == 1).sum())},
            "duplicate_groups": int(frame.duplicate_group.nunique()),
        }
        for name, frame in (("train", train), ("validation", validation), ("test", test))
    }
    assert all(value == 0 for value in group_overlaps.values())

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_dir = MODEL_DIR / "benchmark_reports" / f"benchmark_{timestamp}"
    output_dir.mkdir(parents=True, exist_ok=False)
    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "seed": SEED,
        "git_baseline_commit": "14a20d5",
        "labels": {"0": "FAKE", "1": "REAL"},
        "baseline_reproduction": {
            "preprocessing": "Exact clean_text from Git 14a20d5: lowercase; remove URLs; remove all non-ASCII letters; squeeze whitespace. Then remove empty strings and drop duplicate cleaned content keeping first, matching the legacy train_model.py order.",
            "vectorizer": {"max_features": 50000, "ngram_range": [1, 2], "min_df": 2, "max_df": 0.95, "sublinear_tf": True, "other_parameters": "TfidfVectorizer defaults"},
            "logistic_regression": {"max_iter": 2000, "class_weight": "balanced", "random_state": 42, "other_parameters": "LogisticRegression defaults (including solver and C)"},
            "legacy_unstratified_split_replaced": "The original random stratified 80/20 split is intentionally replaced by the required shared duplicate-aware train/validation/test groups.",
        },
        "candidate_reproduction": {
            "preprocessing": "Current candidate cleaner from frontend/backend/train_model.py.",
            "selection": "All current candidate configurations scored on the shared validation set. Select by macro-F1 - 0.15 * real-as-fake FPR, then fake PR-AUC. Test rows were not used for selection.",
            "selected_config": selected_config,
            "all_validation_config_metrics": validation_search,
        },
        "data": data_stats,
        "excluded_records": excluded_records,
        "duplicate_grouping": {
            "method": "Deterministic sparse word 3-gram SimHash, 64-bit signatures, banded candidate pairs, merge when Hamming distance <= 4; exact cleaned legacy duplicates are included in groups.",
            "near_duplicate_pairs_merged": len(near_pairs),
            "duplicate_groups": int(sum(frame.duplicate_group.nunique() for frame in (train, validation, test))),
            "near_duplicate_pair_details": near_pairs,
        },
        "splits": split_summary,
        "final_fit_rows_per_model": int(len(development)),
        "duplicate_group_overlaps": group_overlaps,
        "same_test_rows_for_both_models": True,
        "test_used_for_tuning": False,
        "validation_metrics": {"baseline_fixed_original_config": baseline_validation, "candidate_selected_config": selected["validation_metrics"]},
        "test_metrics": {"recreated_original_baseline": baseline_test, "candidate": candidate_test},
        "comparison_interpretation": {
            "real_false_positive_delta_count": int(round((baseline_test["real_as_fake_false_positive_rate"] - candidate_test["real_as_fake_false_positive_rate"]) * int((test.label == 1).sum()))),
            "fake_false_negative_delta_count": int(round((candidate_test["fake_as_real_false_negative_rate"] - baseline_test["fake_as_real_false_negative_rate"]) * int((test.label == 0).sum()))),
            "note": "Compare the paired confusion matrices and macro-F1. A lower real-as-fake rate accompanied by more fake-as-real misses is an error tradeoff, not an across-the-board improvement.",
        },
        "artifacts_written": "Only this report and excluded-record audit are written. No model/vectorizer pickle is saved or overwritten.",
    }
    report_path = output_dir / "benchmark_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    (output_dir / "excluded_records.json").write_text(json.dumps(excluded_records, indent=2), encoding="utf-8")

    def fmt(metrics: dict) -> str:
        return f"| {metrics['accuracy']:.4f} | {metrics['fake_precision']:.4f} | {metrics['fake_recall']:.4f} | {metrics['fake_f1']:.4f} | {metrics['real_precision']:.4f} | {metrics['real_recall']:.4f} | {metrics['real_f1']:.4f} | {metrics['macro_f1']:.4f} | {metrics['weighted_f1']:.4f} | {metrics['real_as_fake_false_positive_rate']:.4f} | {metrics['fake_as_real_false_negative_rate']:.4f} | {metrics['roc_auc_fake']:.4f} | {metrics['pr_auc_fake']:.4f} |"

    summary = [
        "# Fair model benchmark",
        "",
        f"Run: {report['created_at_utc']} (seed {SEED})",
        f"Original implementation: Git commit `{report['git_baseline_commit']}`.",
        "",
        "## Held-out test metrics",
        "",
        "| Model | Accuracy | Fake P | Fake R | Fake F1 | Real P | Real R | Real F1 | Macro F1 | Weighted F1 | Real→Fake FPR | Fake→Real FNR | Fake ROC-AUC | Fake PR-AUC |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        "| Recreated original | " + fmt(baseline_test)[2:],
        "| Candidate | " + fmt(candidate_test)[2:],
        "",
        "Confusion matrices (rows actual FAKE, REAL; columns predicted FAKE, REAL):",
        "",
        f"- Recreated original: `{baseline_test['confusion_matrix_actual_rows_predicted_columns_fake_real']}`",
        f"- Candidate: `{candidate_test['confusion_matrix_actual_rows_predicted_columns_fake_real']}`",
        "",
        f"Candidate configuration selected on validation: `{selected_config['name']}`.",
        f"Validation selection score: macro-F1 - 0.15 × real-as-fake FPR; validation configs tried: {len(validation_search)}.",
        "",
        "## Split counts and leakage checks",
        "",
        f"- Train: {len(train):,} rows ({int((train.label == 0).sum()):,} FAKE, {int((train.label == 1).sum()):,} REAL).",
        f"- Validation: {len(validation):,} rows ({int((validation.label == 0).sum()):,} FAKE, {int((validation.label == 1).sum()):,} REAL).",
        f"- Test: {len(test):,} rows ({int((test.label == 0).sum()):,} FAKE, {int((test.label == 1).sum()):,} REAL).",
        f"- Both final models fit the same {len(development):,} train+validation rows; they were scored on the same {len(test):,} test rows.",
        f"- Duplicate-group overlaps train/validation, train/test, validation/test: `{group_overlaps}`.",
        "- Test data was not used for model selection.",
        "",
        "## Test metrics by article length",
        "",
        "| Length | Rows | Model | Accuracy | Fake P/R/F1 | Real P/R/F1 | Macro F1 | Real→Fake FPR | Fake→Real FNR | ROC-AUC | PR-AUC |",
        "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for length in ("under_100", "100_to_299", "300_to_599", "600_plus"):
        for model_name, metrics in (("Original", baseline_test["by_article_length"].get(length)), ("Candidate", candidate_test["by_article_length"].get(length))):
            if metrics is None:
                continue
            summary.append(f"| {length.replace('_', ' ')} | {metrics['rows']} | {model_name} | {metrics['accuracy']:.4f} | {metrics['fake_precision']:.4f}/{metrics['fake_recall']:.4f}/{metrics['fake_f1']:.4f} | {metrics['real_precision']:.4f}/{metrics['real_recall']:.4f}/{metrics['real_f1']:.4f} | {metrics['macro_f1']:.4f} | {metrics['real_as_fake_false_positive_rate']:.4f} | {metrics['fake_as_real_false_negative_rate']:.4f} | {metrics['roc_auc_fake']:.4f} | {metrics['pr_auc_fake']:.4f} |")
    summary.extend(["", "## Interpretation", "", report["comparison_interpretation"]["note"], "", "The baseline is recreated from the committed source, not loaded from the existing production artifact. Both fitted pipelines use shared rows and the same final test examples. The benchmark uses a new group-aware split, so its results can differ from prior reports.", ""])
    (output_dir / "benchmark_summary.md").write_text("\n".join(summary), encoding="utf-8")
    print(json.dumps({"report_path": str(report_path), "summary_path": str(output_dir / "benchmark_summary.md"), "selected_candidate_config": selected_config, "test_metrics": report["test_metrics"], "splits": split_summary, "duplicate_group_overlaps": group_overlaps}, indent=2))


if __name__ == "__main__":
    main()
