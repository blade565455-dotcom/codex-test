"""Data validation tool.

This module provides a command line utility as well as a set of helper
functions that can be imported from other scripts.  The goal of the tool is to
inspect structured data stored in CSV or JSON files and report
inconsistencies.

Example usage from the command line::

    python main.py data.csv --schema schema.json --output json

The schema definition is expected to be a JSON file with a list of rules.  Each
rule describes a field that should appear in the input data.  A minimal rule
contains only the ``name`` attribute::

    {"name": "id"}

The following optional attributes are recognised:

``required``
    When ``true`` the value must be present.
``type``
    String describing the expected data type: ``"str"``, ``"int"``, ``"float"``
    or ``"bool"``.
``allow_blank``
    Allow empty strings even if the value is required.  Useful for columns
    where ``""`` should be treated differently from ``null``/missing.
``choices``
    Collection of allowed values.
``min``/``max``
    Numeric boundaries that are validated after coercing the value to the
    requested type.

The :func:`validate_records` function exposes the core behaviour in a way that
is easy to unit test.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import argparse
import csv
import json
from pathlib import Path
from typing import Any, Iterable, Sequence


class SchemaLoadError(RuntimeError):
    """Raised when the schema definition cannot be parsed."""


class DataLoadError(RuntimeError):
    """Raised when the input data cannot be loaded."""


class ValidationError(RuntimeError):
    """Raised when validation cannot be performed."""


@dataclass(slots=True)
class FieldRule:
    """Definition of a validation rule for a single field."""

    name: str
    required: bool = False
    data_type: type | None = None
    allow_blank: bool = False
    choices: set[Any] | None = field(default=None, repr=False)
    minimum: float | None = None
    maximum: float | None = None

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("Field rule requires a name")
        if self.minimum is not None and self.maximum is not None:
            if self.minimum > self.maximum:
                raise ValueError("Minimum cannot be greater than maximum")


_TYPE_MAPPING: dict[str, type] = {
    "str": str,
    "string": str,
    "int": int,
    "integer": int,
    "float": float,
    "number": float,
    "bool": bool,
    "boolean": bool,
}


def parse_schema(schema_path: str | Path | None) -> list[FieldRule]:
    """Parse a schema definition.

    Parameters
    ----------
    schema_path:
        Path to a JSON file describing the schema.  When ``None`` the function
        returns an empty list.

    Returns
    -------
    list[FieldRule]
        Parsed rules.
    """

    if schema_path is None:
        return []

    path = Path(schema_path)
    if not path.exists():
        raise SchemaLoadError(f"Schema file not found: {schema_path}")

    try:
        raw_rules = json.loads(path.read_text(encoding="utf8"))
    except json.JSONDecodeError as exc:  # pragma: no cover - error path
        raise SchemaLoadError(f"Could not decode schema file: {exc}") from exc

    if not isinstance(raw_rules, list):
        raise SchemaLoadError("Schema must be a list of rule objects")

    rules: list[FieldRule] = []
    for item in raw_rules:
        if not isinstance(item, dict):
            raise SchemaLoadError("Each schema entry must be an object")

        name = item.get("name")
        if not isinstance(name, str):
            raise SchemaLoadError("Schema entry missing string 'name'")

        type_name = item.get("type")
        data_type = None
        if type_name is not None:
            if not isinstance(type_name, str):
                raise SchemaLoadError("Type must be given as a string")
            try:
                data_type = _TYPE_MAPPING[type_name.lower()]
            except KeyError as exc:
                raise SchemaLoadError(f"Unknown type '{type_name}'") from exc

        choices_raw = item.get("choices")
        choices = None
        if choices_raw is not None:
            if not isinstance(choices_raw, Iterable) or isinstance(choices_raw, (str, bytes)):
                raise SchemaLoadError("Choices must be a list of literals")
            choices = set(choices_raw)

        rule = FieldRule(
            name=name,
            required=bool(item.get("required", False)),
            data_type=data_type,
            allow_blank=bool(item.get("allow_blank", False)),
            choices=choices,
            minimum=item.get("min"),
            maximum=item.get("max"),
        )
        rules.append(rule)

    return rules


def load_records(data_path: str | Path) -> list[dict[str, Any]]:
    """Load structured data from a CSV or JSON file."""

    path = Path(data_path)
    if not path.exists():
        raise DataLoadError(f"Data file not found: {data_path}")

    try:
        if path.suffix.lower() == ".json":
            data = json.loads(path.read_text(encoding="utf8"))
            if isinstance(data, dict):
                return [data]
            if isinstance(data, list):
                if all(isinstance(item, dict) for item in data):
                    return list(data)
            raise DataLoadError("JSON input must be a list of objects")

        if path.suffix.lower() == ".ndjson":
            records: list[dict[str, Any]] = []
            for line in path.read_text(encoding="utf8").splitlines():
                if not line.strip():
                    continue
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    raise DataLoadError("NDJSON lines must be objects")
                records.append(obj)
            return records

        # Default to CSV processing.
        with path.open(newline="", encoding="utf8") as fp:
            reader = csv.DictReader(fp)
            return list(reader)
    except OSError as exc:  # pragma: no cover - system error
        raise DataLoadError(str(exc)) from exc
    except json.JSONDecodeError as exc:
        raise DataLoadError(f"Invalid JSON: {exc}") from exc


def _coerce_value(value: Any, rule: FieldRule) -> Any:
    """Coerce a value according to a rule."""

    if rule.data_type is None or value is None:
        return value

    if isinstance(value, rule.data_type):
        coerced = value
    elif rule.data_type is bool:
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"true", "1", "yes", "y"}:
                coerced = True
            elif lowered in {"false", "0", "no", "n"}:
                coerced = False
            else:
                raise ValueError(f"Cannot coerce '{value}' to bool")
        else:
            coerced = bool(value)
    else:
        try:
            coerced = rule.data_type(value)
        except (TypeError, ValueError) as exc:  # pragma: no cover - narrow
            raise ValueError(f"Cannot coerce '{value}' to {rule.data_type.__name__}") from exc

    if rule.minimum is not None and isinstance(coerced, (int, float)):
        if coerced < rule.minimum:
            raise ValueError(f"Value {coerced} lower than minimum {rule.minimum}")
    if rule.maximum is not None and isinstance(coerced, (int, float)):
        if coerced > rule.maximum:
            raise ValueError(f"Value {coerced} greater than maximum {rule.maximum}")

    return coerced


def validate_records(records: Sequence[dict[str, Any]], rules: Sequence[FieldRule]) -> dict[str, Any]:
    """Validate records against the supplied rules.

    Parameters
    ----------
    records:
        Sequence of dictionaries representing rows.
    rules:
        Sequence of :class:`FieldRule` objects describing the expected data.

    Returns
    -------
    dict[str, Any]
        Summary containing the total number of records and a list of errors.
    """

    if not isinstance(records, Sequence):
        raise ValidationError("Records should be provided as a sequence")

    errors: list[dict[str, Any]] = []
    for index, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            raise ValidationError("Each record must be a dictionary")

        record_errors: list[str] = []
        for rule in rules:
            value = record.get(rule.name)
            if value is None:
                if rule.required:
                    record_errors.append(f"Missing required field '{rule.name}'")
                continue

            if isinstance(value, str):
                if not rule.allow_blank and not value.strip():
                    if rule.required:
                        record_errors.append(f"Field '{rule.name}' cannot be blank")
                    continue

            try:
                coerced = _coerce_value(value, rule)
            except ValueError as exc:
                record_errors.append(str(exc))
                continue

            if rule.choices is not None and coerced not in rule.choices:
                record_errors.append(
                    f"Field '{rule.name}' value '{coerced}' not in allowed set {sorted(rule.choices)}"
                )

        if record_errors:
            errors.append({"row": index, "messages": record_errors})

    return {"records": len(records), "errors": errors}


def format_report(summary: dict[str, Any], output_format: str = "text") -> str:
    """Format the validation summary for presentation."""

    if output_format == "json":
        return json.dumps(summary, indent=2, ensure_ascii=False)

    lines = [f"Records analysed: {summary.get('records', 0)}"]
    errors = summary.get("errors", [])
    if not errors:
        lines.append("No validation issues detected.")
    else:
        lines.append(f"Validation issues: {len(errors)}")
        for error in errors:
            row = error.get("row", "?")
            messages = error.get("messages", [])
            lines.append(f"- Row {row}:")
            for message in messages:
                lines.append(f"  * {message}")
    return "\n".join(lines)


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse command line arguments for the tool."""

    parser = argparse.ArgumentParser(description="Validate CSV or JSON datasets")
    parser.add_argument("data", help="Path to the data file (CSV, JSON or NDJSON)")
    parser.add_argument(
        "--schema",
        help="Optional path to a JSON schema definition",
    )
    parser.add_argument(
        "--output",
        choices={"text", "json"},
        default="text",
        help="Choose between human readable or JSON output",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point used by the command line interface."""

    args = parse_arguments(argv)
    try:
        rules = parse_schema(args.schema)
        records = load_records(args.data)
        summary = validate_records(records, rules)
        report = format_report(summary, args.output)
    except (SchemaLoadError, DataLoadError, ValidationError) as exc:
        print(f"Error: {exc}")
        return 1

    print(report)
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
