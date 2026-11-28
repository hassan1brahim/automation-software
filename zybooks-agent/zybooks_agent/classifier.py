"""Question Classification — the ML-vs-no-ML thesis, made testable.

Trains a small interpretable classifier that predicts, from structural
features alone, whether an activity needs an LLM or resolves with a
deterministic strategy. Ground truth comes from a hand-labeled CSV (see
notebooks/02_data_science_analysis.ipynb) — validated with k-fold cross-
validation, independent of any live ZyBooks session.
"""
import pandas as pd
from sklearn.model_selection import cross_val_score
from sklearn.tree import DecisionTreeClassifier

FEATURE_COLUMNS = [
    "output_cardinality",   # discrete choice count, or -1 for unbounded (free text/code)
    "has_free_text",        # 0/1
    "has_code_editor",      # 0/1
    "has_dataset_table",    # 0/1
]
LABEL_COLUMN = "needs_ml"  # 0/1, hand-labeled ground truth


def load_labeled(csv_path: str) -> pd.DataFrame:
    return pd.read_csv(csv_path)


def evaluate(df: pd.DataFrame, cv: int = 5) -> dict:
    X = df[FEATURE_COLUMNS]
    y = df[LABEL_COLUMN]
    clf = DecisionTreeClassifier(max_depth=3, random_state=0)
    scores = cross_val_score(clf, X, y, cv=cv, scoring="accuracy")
    clf.fit(X, y)
    return {
        "cv_accuracy_mean": scores.mean(),
        "cv_accuracy_std": scores.std(),
        "feature_importances": dict(zip(FEATURE_COLUMNS, clf.feature_importances_)),
        "model": clf,
    }
