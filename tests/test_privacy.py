from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts.check_privacy import main, scan


class PrivacyTests(unittest.TestCase):
    def test_sensitive_identifiers_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            private_ip = ".".join(("203", "0", "113", "42"))
            email = "owner" + "@" + "example.test"
            (root / "App.tsx").write_text(
                f"host={private_ip}\ncontact={email}\nprivate-codename\n",
                encoding="utf-8",
            )
            errors = scan(root, ["private-codename"])
        self.assertTrue(any("literal IP address" in error for error in errors))
        self.assertTrue(any("email address" in error for error in errors))
        self.assertTrue(any("configured private term" in error for error in errors))

    def test_public_prose_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "guide.md").write_text(
                "Use inventory, narrow tools, and tested recovery.\n",
                encoding="utf-8",
            )
            self.assertEqual([], scan(root, []))

    def test_local_dev_addresses_and_css_pseudo_elements_are_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            loopback = ".".join(("127", "0", "0", "1"))
            pseudo_element = ":" + ":before"
            (root / "playwright.config.ts").write_text(
                f"export const baseURL = 'http://{loopback}:4173'\n",
                encoding="utf-8",
            )
            (root / "styles.css").write_text(
                f".label{pseudo_element} {{ content: 'step'; }}\n",
                encoding="utf-8",
            )
            self.assertEqual([], scan(root, []))

    def test_compressed_ipv6_and_unquoted_secrets_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            compressed_ipv6 = "fd00" + ":" + ":" + "1"
            secret_assignment = "password=" + "correcthorsebatterystaple"
            (root / "config.txt").write_text(
                f"host={compressed_ipv6}\n{secret_assignment}\n",
                encoding="utf-8",
            )
            errors = scan(root, [])
        self.assertTrue(any("literal IP address" in error for error in errors))
        self.assertTrue(any("assigned secret" in error for error in errors))

    def test_unlisted_text_suffix_is_scanned(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            email = "owner" + "@" + "example.test"
            (root / "Guide.astro").write_text(f"contact={email}\n", encoding="utf-8")
            (root / "picture.png").write_bytes(f"contact={email}\n".encode())
            errors = scan(root, [])
        self.assertTrue(any(error.endswith("email address") and error.startswith("Guide.astro") for error in errors))
        self.assertFalse(any(error.startswith("picture.png") for error in errors))

    def test_vendored_review_fixtures_relax_only_the_email_check(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = root / ".github/scripts/fixtures/codex_review/synthetic_review.json"
            fixture.parent.mkdir(parents=True)
            email = "1+example-owner" + "@" + "users.noreply.github.com"
            private_ip = ".".join(("203", "0", "113", "42"))
            fixture.write_text(
                f'{{"author_email": "{email}", "host": "{private_ip}", "note": "private-codename"}}\n',
                encoding="utf-8",
            )
            (root / "elsewhere.json").write_text(f'{{"author_email": "{email}"}}\n', encoding="utf-8")
            errors = scan(root, ["private-codename"])
        fixture_errors = [error for error in errors if error.startswith(".github/")]
        self.assertFalse(any("email address" in error for error in fixture_errors))
        self.assertTrue(any("literal IP address" in error for error in fixture_errors))
        self.assertTrue(any("configured private term" in error for error in fixture_errors))
        self.assertTrue(any(error.startswith("elsewhere.json") and "email address" in error for error in errors))

    def scan_one(self, content: str | bytes, name: str = "notes.md") -> set[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = content.encode() if isinstance(content, str) else content
            (root / name).write_bytes(data)
            return {error.split(": ", 1)[1] for error in scan(root, ["private-codename"])}

    def test_secret_names_with_a_prefix_or_quotes_are_reported(self) -> None:
        value = "correct" + "horsebatterystaple"
        for line in (
            f"POSTGRES_PASSWORD={value}",
            f"  GITEA_TOKEN: {value}",
            f'{{"password": "{value}"}}',
            f'client_secret = "{value}"',
            f"--api-key={value}",
            f"AWS_SECRET_ACCESS_KEY={value}",
        ):
            self.assertEqual({"assigned secret"}, self.scan_one(line), line)
        header = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
        self.assertEqual({"private key"}, self.scan_one(header))

    def test_secret_references_are_allowed(self) -> None:
        for line in (
            "GITHUB_TOKEN: ${{ github.token }}",
            'token = os.environ.get("GITHUB_TOKEN")',
            "POSTGRES_PASSWORD_FILE=/run/secrets/postgres",
            "max_tokens: 4096",
        ):
            self.assertEqual(set(), self.scan_one(line), line)

    def test_addresses_and_names_are_reported_wherever_they_sit(self) -> None:
        address = ".".join(("203", "0", "113", "42"))
        for text, label in (
            (f"The host is {address}.", "literal IP address"),
            (f"Is it {address}? Yes.", "literal IP address"),
            ("-".join(("02", "ab", "cd", "ef", "01", "23")), "MAC address"),
            ("nas.tail1a2b3" + ".ts" + ".net", "local hostname"),
            ("nas" + ".internal", "local hostname"),
            ("nas" + ".local", "local hostname"),
            ("nas" + ".lan", "local hostname"),
            ("nas" + ".home.arpa", "local hostname"),
            ("VLAN" + " 40", "VLAN identifier"),
            ("op:" + "//Vault/item/field", "1Password reference"),
            ("/home" + "/someone", "local user path"),
            ("/Users" + "/someone", "local user path"),
        ):
            self.assertEqual({label}, self.scan_one(text), text)

    def test_every_way_to_write_a_vlan_number_is_reported(self) -> None:
        for text in (
            "VLAN" + "40",
            "VLAN" + ": 40",
            "VLAN" + " ID 40",
            "VLAN" + " tag 40",
            "VLAN" + "s 10 and 20",
            "VLAN" + " IDs 10, 20",
            "vlan" + "_id: 40",
            "vlan" + "-id=40",
            "native_vl" + "an=40",
            '{"vl' + 'an": 40}',
            '{"vl' + 'an_id": 40}',
        ):
            self.assertEqual({"VLAN identifier"}, self.scan_one(text), text)

    def test_a_private_network_written_with_a_wildcard_is_reported(self) -> None:
        for text, label in (
            ("10." + "20.30.x", "private 10/8 address"),
            ("10." + "20.x.x", "private 10/8 address"),
            ("172." + "16.4.x", "private 172.16/12 address"),
            ("192." + "168.20.x", "private 192.168/16 address"),
            ("192." + "168.20.X.", "private 192.168/16 address"),
            ("192." + "168.20.*", "private 192.168/16 address"),
        ):
            self.assertEqual({label}, self.scan_one(text), text)

    def test_general_talk_of_networks_is_allowed(self) -> None:
        for text in (
            "Remove VLAN IDs, MAC addresses and usernames.",
            "Use one VLAN per zone, not an impressive VLAN count.",
            "Use three VLANs. 10 hosts fit in each.",
            "Home routers often use 192.168.x.x or 10.x.x.x.",
        ):
            self.assertEqual(set(), self.scan_one(text), text)

    def test_version_numbers_and_web_paths_are_allowed(self) -> None:
        for text in ("Release 1.2.3.4.5 is out.", "https://example.com/home/guide", "Run tests internally."):
            self.assertEqual(set(), self.scan_one(text), text)

    def test_other_encodings_and_file_names_are_scanned(self) -> None:
        found = {"configured private term"}
        self.assertEqual(found, self.scan_one("the private-codename rack".encode("utf-16")))
        self.assertEqual(found, self.scan_one(b"caf\xe9, the private-codename rack"))
        in_name = {"configured private term in the file name"}
        self.assertEqual(in_name, self.scan_one("clean", "Private-Codename.md"))
        self.assertEqual(in_name, self.scan_one(b"\x89PNG", "private-codename.png"))

    def test_only_folders_inside_the_repository_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "dist" / "clone"
            (root / "dist").mkdir(parents=True)
            (root / "guide.md").write_text("private-codename", encoding="utf-8")
            (root / "dist" / "built.md").write_text("private-codename", encoding="utf-8")
            errors = scan(root, ["private-codename"])
        self.assertEqual(["guide.md:1: configured private term"], errors)

    def test_the_owner_denylist_comes_from_the_environment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "guide.md").write_text("the private-codename rack", encoding="utf-8")
            for terms, expected in (("other, Private-Codename", ["guide.md:1: configured private term"]), ("", [])):
                with patch.dict("os.environ", {"BLUEPRINT_PRIVATE_TERMS": terms}):
                    self.assertEqual(expected, scan(root), terms)

    def test_a_finding_fails_the_run(self) -> None:
        for errors, code in ((["guide.md:1: local hostname"], 1), ([], 0)):
            with (
                patch("scripts.check_privacy.scan", return_value=errors),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()) as problems,
            ):
                self.assertEqual(code, main())
            self.assertEqual(errors, problems.getvalue().splitlines())


if __name__ == "__main__":
    unittest.main()
