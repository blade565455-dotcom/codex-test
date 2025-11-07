import json
import sys
from pathlib import Path

import pytest

# Ensure the project root is on the import path when the test suite is executed
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from main import (
    DataLoadError,
    FieldRule,
    SchemaLoadError,
    ValidationError,
    format_report,
    load_records,
    parse_schema,
    validate_records,
)


def test_parse_schema(tmp_path: Path) -> None:
    schema_path = tmp_path / "schema.json"
    schema_path.write_text(
        json.dumps(
            [
                {"name": "id", "type": "int", "required": True},
                {"name": "status", "choices": ["open", "closed"]},
            ]
        ),
        encoding="utf8",
    )

    rules = parse_schema(schema_path)
    assert len(rules) == 2
    assert rules[0].name == "id" and rules[0].data_type is int and rules[0].required
    assert rules[1].choices == {"open", "closed"}


def test_parse_schema_invalid(tmp_path: Path) -> None:
    schema_path = tmp_path / "schema.json"
    schema_path.write_text("{}", encoding="utf8")
    with pytest.raises(SchemaLoadError):
        parse_schema(schema_path)


def test_load_records_json_list(tmp_path: Path) -> None:
    data_path = tmp_path / "data.json"
    data_path.write_text(json.dumps([{"id": 1}, {"id": 2}]), encoding="utf8")
    records = load_records(data_path)
    assert records == [{"id": 1}, {"id": 2}]


def test_load_records_json_invalid(tmp_path: Path) -> None:
    data_path = tmp_path / "data.json"
    data_path.write_text(json.dumps([1, 2, 3]), encoding="utf8")
    with pytest.raises(DataLoadError):
        load_records(data_path)


def test_validate_records_detects_errors() -> None:
    rules = [
        FieldRule(name="id", required=True, data_type=int),
        FieldRule(name="age", data_type=int, minimum=18, maximum=65),
        FieldRule(name="status", choices={"open", "closed"}),
    ]
    records = [
        {"id": "abc", "age": "17", "status": "archived"},
        {"age": 34, "status": "open"},
        {"id": 3, "age": 70, "status": "closed"},
    ]

    summary = validate_records(records, rules)
    assert summary["records"] == 3
    assert len(summary["errors"]) == 3


def test_validate_records_invalid_input() -> None:
    with pytest.raises(ValidationError):
        validate_records(123, [])  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        validate_records([1, 2, 3], [])  # type: ignore[list-item]


def test_format_report_text() -> None:
    summary = {
        "records": 2,
        "errors": [
            {"row": 1, "messages": ["Missing required field 'id'"]},
            {"row": 2, "messages": ["Value 70 greater than maximum 65"]},
        ],
    }
    report = format_report(summary)
    assert "Records analysed: 2" in report
    assert "Validation issues: 2" in report
    assert "Row 1" in report


@pytest.mark.parametrize("value", ["true", "0", "yes"])
def test_validate_records_boolean(value: str) -> None:
    rules = [FieldRule(name="active", data_type=bool)]
    records = [{"active": value}]
    summary = validate_records(records, rules)
    assert not summary["errors"]

    # Ensure the coercion does not modify the input record.
    assert records[0]["active"] == value


@pytest.mark.parametrize("output_format", ["text", "json"])
def test_format_report_supported_formats(output_format: str) -> None:
    summary = {"records": 0, "errors": []}
    formatted = format_report(summary, output_format=output_format)
    assert isinstance(formatted, str)


