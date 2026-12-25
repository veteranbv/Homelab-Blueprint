from __future__ import annotations

import datetime as dt
import io
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts.audit_recommendations import audit_live, check_url, load_registry, main, request_json, validate

TODAY = dt.date(2026, 7, 16)
PROJECT = {
    "id": "sample",
    "name": "Sample",
    "category": "monitoring",
    "homepage": "https://example.test",
    "github": "owner/sample",
    "classification": "default",
    "tier": "starter",
    "last_reviewed": TODAY,
}


class RecommendationTests(unittest.TestCase):
    def test_registry_is_valid_at_review_date(self) -> None:
        # Validate as of the newest review so the test survives each re-review.
        projects = load_registry()
        review_date = max(project["last_reviewed"] for project in projects)
        errors = validate(projects, review_date, 120)
        self.assertEqual([], errors)

    def test_duplicate_ids_are_rejected(self) -> None:
        project = load_registry()[0]
        errors = validate([project, project], dt.date(2026, 7, 16), 120)
        self.assertTrue(any("duplicate id" in error for error in errors))

    def test_stale_review_is_rejected(self) -> None:
        project = dict(load_registry()[0])
        project["last_reviewed"] = dt.date(2025, 1, 1)
        errors = validate([project], dt.date(2026, 7, 16), 120)
        self.assertTrue(any("days old" in error for error in errors))

    def test_datetime_review_value_is_rejected(self) -> None:
        project = dict(load_registry()[0])
        project["last_reviewed"] = dt.datetime(2026, 7, 16, tzinfo=dt.UTC)
        errors = validate([project], dt.date(2026, 7, 16), 120)
        self.assertTrue(any("must be a TOML date" in error for error in errors))

    def test_bot_protection_still_counts_as_reachable(self) -> None:
        for code in (401, 403, 429):
            error = urllib.error.HTTPError("https://example.test", code, "Refused", {}, None)
            with patch("urllib.request.urlopen", side_effect=error):
                check_url("https://example.test")

    def test_missing_homepage_is_rejected(self) -> None:
        error = urllib.error.HTTPError("https://example.test", 404, "Not Found", {}, None)
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(urllib.error.HTTPError):
                check_url("https://example.test")

    @patch("scripts.audit_recommendations.check_url")
    @patch("scripts.audit_recommendations.request_json")
    def test_stale_repository_activity_is_rejected(self, request_json, _check_url) -> None:
        project = dict(load_registry()[0])
        request_json.return_value = {
            "archived": False,
            "disabled": False,
            "pushed_at": "2024-01-01T00:00:00Z",
        }
        errors = audit_live([project], dt.date(2026, 7, 16), 365)
        self.assertTrue(any("last GitHub push" in error for error in errors))

    @patch("scripts.audit_recommendations.audit_live")
    @patch("scripts.audit_recommendations.load_registry")
    def test_metadata_errors_skip_live_audit(self, load_registry_mock, audit_live_mock) -> None:
        load_registry_mock.return_value = [{"name": "Incomplete"}]
        with patch("sys.argv", ["audit_recommendations.py"]):
            with redirect_stderr(io.StringIO()):
                self.assertEqual(1, main())
        audit_live_mock.assert_not_called()

    @patch("scripts.audit_recommendations.audit_live", return_value=["sample: GitHub repository is archived"])
    @patch("scripts.audit_recommendations.load_registry")
    def test_an_overdue_review_does_not_hide_a_live_problem(self, load_registry_mock, _audit_live) -> None:
        load_registry_mock.return_value = [PROJECT | {"last_reviewed": dt.date.today() - dt.timedelta(days=121)}]
        overdue = "sample: review is 121 days old\n"
        for arguments, expected in (
            (["--offline"], overdue),
            ([], overdue + "sample: GitHub repository is archived\n"),
        ):
            with (
                patch("sys.argv", ["audit_recommendations.py", *arguments]),
                redirect_stderr(io.StringIO()) as problems,
            ):
                self.assertEqual(1, main(), arguments)
            self.assertEqual(expected, problems.getvalue())

    def test_each_metadata_mistake_is_named(self) -> None:
        self.assertEqual([], validate([PROJECT], TODAY, 120))
        for change, message in (
            ({"classification": "favorite"}, "invalid classification"),
            ({"tier": "expert"}, "invalid tier"),
            ({"homepage": "http://example.test"}, "homepage must use https"),
            ({"last_reviewed": TODAY + dt.timedelta(days=1)}, "last_reviewed is in the future"),
            ({"github": "https://github.com/owner"}, "github must be owner/repository"),
            ({"github": "sample"}, "github must be owner/repository"),
        ):
            self.assertEqual([f"sample: {message}"], validate([PROJECT | change], TODAY, 120), change)

    def test_a_registry_without_projects_or_of_another_version_is_rejected(self) -> None:
        for text in ("schema_version = 1\n", 'schema_version = 2\n[[project]]\nid = "sample"\n'):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "recommendations.toml"
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError, msg=text):
                    load_registry(path)

    def live_errors(self, answer: dict[str, object], **project: object) -> list[str]:
        healthy = {"full_name": "Owner/Sample", "archived": False, "disabled": False, "pushed_at": "2026-07-01T00:00:00Z"}
        with (
            patch("scripts.audit_recommendations.check_url"),
            patch("scripts.audit_recommendations.request_json", return_value=healthy | answer),
        ):
            return audit_live([PROJECT | project], TODAY, 365)

    def test_each_problem_of_a_repository_is_named(self) -> None:
        self.assertEqual([], self.live_errors({}))
        for answer, message in (
            ({"full_name": "new-owner/sample"}, "GitHub repository is now new-owner/sample"),
            ({"archived": True}, "GitHub repository is archived"),
            ({"disabled": True}, "GitHub repository is disabled"),
            ({"pushed_at": None}, "GitHub activity date is unavailable"),
        ):
            self.assertEqual([f"sample: {message}"], self.live_errors(answer), answer)
        self.assertEqual([], self.live_errors({"pushed_at": "2024-01-01T00:00:00Z"}, activity_exempt=True))

    def test_a_homepage_or_repository_that_is_gone_is_reported(self) -> None:
        gone = urllib.error.HTTPError("https://example.test", 404, "Not Found", {}, None)
        with patch("urllib.request.urlopen", side_effect=gone):
            errors = audit_live([PROJECT], TODAY, 365)
        reason = "check failed: HTTP Error 404: Not Found"
        self.assertEqual([f"sample: homepage {reason}", f"sample: GitHub {reason}"], errors)

    def test_github_gets_the_token(self) -> None:
        for environment, header in (({"GITHUB_TOKEN": "sample"}, "Bearer sample"), ({}, None)):
            with (
                patch.dict("os.environ", environment, clear=True),
                patch("urllib.request.urlopen", return_value=io.BytesIO(b"{}")) as urlopen,
            ):
                request_json("https://example.test")
            self.assertEqual(header, urlopen.call_args.args[0].get_header("Authorization"))

    @patch("scripts.audit_recommendations.audit_live", return_value=["sample: GitHub repository is archived"])
    @patch("scripts.audit_recommendations.load_registry", return_value=[PROJECT | {"last_reviewed": dt.date.today()}])
    def test_a_live_problem_fails_the_run_unless_it_is_offline(self, _load_registry, audit_live_mock) -> None:
        for arguments, code in ((["--offline"], 0), ([], 1)):
            audit_live_mock.reset_mock()
            with (
                patch("sys.argv", ["audit_recommendations.py", *arguments]),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()) as problems,
            ):
                self.assertEqual(code, main(), arguments)
            self.assertEqual(code, audit_live_mock.call_count)
            self.assertEqual("sample: GitHub repository is archived\n" * code, problems.getvalue())


if __name__ == "__main__":
    unittest.main()
