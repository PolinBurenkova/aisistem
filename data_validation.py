import pandas as pd
import pandera as pa
from pandera import Column, Check
import great_expectations as ge

FEATURES = ["age", "sex", "bmi", "bp", "s1", "s2", "s3", "s4", "s5", "s6"]
TARGET = "target"

diabetes_schema = pa.DataFrameSchema(
    {
        **{
            col: Column(
                float,
                checks=[Check.ge(-0.2), Check.le(0.2)],
                nullable=False,
            )
            for col in FEATURES
        },
        TARGET: Column(
            float,
            checks=[Check.ge(0.0), Check.le(500.0)],
            nullable=False,
        ),
    },
    strict=True,
    coerce=True,
)


def validate_data(df: pd.DataFrame) -> pd.DataFrame:
    return diabetes_schema.validate(df)


def validate_with_great_expectations(df: pd.DataFrame) -> bool:
    ge_df = ge.from_pandas(df)
    res1 = ge_df.expect_column_to_exist("bmi")
    res2 = ge_df.expect_column_values_to_not_be_null("target")
    res3 = ge_df.expect_column_values_to_be_between("s5", min_value=-0.2, max_value=0.2)
    res4 = ge_df.expect_column_values_to_be_between("target", min_value=0.0, max_value=500.0)
    return all(r.success for r in (res1, res2, res3, res4))