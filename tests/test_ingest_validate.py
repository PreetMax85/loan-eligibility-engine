import csv
import io

import pytest

from lambdas.ingest.handler import (
    DEFAULT_COL_MAP,
    _validate,
    parse_header,
    validate_row,
)

VALID_UID = "b35de23e-755f-4c6a-81d8-f7dd99ce53ef"


def test_parse_header_valid_minimal() -> None:
    header = ["user_id", "monthly_income", "credit_score", "age", "employment_status", "email"]
    col_map, err = parse_header(header)
    assert err is None
    assert col_map is not None
    assert col_map["user_id"] == 0
    assert col_map["monthly_income"] == 1
    assert "name" not in col_map


def test_parse_header_with_name_and_reordered() -> None:
    # Matches data/users.csv layout (7 cols, has name)
    header = ["user_id", "name", "email", "monthly_income", "credit_score", "employment_status", "age"]
    col_map, err = parse_header(header)
    assert err is None
    assert col_map is not None
    assert col_map["name"] == 1
    assert col_map["email"] == 2
    assert col_map["age"] == 6


def test_parse_header_extra_column_ignored() -> None:
    header = ["user_id", "monthly_income", "credit_score", "age", "employment_status", "email", "city", "phone"]
    col_map, err = parse_header(header)
    assert err is None
    assert col_map is not None
    assert col_map["city"] == 6
    assert col_map["phone"] == 7


def test_parse_header_missing_required() -> None:
    header = ["user_id", "monthly_income", "credit_score", "age", "employment_status"]  # missing email
    col_map, err = parse_header(header)
    assert col_map is None
    assert err is not None
    assert "missing required column(s)" in err
    assert "email" in err


def test_validate_row_valid_with_name() -> None:
    col_map = {
        "user_id": 0,
        "name": 1,
        "email": 2,
        "monthly_income": 3,
        "credit_score": 4,
        "employment_status": 5,
        "age": 6,
    }
    row = [VALID_UID, "Dhruv Iyengar", "dhruv@example.com", "131000", "725", "Self-Employed", "37"]
    res, err = validate_row(row, col_map, 1)
    assert err is None
    assert res == (VALID_UID, "Dhruv Iyengar", "dhruv@example.com", 131000, 725, "Self-Employed", 37)


def test_validate_row_missing_name_falls_back_to_email_prefix() -> None:
    row = [VALID_UID, "50000", "750", "30", "salaried", "john.doe@example.com"]
    res, err = validate_row(row, DEFAULT_COL_MAP, 2)
    assert err is None
    assert res == (VALID_UID, "john.doe", "john.doe@example.com", 50000, 750, "Salaried", 30)


def test_validate_row_bad_user_id() -> None:
    row = ["not-a-uuid", "50000", "750", "30", "salaried", "a@b.com"]
    res, err = validate_row(row, DEFAULT_COL_MAP, 3)
    assert res is None
    assert err == "line 3: bad user_id"


def test_validate_row_bad_monthly_income_non_positive() -> None:
    row = [VALID_UID, "0", "750", "30", "salaried", "a@b.com"]
    res, err = validate_row(row, DEFAULT_COL_MAP, 4)
    assert res is None
    assert err == "line 4: bad monthly_income"


def test_validate_row_bad_monthly_income_non_integer() -> None:
    row = [VALID_UID, "abc", "750", "30", "salaried", "a@b.com"]
    res, err = validate_row(row, DEFAULT_COL_MAP, 5)
    assert res is None
    assert err == "line 5: bad monthly_income"


def test_validate_row_bad_credit_score_bounds() -> None:
    for bad_credit in ["299", "901"]:
        row = [VALID_UID, "50000", bad_credit, "30", "salaried", "a@b.com"]
        res, err = validate_row(row, DEFAULT_COL_MAP, 6)
        assert res is None
        assert err == "line 6: bad credit_score"


def test_validate_row_bad_age_bounds() -> None:
    for bad_age in ["17", "101"]:
        row = [VALID_UID, "50000", "750", bad_age, "salaried", "a@b.com"]
        res, err = validate_row(row, DEFAULT_COL_MAP, 7)
        assert res is None
        assert err == "line 7: bad age"


