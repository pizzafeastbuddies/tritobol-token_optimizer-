"""Tests for personal-data replacement inside the optimizer (Piece 2).

Piece 1 (``find_personal_data``) is tested in ``test_personal_data.py``. These
tests cover how the optimizer uses it: replacement tags, offsets, overlap with
credentials, privacy-safe segment logs and the on/off configuration.
"""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from tritobol import Tritobol, process_path
from tritobol.__main__ import main

EMAIL = "john@example.com"
PHONE = "+1 202-555-0147"
NAME = "John Smith"
API_KEY = "sk-test-example123456"
SAMPLE = (
    f"Contact {NAME} at {EMAIL} or {PHONE}. His API key is {API_KEY}."
)


def optimize(text: str, **options):
    return Tritobol(**options).optimize(text, warn_on_truncation=False)


def personal_logs(result):
    return [seg for seg in result.segments if seg.kind == "personal"]


class ReplacementTests(unittest.TestCase):
    def test_email_is_replaced(self) -> None:
        result = optimize(f"Please write to {EMAIL} about the invoice.")
        self.assertEqual(result.text, "Please write to [EMAIL] about the invoice.")

    def test_phone_number_is_replaced(self) -> None:
        result = optimize(f"Call {PHONE} tomorrow morning.")
        self.assertEqual(result.text, "Call [PHONE] tomorrow morning.")

    def test_full_personal_name_is_replaced(self) -> None:
        result = optimize(f"Please ask {NAME} about the schedule.")
        self.assertEqual(
            result.text, "Please ask [PERSONAL_NAME] about the schedule."
        )

    def test_title_based_name_outside_the_name_lists_is_replaced(self) -> None:
        result = optimize("Dear Zxqvt Plorbin, thank you for waiting.")
        self.assertEqual(result.text, "Dear [PERSONAL_NAME], thank you for waiting.")

    def test_multiple_matches_in_one_text(self) -> None:
        result = optimize(
            f"{NAME} wrote from {EMAIL}; call {PHONE} or email maria@example.org."
        )
        self.assertEqual(
            result.text,
            "[PERSONAL_NAME] wrote from [EMAIL]; call [PHONE] or email [EMAIL].",
        )
        self.assertEqual(len(personal_logs(result)), 4)

    def test_no_match_text_is_unchanged(self) -> None:
        text = "The cache was cleared at 14:32 UTC and the service restarted."
        result = optimize(text)
        self.assertEqual(result.text, text)
        self.assertEqual(personal_logs(result), [])

    def test_replacement_positions_with_shifting_lengths(self) -> None:
        # Tags and [REDACTED] have different lengths from what they replace, so
        # any stale offset would corrupt a later match.
        text = (
            f"{EMAIL} first, then password = 'abcdefghijkl', then {NAME}, "
            f"then {PHONE}, then key {API_KEY} end."
        )
        masked = optimize(text, sensitive_data="mask")
        self.assertEqual(
            masked.text,
            "[EMAIL] first, then password = '[REDACTED]', then [PERSONAL_NAME], "
            "then [PHONE], then key [REDACTED] end.",
        )
        skipped = optimize(text)
        self.assertEqual(
            skipped.text,
            "[EMAIL] first, then password = 'abcdefghijkl', then [PERSONAL_NAME], "
            f"then [PHONE], then key {API_KEY} end.",
        )

    def test_match_at_start_and_end_of_text(self) -> None:
        result = optimize(f"{EMAIL} and then {PHONE}")
        self.assertEqual(result.text, "[EMAIL] and then [PHONE]")

    def test_repeated_identical_value_gets_one_tag_and_one_log_each(self) -> None:
        result = optimize(f"A: {EMAIL}\nB: {EMAIL}")
        self.assertEqual(result.text, "A: [EMAIL]\nB: [EMAIL]")
        self.assertEqual(len(personal_logs(result)), 2)

    def test_literal_tag_text_in_input_is_left_alone(self) -> None:
        result = optimize(f"Already tagged [EMAIL] and real {EMAIL}.")
        self.assertEqual(result.text, "Already tagged [EMAIL] and real [EMAIL].")

    def test_text_that_looks_like_an_internal_placeholder_is_preserved(self) -> None:
        result = optimize(f"Literal TRITOBOLPERSONALDATA0END and {EMAIL}.")
        self.assertEqual(result.text, "Literal TRITOBOLPERSONALDATA0END and [EMAIL].")


class DeduplicationTests(unittest.TestCase):
    def test_lines_that_differ_only_by_personal_value_are_not_merged(self) -> None:
        text = (
            "Please send the quarterly report to john@example.com today.\n\n"
            "Please send the quarterly report to maria@example.org today."
        )
        result = optimize(text)
        self.assertEqual(result.text.count("[EMAIL]"), 2)
        self.assertEqual(result.stats.removed_paragraphs, 0)

    def test_identical_repeated_lines_are_still_deduplicated(self) -> None:
        line = f"Please send the quarterly report to {EMAIL} today."
        result = optimize(f"{line}\n\n{line}")
        self.assertEqual(result.text, "Please send the quarterly report to [EMAIL] today.")
        self.assertEqual(result.stats.removed_paragraphs, 1)


