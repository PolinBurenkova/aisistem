import pytest
import pandas as pd
import pandera as pa
from pathlib import Path
from scipy.stats import ks_2samp

from data_validation import (
    validate_data,
    validate_with_great_expectations,
    FEATURES,
    TARGET,
)

CSV_PATH = Path(__file__).parent / "data" / "diabetes_regression.csv"


@pytest.fixture(scope="module")
def raw_df() -> pd.DataFrame:
    return pd.read_csv(CSV_PATH)


def test_valid_data_pandera(raw_df):
    validated = validate_data(raw_df)
    assert not validated.empty


def test_invalid_data_pandera():
    invalid = pd.DataFrame({
        "age": [0.03], "sex": [0.05], "bmi": [5.0], "bp": [0.02],
        "s1": [-0.04], "s2": [-0.03], "s3": [-0.04], "s4": [0.0],
        "s5": [0.02], "s6": [-0.02], "target": [-10.0],
    })
    with pytest.raises(pa.errors.SchemaError):
        validate_data(invalid)


def test_great_expectations_checks(raw_df):
    assert validate_with_great_expectations(raw_df) is True


def test_no_drift_between_random_splits(raw_df):
    ref = raw_df.sample(frac=0.5, random_state=42)
    cur = raw_df.drop(ref.index)
    for col in FEATURES + [TARGET]:
        p = ks_2samp(ref[col], cur[col]).pvalue
        assert p > 0.01, f"Drift v {col}: p={p:.4f}"


def test_simulated_drift_detected(raw_df):
    ref = raw_df.sample(frac=0.5, random_state=42)
    cur = raw_df.drop(ref.index).copy()
    cur["bmi"] = cur["bmi"] + 1.0
    p = ks_2samp(ref["bmi"], cur["bmi"]).pvalue
    assert p < 0.05, f"Drift ne obnaruzhen: p={p:.4f}"