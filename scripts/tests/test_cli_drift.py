"""Offline tests for the pinned Sotto CLI release drift check."""

import importlib.util
import subprocess
from unittest.mock import patch
import unittest
from pathlib import Path


CHECKER_PATH = Path(__file__).resolve().parents[1] / "check_cli_drift.py"
SPEC = importlib.util.spec_from_file_location("check_cli_drift", CHECKER_PATH)
if SPEC is None or SPEC.loader is None:
    raise ImportError(f"cannot load CLI drift checker at {CHECKER_PATH}")
CHECKER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CHECKER)


ARCHIVE_NAMES = (
    "sotto-v0.16.0-x86_64-unknown-linux-gnu.tar.gz",
    "sotto-v0.16.0-aarch64-unknown-linux-gnu.tar.gz",
    "sotto-v0.16.0-aarch64-apple-darwin.tar.gz",
    "sotto-v0.16.0-x86_64-apple-darwin.tar.gz",
    "sotto-v0.16.0-x86_64-pc-windows-msvc.zip",
)
REQUIRED_ASSET_NAMES = (
    *ARCHIVE_NAMES,
    *(f"{name}.sigstore.json" for name in ARCHIVE_NAMES),
    "SHA256SUMS",
    "SHA256SUMS.sigstore.json",
)
WORKFLOW = "env:\n  SOTTO_TEST_VERSION: v0.16.0\njobs:\n  test:\n"
README = "## Example\n\n    sotto-version: v0.16.0\n"


def make_release(
    tag_name="v0.16.0", *, draft=False, prerelease=False, asset_names=None
):
    if asset_names is None:
        asset_names = REQUIRED_ASSET_NAMES
    return {
        "tag_name": tag_name,
        "draft": draft,
        "prerelease": prerelease,
        "published_at": "2026-12-01T12:00:00Z",
        "assets": [
            {"name": name.replace("v0.16.0", tag_name), "state": "uploaded", "size": 1024}
            for name in asset_names
        ],
    }


class CliDriftTests(unittest.TestCase):
    def test_matching_release_allows_extra_openapi_asset_and_ignores_prose(self):
        release = make_release(
            asset_names=(*REQUIRED_ASSET_NAMES, "openapi.json")
        )
        readme = (
            "## Example\n\n    sotto-version: v0.16.0\n\n"
            "Earlier documentation mentioned `sotto-version: v0.12.0`.\n"
        )

        status, markdown = CHECKER.evaluate(release, WORKFLOW, readme)

        self.assertEqual(status, 0, markdown)

    def test_newer_release_reports_both_affected_paths_and_release_link(self):
        status, markdown = CHECKER.evaluate(
            make_release("v0.17.0"), WORKFLOW, README
        )

        self.assertEqual(status, 1, markdown)
        self.assertIn("`.github/workflows/test.yml:2`", markdown)
        self.assertIn("`README.md:3`", markdown)
        self.assertIn("https://github.com/getsotto/sotto/releases/tag/v0.17.0", markdown)

    def test_missing_bundle_is_unavailable_without_a_stale_pin_warning(self):
        missing_bundle = "sotto-v0.16.0-x86_64-pc-windows-msvc.zip.sigstore.json"
        assets = tuple(name for name in REQUIRED_ASSET_NAMES if name != missing_bundle)

        status, markdown = CHECKER.evaluate(
            make_release("v0.17.0", asset_names=assets), WORKFLOW, README
        )

        self.assertEqual(status, 2, markdown)
        self.assertIn(missing_bundle.replace("v0.16.0", "v0.17.0"), markdown)
        self.assertNotIn("pin drift", markdown.lower())

    def test_api_failure_is_unavailable_without_a_stale_pin_warning(self):
        with patch.object(subprocess, "run", side_effect=subprocess.CalledProcessError(1, "gh")):
            status, markdown = CHECKER.evaluate(CHECKER.latest_release(), WORKFLOW, README)

        self.assertEqual(status, 2, markdown)
        self.assertNotIn("pin drift", markdown.lower())

    def test_draft_and_prerelease_are_unavailable(self):
        for flags in ({"draft": True}, {"prerelease": True}):
            with self.subTest(flags=flags):
                status, markdown = CHECKER.evaluate(
                    make_release(**flags), WORKFLOW, README
                )

                self.assertEqual(status, 2, markdown)
                self.assertNotIn("pin drift", markdown.lower())

    def test_missing_workflow_and_readme_pins_are_drift(self):
        status, markdown = CHECKER.evaluate(
            make_release(), "env:\njobs:\n", "## No CLI pin\n"
        )

        self.assertEqual(status, 1, markdown)
        self.assertIn(".github/workflows/test.yml", markdown)
        self.assertIn("README.md", markdown)

    def test_stale_second_readme_example_is_reported(self):
        readme = "    sotto-version: v0.16.0\n    sotto-version: v0.15.0\n"

        status, markdown = CHECKER.evaluate(make_release(), WORKFLOW, readme)

        self.assertEqual(status, 1, markdown)
        self.assertIn("`README.md:2`", markdown)
        self.assertIn("v0.15.0", markdown)

    def test_commented_env_heading_keeps_the_shared_pin(self):
        workflow = WORKFLOW.replace("env:", "env: # shared CLI version")
        status, markdown = CHECKER.evaluate(make_release(), workflow, README)
        self.assertEqual(status, 0, markdown)

    def test_stale_quoted_input_among_matching_examples(self):
        for quote in ("'", '"'):
            with self.subTest(quote=quote):
                readme = README + f"    {quote}sotto-version{quote}: v0.15.0\n"
                status, markdown = CHECKER.evaluate(make_release(), WORKFLOW, readme)
                self.assertEqual(status, 1, markdown)
                self.assertIn("`README.md:4`", markdown)

    def test_quoted_pins_and_comments(self):
        workflow = WORKFLOW.replace("v0.16.0", "'v0.16.0' # stable")
        readme = README.replace("v0.16.0", '"v0.16.0"')
        status, markdown = CHECKER.evaluate(make_release(), workflow, readme)
        self.assertEqual(status, 0, markdown)

    def test_unuploaded_or_empty_asset_is_incomplete(self):
        for state, size in (("uploaded", 0), ("new", 1024)):
            with self.subTest(state=state, size=size):
                release = make_release()
                release["assets"][-1].update(state=state, size=size)

                status, markdown = CHECKER.evaluate(release, WORKFLOW, README)

                self.assertEqual(status, 2, markdown)
                self.assertIn("SHA256SUMS.sigstore.json", markdown)
                self.assertNotIn("pin drift", markdown.lower())


if __name__ == "__main__":
    unittest.main()
