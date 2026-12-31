import codecs
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from pydantic import ValidationError

from cloud_cost_sentinel.ingestion.cur_loader import load_cost_dataframe, load_cost_records

SAMPLE_CUR_PATH = Path(__file__).resolve().parent.parent / "data" / "sample" / "sample_cur.csv"

CUR_HEADER = (
    "lineItem/UsageAccountId,lineItem/ProductCode,lineItem/UsageType,product/region,"
    "lineItem/UsageStartDate,lineItem/UnblendedCost,lineItem/CurrencyCode\n"
)


def test_sample_cur_file_loads_without_error():
    records = load_cost_records(SAMPLE_CUR_PATH)
    assert len(records) > 0


def test_loaded_record_fields_are_mapped_correctly():
    records = load_cost_records(SAMPLE_CUR_PATH)
    first = records[0]
    assert first.usage_account_id == "111122223333"
    assert first.service == "AmazonEC2"
    assert first.usage_type == "BoxUsage:t3.medium"
    assert first.region == "us-east-1"
    assert first.usage_date == date(2026, 8, 1)
    assert first.unblended_cost == pytest.approx(42.10)
    assert first.currency == "USD"


def test_load_cost_dataframe_returns_dataframe_with_expected_columns():
    df = load_cost_dataframe(SAMPLE_CUR_PATH)
    assert isinstance(df, pd.DataFrame)
    assert len(df) == len(load_cost_records(SAMPLE_CUR_PATH))
    assert {"usage_account_id", "service", "usage_date", "unblended_cost"}.issubset(df.columns)


def test_missing_required_column_raises(tmp_path):
    bad_csv = tmp_path / "bad.csv"
    bad_csv.write_text("lineItem/UsageAccountId,lineItem/ProductCode\n111,AmazonEC2\n")
    with pytest.raises(ValueError, match="missing required columns"):
        load_cost_records(bad_csv)


def test_empty_cur_file_returns_empty_list(tmp_path):
    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_text(CUR_HEADER)
    assert load_cost_records(empty_csv) == []


def test_empty_cur_file_returns_empty_dataframe(tmp_path):
    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_text(CUR_HEADER)
    df = load_cost_dataframe(empty_csv)
    assert df.empty


def test_row_with_missing_trailing_fields_raises_value_error_naming_the_line(tmp_path):
    short_csv = tmp_path / "short.csv"
    short_csv.write_text(CUR_HEADER + "111122223333,AmazonEC2,BoxUsage:t3.medium\n")
    with pytest.raises(ValueError, match=r"line 2 is missing values for: .*lineItem/UsageStartDate"):
        load_cost_records(short_csv)


def test_unparseable_usage_date_raises_value_error_naming_the_line(tmp_path):
    bad_csv = tmp_path / "bad_date.csv"
    bad_csv.write_text(
        CUR_HEADER
        + "111122223333,AmazonEC2,BoxUsage:t3.medium,us-east-1,2026-08-01T00:00:00Z,1.00,USD\n"
        + "111122223333,AmazonEC2,BoxUsage:t3.medium,us-east-1,yesterday,1.00,USD\n"
    )
    with pytest.raises(ValueError, match="line 3 has an invalid usage date"):
        load_cost_records(bad_csv)


def test_blank_unblended_cost_raises_value_error_naming_the_line(tmp_path):
    bad_csv = tmp_path / "blank_cost.csv"
    bad_csv.write_text(
        CUR_HEADER
        + "111122223333,AmazonEC2,BoxUsage:t3.medium,us-east-1,2026-08-01T00:00:00Z,1.00,USD\n"
        + "111122223333,AmazonEC2,BoxUsage:t3.medium,us-east-1,2026-08-01T00:00:00Z,,USD\n"
    )
    with pytest.raises(ValueError, match="line 3"):
        load_cost_records(bad_csv)


def test_blank_usage_account_id_raises_value_error_naming_the_line(tmp_path):
    bad_csv = tmp_path / "blank_account_id.csv"
    bad_csv.write_text(CUR_HEADER + ",AmazonEC2,BoxUsage:t3.medium,us-east-1,2026-08-01T00:00:00Z,42.10,USD\n")
    with pytest.raises(ValueError, match=r"line 2 is missing values for: .*lineItem/UsageAccountId"):
        load_cost_records(bad_csv)


def test_blank_product_code_raises_value_error_naming_the_line(tmp_path):
    bad_csv = tmp_path / "blank_product_code.csv"
    bad_csv.write_text(CUR_HEADER + "111122223333,,BoxUsage:t3.medium,us-east-1,2026-08-01T00:00:00Z,42.10,USD\n")
    with pytest.raises(ValueError, match=r"line 2 is missing values for: .*lineItem/ProductCode"):
        load_cost_records(bad_csv)


def test_cur_file_with_utf8_bom_loads_same_records_as_without(tmp_path):
    bom_csv = tmp_path / "bom.csv"
    bom_csv.write_bytes(codecs.BOM_UTF8 + SAMPLE_CUR_PATH.read_bytes())

    records_with_bom = load_cost_records(bom_csv)
    records_without_bom = load_cost_records(SAMPLE_CUR_PATH)

    assert len(records_with_bom) > 0
    assert records_with_bom == records_without_bom


def test_negative_cost_in_source_file_is_rejected(tmp_path):
    bad_csv = tmp_path / "negative.csv"
    bad_csv.write_text(
        CUR_HEADER + "111122223333,AmazonEC2,BoxUsage:t3.medium,us-east-1,2026-08-01T00:00:00Z,-5.00,USD\n"
    )
    with pytest.raises(ValueError, match="line 2") as exc_info:
        load_cost_records(bad_csv)
    assert isinstance(exc_info.value.__cause__, ValidationError)
