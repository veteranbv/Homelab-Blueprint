from __future__ import annotations

import io
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.check_links import check, check_external_url, external_urls, main, targets


class LinkTests(unittest.TestCase):
    def test_targets_include_markdown_and_picture_sources(self) -> None:
        text = (
            '[Guide](docs/guide.md)\n<img src="images/diagram.png" '
            'srcset="images/diagram.png 1x, images/diagram@2x.png 2x">\n'
        )
        self.assertEqual(
            ["docs/guide.md", "images/diagram.png", "images/diagram.png", "images/diagram@2x.png"],
            targets(text),
        )

    def test_bot_protection_counts_as_reachable(self) -> None:
        error = urllib.error.HTTPError("https://example.test", 403, "Forbidden", {}, None)
        with patch("urllib.request.urlopen", side_effect=error):
            self.assertIsNone(check_external_url("https://example.test"))

    def test_missing_external_page_is_reported(self) -> None:
        error = urllib.error.HTTPError("https://example.test", 404, "Not Found", {}, None)
        with patch("urllib.request.urlopen", side_effect=error):
            self.assertIn("HTTP 404", check_external_url("https://example.test") or "")

    def test_unreachable_host_is_reported(self) -> None:
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("no such host")):
            self.assertIn("no such host", check_external_url("https://example.test") or "")

    @patch("scripts.check_links.check_external", return_value=["https://example.test: HTTP 404"])
    @patch("scripts.check_links.check")
    def test_a_broken_link_fails_the_run(self, check_mock, _check_external) -> None:
        for arguments, local, expected in (
            ([], [], []),
            ([], ["README.md: missing gone.md"], ["README.md: missing gone.md"]),
            (["--external"], [], ["https://example.test: HTTP 404"]),
        ):
            check_mock.return_value = local
            with (
                patch("sys.argv", ["check_links.py", *arguments]),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()) as problems,
            ):
                self.assertEqual(1 if expected else 0, main(), arguments)
            self.assertEqual(expected, problems.getvalue().splitlines())

    def test_generated_and_dependency_trees_are_skipped(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "README.md").write_text("[guide](guide.md)\n", encoding="utf-8")
            (root / "guide.md").write_text("# Guide\n", encoding="utf-8")
            dependency = root / "node_modules" / "package"
            dependency.mkdir(parents=True)
            (dependency / "README.md").write_text("[missing](missing.md)\n", encoding="utf-8")

            self.assertEqual([], check(root))

    def check_pages(self, **pages: str) -> list[str]:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for name, text in pages.items():
                (root / f"{name}.md").write_text(text, encoding="utf-8")
            return check(root)

    def test_every_way_to_write_a_link_is_checked(self) -> None:
        for link in (
            "[page](gone.md)",
            '[page](gone.md "Title")',
            "[page](<gone.md>)",
            "[![badge](here.md)](gone.md)",
            "[a [nested] page](gone.md)",
            "[page][ref]\n\n[ref]: gone.md",
            '<a href="gone.md">page</a>',
        ):
            self.assertEqual(["start.md: missing gone.md"], self.check_pages(start=link, here=""), link)
        self.assertEqual(["start.md: empty link"], self.check_pages(start="[page]( )"))
        self.assertEqual([], self.check_pages(start="A note.[^1]\n\n[^1]: gone.md is fine here."))

    def test_heading_links_are_checked(self) -> None:
        page = (
            "# Storage & backup\n## Step\n## Step\n## Use `zfs send`\n## See [the plan](start.md)\n"
            '<a id="custom"></a>\n\n```bash\n# not a heading\n```\n## After the code\n'
        )
        for name in ("storage--backup", "step", "step-1", "use-zfs-send", "see-the-plan", "custom", "after-the-code"):
            self.assertEqual([], self.check_pages(start=f"[x](page.md#{name})", page=page), name)
        for name in ("step-2", "not-a-heading", "gone"):
            expected = [f"start.md: no heading for page.md#{name}"]
            self.assertEqual(expected, self.check_pages(start=f"[x](page.md#{name})", page=page), name)
        self.assertEqual([], self.check_pages(start="# Here\n[x](#here)"))
        self.assertEqual(["start.md: no heading for #gone"], self.check_pages(start="# Here\n[x](#gone)"))

    def test_external_addresses_keep_their_parentheses(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.md").write_text(
                "[a](https://example.test/Disk_(storage)#top) and [b](//example.test/x)", encoding="utf-8"
            )
            self.assertEqual(["https://example.test/Disk_(storage)"], external_urls(root))
            self.assertEqual([], check(root))

    def test_only_folders_inside_the_repository_are_skipped(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory) / "dist" / "clone"
            root.mkdir(parents=True)
            (root / "README.md").write_text("[guide](gone.md)\n", encoding="utf-8")
            self.assertEqual(["README.md: missing gone.md"], check(root))


if __name__ == "__main__":
    unittest.main()
