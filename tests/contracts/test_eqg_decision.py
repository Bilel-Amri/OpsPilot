import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

ROOT_DIR = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT_DIR / "contracts" / "v1" / "eqg-decision.schema.json"
COLLECTIONS_DIR = ROOT_DIR / "artifacts" / "collections"

with SCHEMA_PATH.open(encoding="utf-8") as file:
    EQG_DECISION_SCHEMA = json.load(file)

SC01_REPORT_PATH = (
    COLLECTIONS_DIR / "INC-77c631368e524ffb9a6187cf3e1d1c8a" / "eqg-report.json"
)
SC02_REPORT_PATH = COLLECTIONS_DIR / "INC-SC02-LIVE-002" / "eqg-report.json"
SC04_REPORT_PATH = COLLECTIONS_DIR / "INC-SC04-LIVE-001" / "eqg-report.json"

LIVE_REPORTS = [
    pytest.param(SC01_REPORT_PATH, id="sc-01-crashloopbackoff"),
    pytest.param(SC02_REPORT_PATH, id="sc-02-imagepullbackoff"),
    pytest.param(SC04_REPORT_PATH, id="sc-04-oomkilled"),
]


def get_validator():
    return Draft202012Validator(
        EQG_DECISION_SCHEMA,
        format_checker=FormatChecker(),
    )


def get_errors(data):
    return list(get_validator().iter_errors(data))


def load_report(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def test_schema_definition_is_valid():
    Draft202012Validator.check_schema(EQG_DECISION_SCHEMA)


@pytest.mark.parametrize("report_path", LIVE_REPORTS)
def test_live_eqg_report_is_valid(report_path):
    report = load_report(report_path)

    assert report["decision"] == "SUFFICIENT"

    errors = get_errors(report)
    assert errors == [], [error.message for error in errors]


def test_invalid_decision_is_rejected():
    report = copy.deepcopy(load_report(SC01_REPORT_PATH))
    report["decision"] = "MAYBE_SUFFICIENT"

    assert get_errors(report)


def test_missing_dimension_is_rejected():
    report = copy.deepcopy(load_report(SC01_REPORT_PATH))
    del report["dimensions"]["consistency"]

    assert get_errors(report)


def test_invalid_dimension_status_is_rejected():
    report = copy.deepcopy(load_report(SC01_REPORT_PATH))
    report["dimensions"]["provenance"]["status"] = "maybe"

    assert get_errors(report)
