"""Application tests: personal-data tags reach the output and nothing leaks into diagnostics."""

import json

import pytest

from tests_app.sample_data import SAMPLE
from tritobol import Tritobol

EMAIL = "john@example.com"
PHONE = "+1 202-555-0147"
NAME = "John Smith"
API_KEY = "sk-test-example123456"
E2E_TEXT = f"Contact {NAME} at {EMAIL} or {PHONE}. His API key is {API_KEY}."
ORIGINALS = (EMAIL, PHONE, "202-555-0147", NAME, "John", "Smith", "john@")


def post(client, hdr, payload):
    return client.post("/api/optimize", json=payload, headers=hdr)


def result_of(client, hdr, payload):
    response = post(client, hdr, payload)
    assert response.status_code == 200, response.get_json()
    return response.get_json()["result"]


def diagnostics(result):
    """Everything the UI shows outside the user's own text panes (compare and diff)."""
    keys = ("segments", "notes", "warning", "options", "stats", "budget", "tokenizer")
    return json.dumps({key: result[key] for key in keys})


def test_each_tag_is_in_the_output_text(client, hdr):
    for original, tag in ((EMAIL, "[EMAIL]"), (PHONE, "[PHONE]"), (NAME, "[PERSONAL_NAME]")):
        result = result_of(client, hdr, {"text": f"Please reach {original} soon."})
        assert result["text"] == f"Please reach {tag} soon."
        assert original not in result["text"]
        assert result["personal_findings"] == 1


def test_output_text_is_exactly_the_engine_result(client, hdr):
    for mode in ("skip", "mask"):
        direct = Tritobol(sensitive_data=mode).optimize(E2E_TEXT, warn_on_truncation=False)
        shown = result_of(client, hdr, {"text": E2E_TEXT, "sensitive_data": mode})
        assert shown["text"] == direct.text
        assert shown["stats"]["optimized_tokens"] == direct.stats.optimized_tokens
        assert [s["kind"] for s in shown["segments"]] == [s.kind for s in direct.segments]


def test_end_to_end_sample_masks_personal_data_and_key(client, hdr):
    # Default mode ("skip") keeps credentials by design and tags personal data.
    skipped = result_of(client, hdr, {"text": E2E_TEXT})
    assert skipped["text"] == f"Contact [PERSONAL_NAME] at [EMAIL] or [PHONE]. His API key is {API_KEY}."
    assert skipped["personal_findings"] == 3 and skipped["sensitive_findings"] == 1
    # "mask" mode also replaces the key using the existing [REDACTED] behaviour.
    masked = result_of(client, hdr, {"text": E2E_TEXT, "sensitive_data": "mask"})
    assert masked["text"] == "Contact [PERSONAL_NAME] at [EMAIL] or [PHONE]. His API key is [REDACTED]."
    for original in (*ORIGINALS, API_KEY):
        assert original not in masked["text"]


def test_diagnostics_never_contain_original_personal_data(client, hdr):
    for mode in ("skip", "mask"):
        result = result_of(client, hdr, {"text": E2E_TEXT, "sensitive_data": mode})
        report = diagnostics(result)
        for original in ORIGINALS:
            assert original not in report, f"{original!r} leaked ({mode})"
        assert E2E_TEXT not in report
        personal = [s for s in result["segments"] if s["kind"] == "personal"]
        assert sorted(s["provider"] for s in personal) == ["EMAIL", "PERSONAL_NAME", "PHONE"]
        assert all(s["status"] == "masked" for s in personal)


def test_server_output_and_logs_do_not_contain_personal_data(client, hdr, capsys, caplog):
    with caplog.at_level("DEBUG"):
        result_of(client, hdr, {"text": E2E_TEXT, "sensitive_data": "mask"})
    captured = capsys.readouterr()
    seen = captured.out + captured.err + caplog.text
    for original in (*ORIGINALS, API_KEY):
        assert original not in seen


def test_disabling_personal_data_leaves_it_unchanged(client, hdr):
    result = result_of(client, hdr, {"text": E2E_TEXT, "personal_data": False})
    assert result["text"] == E2E_TEXT
    assert result["personal_findings"] == 0
    assert result["options"]["personal_data"] is False
    assert not [s for s in result["segments"] if s["kind"] == "personal"]


def test_credential_masking_still_works_with_personal_data_disabled(client, hdr):
    result = result_of(client, hdr, {"text": E2E_TEXT, "personal_data": False, "sensitive_data": "mask"})
    assert result["text"] == f"Contact {NAME} at {EMAIL} or {PHONE}. His API key is [REDACTED]."
    assert result["sensitive_findings"] == 1 and result["personal_findings"] == 0


def test_sensitive_data_off_disables_personal_data_as_well(client, hdr):
    result = result_of(client, hdr, {"text": E2E_TEXT, "sensitive_data": "off"})
    assert result["text"] == E2E_TEXT
    assert result["personal_findings"] == 0


def test_personal_data_is_on_by_default(client, hdr):
    result = result_of(client, hdr, {"text": f"Mail {EMAIL}"})
    assert result["text"] == "Mail [EMAIL]"
    assert result["options"]["personal_data"] is True


@pytest.mark.parametrize("bad", ["no", 1, 0, None, [], {}])
def test_personal_data_option_must_be_boolean(client, hdr, bad):
    response = post(client, hdr, {"text": "hello world", "personal_data": bad})
    assert response.status_code == 400
    error = response.get_json()["error"]
    assert error["code"] == "validation_error" and error["field"] == "personal_data"


def test_existing_output_without_personal_data_is_unchanged(client, hdr):
    direct = Tritobol().optimize(SAMPLE, warn_on_truncation=False)
    result = result_of(client, hdr, {"text": SAMPLE})
    assert result["text"] == direct.text
    assert result["personal_findings"] == 0 and result["sensitive_findings"] == 0
    assert set(result) >= {"stats", "budget", "segments", "diff", "options", "engine_version"}


def test_tags_respect_the_token_budget_and_recount(client, hdr):
    result = result_of(client, hdr, {"text": f"Mail {EMAIL} {NAME}", "max_tokens": 100})
    assert result["text"] == "Mail [EMAIL] [PERSONAL_NAME]"
    assert result["budget"]["verified_within_budget"] is True