class CredentialInteractionTests(unittest.TestCase):
    def test_api_key_is_kept_in_skip_mode_and_personal_data_is_tagged(self) -> None:
        result = optimize(SAMPLE)
        self.assertEqual(
            result.text,
            f"Contact [PERSONAL_NAME] at [EMAIL] or [PHONE]. His API key is {API_KEY}.",
        )
        self.assertEqual(
            [seg.kind for seg in result.segments if seg.kind == "sensitive"],
            ["sensitive"],
        )

    def test_api_key_is_masked_in_mask_mode_and_personal_data_is_tagged(self) -> None:
        result = optimize(SAMPLE, sensitive_data="mask")
        self.assertEqual(
            result.text,
            "Contact [PERSONAL_NAME] at [EMAIL] or [PHONE]. His API key is [REDACTED].",
        )
        for secret in (API_KEY, EMAIL, PHONE, NAME):
            self.assertNotIn(secret, result.text)

    def test_existing_assignment_secret_still_masked_next_to_personal_data(self) -> None:
        text = f"Owner: {NAME} ({EMAIL})\npassword = 'hunter2hunter2'\n"
        result = optimize(text, sensitive_data="mask")
        self.assertIn("password = '[REDACTED]'", result.text)
        self.assertIn("[PERSONAL_NAME]", result.text)
        self.assertIn("[EMAIL]", result.text)
        self.assertNotIn("hunter2hunter2", result.text)

    def test_private_key_block_and_confidential_line_still_masked(self) -> None:
        text = (
            f"From {NAME}.\n"
            "-----BEGIN PRIVATE KEY-----\nQUJDREVGR0g=\n-----END PRIVATE KEY-----\n"
            f"CONFIDENTIAL: launch date moves, ask {EMAIL}\n"
        )
        result = optimize(text, sensitive_data="mask")
        self.assertNotIn("QUJDREVGR0g=", result.text)
        self.assertNotIn("launch date", result.text)
        self.assertIn("[PERSONAL_NAME]", result.text)

    def test_credential_wins_when_a_personal_match_is_inside_it(self) -> None:
        text = f"api_key = '{EMAIL}-abcdefghij'"
        masked = optimize(text, sensitive_data="mask")
        self.assertEqual(masked.text, "api_key = '[REDACTED]'")
        self.assertEqual(personal_logs(masked), [])
        self.assertEqual(len([s for s in masked.segments if s.kind == "sensitive"]), 1)
        # Skip mode leaves the whole credential value untouched, by design.
        skipped = optimize(text)
        self.assertEqual(skipped.text, text)
        self.assertEqual(personal_logs(skipped), [])

    def test_no_overlapping_or_nested_tags(self) -> None:
        result = optimize(SAMPLE, sensitive_data="mask")
        self.assertNotIn("[[", result.text)
        self.assertNotIn("]]", result.text)
        self.assertEqual(result.text.count("[EMAIL]"), 1)
        self.assertEqual(result.text.count("[PHONE]"), 1)
        self.assertEqual(result.text.count("[PERSONAL_NAME]"), 1)
        self.assertEqual(len(personal_logs(result)), 3)


class ConfigurationTests(unittest.TestCase):
    def test_enabled_by_default(self) -> None:
        engine = Tritobol()
        self.assertTrue(engine.personal_data)
        self.assertEqual(engine.sensitive_data, "skip")
        result = engine.optimize(f"Mail {EMAIL}", warn_on_truncation=False)
        self.assertEqual(result.text, "Mail [EMAIL]")

    def test_can_be_disabled_explicitly(self) -> None:
        result = optimize(SAMPLE, personal_data=False)
        self.assertEqual(result.text, SAMPLE)
        self.assertEqual(personal_logs(result), [])

    def test_secret_detection_still_works_when_personal_data_is_disabled(self) -> None:
        masked = optimize(SAMPLE, personal_data=False, sensitive_data="mask")
        self.assertEqual(
            masked.text,
            f"Contact {NAME} at {EMAIL} or {PHONE}. His API key is [REDACTED].",
        )
        self.assertEqual(personal_logs(masked), [])
        self.assertEqual(
            len([s for s in masked.segments if s.kind == "sensitive"]), 1
        )
        skipped = optimize(SAMPLE, personal_data=False)
        self.assertEqual(skipped.text, SAMPLE)
        self.assertEqual(
            [s.status for s in skipped.segments if s.kind == "sensitive"],
            ["protected"],
        )

    def test_sensitive_data_off_disables_all_local_scanning(self) -> None:
        result = optimize(SAMPLE, sensitive_data="off")
        self.assertEqual(result.text, SAMPLE)
        self.assertEqual(
            [s.kind for s in result.segments if s.kind in {"sensitive", "personal"}],
            [],
        )

    def test_personal_data_must_be_a_bool(self) -> None:
        with self.assertRaises(ValueError):
            Tritobol(personal_data="no")  # type: ignore[arg-type]

    def test_trim_applies_the_same_replacement(self) -> None:
        self.assertEqual(Tritobol().trim(f"Mail {EMAIL}"), "Mail [EMAIL]")

    def test_replacement_survives_a_token_budget(self) -> None:
        result = Tritobol().optimize(
            f"Mail {EMAIL}", max_tokens=50, warn_on_truncation=False
        )
        self.assertEqual(result.text, "Mail [EMAIL]")


class PrivacyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = (
            f"Contact {NAME} at {EMAIL} or {PHONE}.\n\n"
            "Second contact Maria Garcia, maria.garcia@example.org, 020 7946 0958.\n"
            f"His API key is {API_KEY}."
        )
        self.values = [
            EMAIL, "john", "John", "Smith", PHONE, "202-555-0147", "0147",
            "maria.garcia@example.org", "Maria", "Garcia", "7946 0958",
        ]

    def _assert_clean(self, serialized: str) -> None:
        for value in self.values:
            self.assertNotIn(value, serialized, f"{value!r} leaked into a log")
        self.assertNotIn(self.text, serialized)

    def test_segment_logs_never_contain_matched_values(self) -> None:
        for mode in ("skip", "mask"):
            result = optimize(self.text, sensitive_data=mode)
            self.assertEqual(len(personal_logs(result)), 6, mode)
            self._assert_clean(
                json.dumps([asdict(seg) for seg in result.segments])
            )
            self._assert_clean(repr(result.segments))

    def test_personal_logs_hold_only_safe_metadata(self) -> None:
        result = optimize(self.text)
        kinds = set()
        for seg in personal_logs(result):
            self.assertEqual(seg.kind, "personal")
            self.assertEqual(seg.status, "masked")
            self.assertIn(seg.provider, {"EMAIL", "PHONE", "PERSONAL_NAME"})
            self.assertIn(f"[{seg.provider}]", seg.detail)
            self.assertIn("omitted from logs", seg.detail)
            self.assertIsInstance(seg.original_tokens, int)
            self.assertIsInstance(seg.optimized_tokens, int)
            kinds.add(seg.provider)
        self.assertEqual(kinds, {"EMAIL", "PHONE", "PERSONAL_NAME"})

    def test_cli_stderr_and_report_never_contain_matched_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            report_path = Path(temporary) / "report.json"
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch("sys.stdin", io.StringIO(self.text)), \
                    redirect_stdout(stdout), redirect_stderr(stderr):
                status = main(["--report", str(report_path)])
            self.assertEqual(status, 0)
            self.assertIn("[EMAIL]", stdout.getvalue())
            self._assert_clean(stderr.getvalue())
            self._assert_clean(report_path.read_text(encoding="utf-8"))
            self.assertIn("segment personal: masked", stderr.getvalue())


class CliAndBatchTests(unittest.TestCase):
    def _run(self, args: list[str], text: str) -> str:
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("sys.stdin", io.StringIO(text)), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(main(args), 0)
        return stdout.getvalue()

    def test_cli_replaces_personal_data_by_default(self) -> None:
        self.assertEqual(self._run([], f"Mail {EMAIL}").strip(), "Mail [EMAIL]")

    def test_cli_flag_disables_personal_data_replacement(self) -> None:
        output = self._run(["--no-personal-data"], f"Mail {EMAIL}")
        self.assertEqual(output.strip(), f"Mail {EMAIL}")

    def test_cli_flag_keeps_credential_masking(self) -> None:
        output = self._run(
            ["--no-personal-data", "--sensitive-data", "mask"],
            f"Mail {EMAIL} key {API_KEY}",
        )
        self.assertEqual(output.strip(), f"Mail {EMAIL} key [REDACTED]")

    def test_cli_sensitive_data_off_disables_personal_data_too(self) -> None:
        output = self._run(["--sensitive-data", "off"], f"Mail {EMAIL}")
        self.assertEqual(output.strip(), f"Mail {EMAIL}")

    def test_batch_honours_the_personal_data_option(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "notes.txt"
            source.write_text(f"Mail {EMAIL}\n", encoding="utf-8")
            on = Path(temporary) / "on.txt"
            off = Path(temporary) / "off.txt"
            process_path(source, on)
            process_path(source, off, personal_data=False)
            self.assertEqual(on.read_text(encoding="utf-8").strip(), "Mail [EMAIL]")
            self.assertEqual(
                off.read_text(encoding="utf-8").strip(), f"Mail {EMAIL}"
            )
            self.assertEqual(source.read_text(encoding="utf-8"), f"Mail {EMAIL}\n")


if __name__ == "__main__":
    unittest.main()
