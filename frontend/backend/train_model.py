"""Train and evaluate a duplicate-aware FactShield text classifier.

The production artifacts are deliberately left untouched. Candidate artifacts and
reports are written under app/ml_model/candidate_<timestamp>/.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.feature_extraction.text import HashingVectorizer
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
from sklearn.model_selection import GroupKFold, GroupShuffleSplit
from sklearn.calibration import calibration_curve
from app.legacy_preprocessing import clean_text as clean_legacy_text
from app.preprocessing import clean_text


SEED = 42
BASE_DIR = Path(__file__).resolve().parent
MODEL_DIR = BASE_DIR / "app" / "ml_model"
FAKE_FILE = BASE_DIR / "Fake.csv"
TRUE_FILE = BASE_DIR / "True.csv"


def _duplicate_groups(texts: list[str]) -> tuple[np.ndarray, list[dict]]:
    """Group exact and high-similarity articles before any split.

    Sparse word-shingle SimHash banding proposes candidates; pairs within four
    Hamming bits are merged. It is a conservative near-duplicate guard, not
    semantic matching.
    """
    size = len(texts)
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

    exact_seen: dict[str, int] = {}
    # HashingVectorizer computes all article 3-grams in compiled code. A seeded
    # random projection gives each document a stable 64-bit SimHash signature.
    shingler = HashingVectorizer(
        analyzer="word", ngram_range=(3, 3), n_features=2**14,
        alternate_sign=False, binary=True, norm=None,
    )
    shingle_matrix = shingler.transform(texts)
    projection_rng = np.random.RandomState(SEED)
    projection = projection_rng.choice(np.array([-1, 1], dtype=np.int8), size=(2**14, 64))
    projected = shingle_matrix @ projection
    signatures = np.zeros(size, dtype=np.uint64)
    for bit in range(64):
        signatures |= (projected[:, bit] >= 0).astype(np.uint64) << np.uint64(bit)
    bands: dict[tuple[int, int], list[int]] = {}
    pairs: set[tuple[int, int]] = set()
    for index, text in enumerate(texts):
        if text in exact_seen:
            union(index, exact_seen[text])
        else:
            exact_seen[text] = index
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
            near_pairs.append({"left": left, "right": right, "simhash_hamming": distance})
    roots = {}
    group_ids = np.empty(size, dtype=np.int64)
    for index in range(size):
        root = find(index)
        roots.setdefault(root, len(roots))
        group_ids[index] = roots[root]
    return group_ids, near_pairs


def _load_records() -> pd.DataFrame:
    frames = []
    for path, label, source in (
        (FAKE_FILE, 0, "Fake.csv"),
        (TRUE_FILE, 1, "True.csv"),
    ):
        data = pd.read_csv(path)
        required = {"title", "text"}
        if not required.issubset(data.columns):
            raise ValueError(f"{source} must contain columns {sorted(required)}")
        data = data.reset_index(names="source_row")
        data["source_file"] = source
        data["label"] = label
        data["content"] = data["title"].fillna("").astype(str) + " " + data["text"].fillna("").astype(str)
        data["normalized_content"] = data["content"].map(clean_text)
        frames.append(data)
    return pd.concat(frames, ignore_index=True)


def _metric_report(y_true: np.ndarray, y_pred: np.ndarray, probabilities: np.ndarray) -> dict:
    matrix = confusion_matrix(y_true, y_pred, labels=[0, 1])
    fake_as_fake, fake_as_real, real_as_fake, real_as_real = (int(value) for value in matrix.ravel())
    real_count = real_as_fake + real_as_real
    frac_pos, mean_pred = calibration_curve(
        (y_true == 0).astype(int), probabilities, n_bins=10, strategy="quantile"
    )
    return {
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "precision_fake": float(precision_score(y_true, y_pred, pos_label=0, zero_division=0)),
        "recall_fake": float(recall_score(y_true, y_pred, pos_label=0, zero_division=0)),
        "f1_fake": float(f1_score(y_true, y_pred, pos_label=0, zero_division=0)),
        "precision_real": float(precision_score(y_true, y_pred, pos_label=1, zero_division=0)),
        "recall_real": float(recall_score(y_true, y_pred, pos_label=1, zero_division=0)),
        "f1_real": float(f1_score(y_true, y_pred, pos_label=1, zero_division=0)),
        "macro_f1": float(f1_score(y_true, y_pred, average="macro", zero_division=0)),
        "weighted_f1": float(f1_score(y_true, y_pred, average="weighted", zero_division=0)),
        "confusion_matrix_labels_0_fake_1_real": matrix.tolist(),
        "false_positive_rate_real_as_fake": float(real_as_fake / real_count) if real_count else 0.0,
        "roc_auc_fake": float(roc_auc_score((y_true == 0).astype(int), probabilities)),
        "pr_auc_fake": float(average_precision_score((y_true == 0).astype(int), probabilities)),
        "calibration_fake_probability": {
            "mean_predicted_by_bin": mean_pred.tolist(),
            "observed_fake_fraction_by_bin": frac_pos.tolist(),
            "brier_score": float(np.mean((probabilities - (y_true == 0).astype(float)) ** 2)),
        },
    }


def _fit_transform(vectorizer: TfidfVectorizer, train_text: list[str], other_text: list[str]):
    train_x = vectorizer.fit_transform(train_text)
    return train_x, vectorizer.transform(other_text)


def main() -> None:
    data = _load_records()
    input_rows = int(len(data))
    input_label_counts = {str(key): int(value) for key, value in data.label.value_counts().sort_index().items()}
    source_quality = {}
    for source_name, source_frame in data.groupby("source_file"):
        source_quality[source_name] = {
            "columns": ["title", "text", "subject", "date"],
            "missing_values": {column: int(source_frame[column].isna().sum()) for column in ("title", "text", "subject", "date")},
            "empty_title_rows": int(source_frame["title"].fillna("").astype(str).str.strip().eq("").sum()),
            "empty_text_rows": int(source_frame["text"].fillna("").astype(str).str.strip().eq("").sum()),
        }
    data["word_count"] = data["normalized_content"].str.split().str.len()
    reasons: list[dict] = []
    empty = data["normalized_content"].eq("")
    for index in data.index[empty]:
        reasons.append({"source_file": data.at[index, "source_file"], "source_row": int(data.at[index, "source_row"]), "reason": "empty_after_normalization"})
    data = data.loc[~empty].copy().reset_index(drop=True)

    # Keep conflicting-label copies and report them. Drop only exact same-label copies.
    label_counts = data.groupby("normalized_content")["label"].nunique()
    conflict_texts = set(label_counts[label_counts > 1].index)
    conflicts = data[data["normalized_content"].isin(conflict_texts)]
    seen: set[tuple[str, int]] = set()
    keep = []
    for idx, row in data.iterrows():
        key = (row["normalized_content"], int(row["label"]))
        if key in seen and row["normalized_content"] not in conflict_texts:
            reasons.append({"source_file": row["source_file"], "source_row": int(row["source_row"]), "reason": "exact_duplicate_same_label"})
            keep.append(False)
        else:
            seen.add(key)
            keep.append(True)
    data = data.loc[keep].copy().reset_index(drop=True)

    group_ids, near_pairs = _duplicate_groups(data["normalized_content"].tolist())
    data["duplicate_group"] = group_ids
    groups_per_label = data.groupby("duplicate_group")["label"].nunique()
    conflicting_groups = data[data["duplicate_group"].isin(groups_per_label[groups_per_label > 1].index)]

    # Hold out test groups once; carve validation groups from the remaining pool.
    outer = GroupShuffleSplit(n_splits=1, test_size=0.15, random_state=SEED)
    train_val_idx, test_idx = next(outer.split(data, data["label"], groups=data["duplicate_group"]))
    train_val = data.iloc[train_val_idx].reset_index(drop=True)
    test = data.iloc[test_idx].reset_index(drop=True)
    inner = GroupShuffleSplit(n_splits=1, test_size=0.1765, random_state=SEED + 1)
    train_idx, validation_idx = next(inner.split(train_val, train_val["label"], groups=train_val["duplicate_group"]))
    train = train_val.iloc[train_idx].reset_index(drop=True)
    validation = train_val.iloc[validation_idx].reset_index(drop=True)

    split_groups = {
        "train": set(train["duplicate_group"]),
        "validation": set(validation["duplicate_group"]),
        "test": set(test["duplicate_group"]),
    }
    assert not (split_groups["train"] & split_groups["validation"])
    assert not (split_groups["train"] & split_groups["test"])
    assert not (split_groups["validation"] & split_groups["test"])

    configs = [
        {"name": "word_30k_C1", "analyzer": "word", "ngram_range": (1, 2), "max_features": 30000, "min_df": 2, "max_df": 0.95, "C": 1.0, "class_weight": None},
        {"name": "word_50k_C0_5", "analyzer": "word", "ngram_range": (1, 2), "max_features": 50000, "min_df": 2, "max_df": 0.95, "C": 0.5, "class_weight": None},
        {"name": "word_50k_C2", "analyzer": "word", "ngram_range": (1, 2), "max_features": 50000, "min_df": 2, "max_df": 0.95, "C": 2.0, "class_weight": None},
        {"name": "word_unigrams_C1", "analyzer": "word", "ngram_range": (1, 1), "max_features": 50000, "min_df": 2, "max_df": 0.95, "C": 1.0, "class_weight": None},
        {"name": "word_50k_C2_balanced", "analyzer": "word", "ngram_range": (1, 2), "max_features": 50000, "min_df": 2, "max_df": 0.95, "C": 2.0, "class_weight": "balanced"},
        {"name": "charwb_3_5_C1", "analyzer": "char_wb", "ngram_range": (3, 5), "max_features": 50000, "min_df": 2, "max_df": 0.95, "C": 1.0, "class_weight": None},
        {"name": "charwb_3_5_C1_balanced", "analyzer": "char_wb", "ngram_range": (3, 5), "max_features": 50000, "min_df": 2, "max_df": 0.95, "C": 1.0, "class_weight": "balanced"},
    ]
    cv = GroupKFold(n_splits=3)
    cv_results = []
    for config in configs:
        fold_scores = []
        for fold_train, fold_valid in cv.split(train, train["label"], groups=train["duplicate_group"]):
            vectorizer = TfidfVectorizer(
                analyzer=config["analyzer"],
                ngram_range=tuple(config["ngram_range"]),
                max_features=config["max_features"],
                min_df=config["min_df"],
                max_df=config["max_df"],
                sublinear_tf=True,
                strip_accents="unicode",
            )
            x_fit, x_valid = _fit_transform(vectorizer, train.iloc[fold_train]["normalized_content"].tolist(), train.iloc[fold_valid]["normalized_content"].tolist())
            model = LogisticRegression(C=config["C"], max_iter=2000, class_weight=config["class_weight"], random_state=SEED, solver="liblinear")
            model.fit(x_fit, train.iloc[fold_train]["label"])
            pred = model.predict(x_valid)
            p_fake = model.predict_proba(x_valid)[:, list(model.classes_).index(0)]
            metrics = _metric_report(train.iloc[fold_valid]["label"].to_numpy(), pred, p_fake)
            fold_scores.append(metrics)
        cv_results.append({
            "config": config,
            "fold_metrics": fold_scores,
            "mean_macro_f1": float(np.mean([score["macro_f1"] for score in fold_scores])),
            "mean_fpr_real_as_fake": float(np.mean([score["false_positive_rate_real_as_fake"] for score in fold_scores])),
            "mean_pr_auc_fake": float(np.mean([score["pr_auc_fake"] for score in fold_scores])),
        })

    # Favor macro-F1 while breaking close ties toward fewer real-news false positives.
    chosen = max(cv_results, key=lambda row: (row["mean_macro_f1"] - 0.15 * row["mean_fpr_real_as_fake"], row["mean_pr_auc_fake"]))["config"]
    candidate_vectorizer = TfidfVectorizer(
        analyzer=chosen["analyzer"], ngram_range=tuple(chosen["ngram_range"]),
        max_features=chosen["max_features"], min_df=chosen["min_df"],
        max_df=chosen["max_df"], sublinear_tf=True, strip_accents="unicode",
    )
    candidate_model = LogisticRegression(C=chosen["C"], max_iter=2000, class_weight=chosen["class_weight"], random_state=SEED, solver="liblinear")
    fit_x = candidate_vectorizer.fit_transform(train["normalized_content"])
    candidate_model.fit(fit_x, train["label"])

    def score_split(frame: pd.DataFrame, model, vectorizer, existing: bool = False):
        texts = frame["normalized_content"].tolist()
        if existing:
            # Match the old serving cleaner exactly for a fair baseline artifact comparison.
            texts = [clean_legacy_text(value) for value in frame["content"].tolist()]
        matrix = vectorizer.transform(texts)
        predictions = model.predict(matrix)
        classes = list(model.classes_)
        fake_probs = model.predict_proba(matrix)[:, classes.index(0)]
        return predictions, fake_probs

    # Evaluate existing production artifacts on precisely the same held-out test rows.
    existing_model_path = MODEL_DIR / "fake_news_model.pkl"
    existing_vectorizer_path = MODEL_DIR / "tfidf_vectorizer.pkl"
    existing_model = joblib.load(existing_model_path)
    existing_vectorizer = joblib.load(existing_vectorizer_path)
    y_test = test["label"].to_numpy()
    baseline_pred, baseline_fake = score_split(test, existing_model, existing_vectorizer, existing=True)
    candidate_pred, candidate_fake = score_split(test, candidate_model, candidate_vectorizer)

    def length_metrics(frame: pd.DataFrame, model, vectorizer, existing=False):
        result = {}
        buckets = [("under_100", 0, 100), ("100_to_299", 100, 300), ("300_to_599", 300, 600), ("600_plus", 600, float("inf"))]
        for name, lower, upper in buckets:
            subset = frame[(frame.word_count >= lower) & (frame.word_count < upper)]
            if subset.empty:
                continue
            pred, probability = score_split(subset, model, vectorizer, existing)
            result[name] = {"count": int(len(subset)), **_metric_report(subset.label.to_numpy(), pred, probability)}
        return result

    baseline_report = _metric_report(y_test, baseline_pred, baseline_fake)
    candidate_report = _metric_report(y_test, candidate_pred, candidate_fake)
    baseline_report["by_article_length"] = length_metrics(test, existing_model, existing_vectorizer, existing=True)
    candidate_report["by_article_length"] = length_metrics(test, candidate_model, candidate_vectorizer)

    # Validation is reported separately and never used for model selection or fitting.
    validation_pred, validation_fake = score_split(validation, candidate_model, candidate_vectorizer)
    validation_report = _metric_report(validation.label.to_numpy(), validation_pred, validation_fake)

    run_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_dir = MODEL_DIR / f"candidate_{run_stamp}"
    output_dir.mkdir(parents=True, exist_ok=False)
    joblib.dump(candidate_model, output_dir / "fake_news_model.pkl")
    joblib.dump(candidate_vectorizer, output_dir / "tfidf_vectorizer.pkl")

    split_sets = {"train": train, "validation": validation, "test": test}
    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "seed": SEED,
        "labels": {"0": "FAKE", "1": "REAL"},
        "dataset": {
            "input_rows": input_rows,
            "class_counts_before_exclusions": input_label_counts,
            "source_quality": source_quality,
            "retained_after_cleaning_and_exact_dedup": int(len(data)),
            "class_counts_retained": {str(key): int(value) for key, value in data.label.value_counts().sort_index().items()},
            "conflicting_label_exact_text_groups_retained": int(len(conflict_texts)),
            "conflicting_label_rows_retained": int(len(conflicts)),
            "near_duplicate_pairs_grouped": int(len(near_pairs)),
            "near_duplicate_group_count": int(data.duplicate_group.nunique()),
            "class_conflict_duplicate_groups_retained": int(conflicting_groups.duplicate_group.nunique()),
            "excluded_records": reasons,
        },
        "splits": {name: {"rows": int(len(frame)), "class_counts": {str(key): int(value) for key, value in frame.label.value_counts().sort_index().items()}, "duplicate_groups": int(frame.duplicate_group.nunique())} for name, frame in split_sets.items()},
        "cross_split_duplicate_group_overlap": 0,
        "cross_validation": cv_results,
        "selected_config": chosen,
        "validation_metrics": validation_report,
        "evaluation_limitations": [
            "The existing artifact was produced by the legacy random 80/20 training workflow; its exact training membership is not recorded. It may overlap this new grouped test split, so the existing-model test scores are a diagnostic rather than a fully independent head-to-head estimate.",
            "Near duplicates are grouped by deterministic word-shingle SimHash (Hamming distance <= 4); semantic paraphrases can remain undetected and unrelated articles can be conservatively grouped.",
            "The CSV labels and source/editorial patterns may be learnable from article text. Grouped splits reduce duplicate leakage but do not establish generalization to current news or unseen publishers.",
        ],
        "test_metrics": {"existing_model": baseline_report, "candidate_model": candidate_report},
        "artifact_paths": {"model": str(output_dir / "fake_news_model.pkl"), "vectorizer": str(output_dir / "tfidf_vectorizer.pkl")},
        "near_duplicate_pairs_sample": near_pairs[:500],
    }
    with (output_dir / "evaluation_report.json").open("w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
    md = [
        "# FactShield model evaluation",
        "",
        f"Run: {report['created_at_utc']} (seed {SEED})",
        "",
        f"Rows retained: {len(data):,}; exact same-label duplicates/empty rows excluded: {len(reasons):,}; cross-split duplicate groups: 0.",
        f"Near-duplicate pairs grouped: {len(near_pairs):,}; conflicting-label exact-text groups retained: {len(conflict_texts):,}.",
        f"Selected configuration: `{chosen['name']}`.",
        "",
        "## Held-out test metrics (same grouped test split)",
        "",
        "| Model | Accuracy | Macro F1 | Weighted F1 | Real as fake FPR | Fake PR-AUC | Fake ROC-AUC |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, metrics in (("Existing", baseline_report), ("Candidate", candidate_report)):
        md.append(f"| {name} | {metrics['accuracy']:.4f} | {metrics['macro_f1']:.4f} | {metrics['weighted_f1']:.4f} | {metrics['false_positive_rate_real_as_fake']:.4f} | {metrics['pr_auc_fake']:.4f} | {metrics['roc_auc_fake']:.4f} |")
    md.extend([
        "",
        "Precision and recall (class-specific):",
        "",
        f"- Existing: fake P/R {baseline_report['precision_fake']:.4f}/{baseline_report['recall_fake']:.4f}; real P/R {baseline_report['precision_real']:.4f}/{baseline_report['recall_real']:.4f}.",
        f"- Candidate: fake P/R {candidate_report['precision_fake']:.4f}/{candidate_report['recall_fake']:.4f}; real P/R {candidate_report['precision_real']:.4f}/{candidate_report['recall_real']:.4f}.",
        "",
        "## Confusion matrices",
        "",
        "Rows and columns are ordered FAKE, REAL.",
        "",
        f"- Existing: `{baseline_report['confusion_matrix_labels_0_fake_1_real']}`",
        f"- Candidate: `{candidate_report['confusion_matrix_labels_0_fake_1_real']}`",
        "",
        "The candidate remains separate from production. ML scores measure similarity to this dataset's labels and do not establish factual truth.",
        "",
        "Evaluation limits: the legacy artifact's original training membership is not recorded, so its score may be contaminated by overlap with this grouped test set. The dataset is also source- and era-specific; a grouped random split does not establish current-news or unseen-publisher performance.",
        "",
    ])
    (output_dir / "evaluation_summary.md").write_text("\n".join(md), encoding="utf-8")
    (output_dir / "excluded_records.json").write_text(json.dumps(reasons, indent=2), encoding="utf-8")
    print(json.dumps({"output_dir": str(output_dir), "selected_config": chosen, "test_existing": baseline_report, "test_candidate": candidate_report}, indent=2))


if __name__ == "__main__":
    main()