def test_validate_row_bad_employment_status() -> None:
    row = [VALID_UID, "50000", "750", "30", "student", "a@b.com"]
    res, err = validate_row(row, DEFAULT_COL_MAP, 8)
    assert res is None
    assert err == "line 8: bad employment_status"


def test_validate_row_employment_normalization() -> None:
    for input_emp, expected in [
        ("salaried", "Salaried"),
        ("self-employed", "Self-Employed"),
        ("self_employed", "Self-Employed"),
        ("business", "Business"),
    ]:
        row = [VALID_UID, "50000", "750", "30", input_emp, "a@b.com"]
        res, err = validate_row(row, DEFAULT_COL_MAP, 9)
        assert err is None
        assert res is not None
        assert res[5] == expected


def test_validate_row_bad_email() -> None:
    for bad_email in ["notanemail", "missing@domain", "@nodomain.com", "spaces in@email.com"]:
        row = [VALID_UID, "50000", "750", "30", "salaried", bad_email]
        res, err = validate_row(row, DEFAULT_COL_MAP, 10)
        assert res is None
        assert err == "line 10: bad email"


def test_validate_row_insufficient_columns() -> None:
    row = [VALID_UID, "50000", "750", "30"]
    res, err = validate_row(row, DEFAULT_COL_MAP, 11)
    assert res is None
    assert "line 11: want >=" in err


def test_legacy_validate_wrapper() -> None:
    row = [VALID_UID, "50000", "750", "30", "salaried", "user@example.com"]
    res, err = _validate(row, 12)
    assert err is None
    assert res is not None
    assert res[0] == VALID_UID
    # Wrong col count
    res_bad, err_bad = _validate(row[:5], 13)
    assert res_bad is None
    assert "want 6 cols" in err_bad


def test_parse_header_with_bom() -> None:
    raw = "\ufeffuser_id,monthly_income,credit_score,age,employment_status,email\n"
    header = next(csv.reader(io.StringIO(raw)))
    col_map, err = parse_header(header)
    assert err is None
    assert col_map is not None
    assert col_map["user_id"] == 0


def test_csv_reader_quoted_field_with_comma() -> None:
    csv_text = f'{VALID_UID},"Doe, John",john@example.com,50000,750,salaried,30\n'
    row = next(csv.reader(io.StringIO(csv_text)))
    col_map = {
        "user_id": 0,
        "name": 1,
        "email": 2,
        "monthly_income": 3,
        "credit_score": 4,
        "employment_status": 5,
        "age": 6,
    }
    res, err = validate_row(row, col_map, 1)
    assert err is None
    assert res is not None
    assert res[1] == "Doe, John"


def test_csv_reader_quoted_field_with_newline() -> None:
    csv_text = f'{VALID_UID},"John\nDoe",john@example.com,50000,750,salaried,30\n'
    row = next(csv.reader(io.StringIO(csv_text)))
    col_map = {
        "user_id": 0,
        "name": 1,
        "email": 2,
        "monthly_income": 3,
        "credit_score": 4,
        "employment_status": 5,
        "age": 6,
    }
    res, err = validate_row(row, col_map, 1)
    assert err is None
    assert res is not None
    assert res[1] == "John\nDoe"


def test_presign_auth_missing_or_invalid_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    from lambdas.presign.handler import handler as presign_handler

    # Case 1: UPLOAD_SECRET unset
    monkeypatch.delenv("UPLOAD_SECRET", raising=False)
    res = presign_handler({"headers": {"x-api-key": "some_token"}}, None)
    assert res["statusCode"] == 401

    # Case 2: UPLOAD_SECRET is empty string
    monkeypatch.setenv("UPLOAD_SECRET", "")
    res = presign_handler({"headers": {"x-api-key": ""}}, None)
    assert res["statusCode"] == 401

    # Case 3: UPLOAD_SECRET set, wrong key provided
    monkeypatch.setenv("UPLOAD_SECRET", "correct_secret")
    res = presign_handler({"headers": {"x-api-key": "wrong_secret"}}, None)
    assert res["statusCode"] == 401

    # Case 4: UPLOAD_SECRET set, missing header
    res = presign_handler({"headers": {}}, None)
    assert res["statusCode"] == 401
