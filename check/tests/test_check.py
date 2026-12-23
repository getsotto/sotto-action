"""Tests for the Sotto machine check action wrapper."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


CHECKER_PATH = Path(__file__).resolve().parents[1] / "check.py"
SPEC = importlib.util.spec_from_file_location("sotto_check_under_test", CHECKER_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("could not load check/check.py")
checker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checker)

TOKEN_CANARY = "token-canary-do-not-print"
SERVER_CANARY = "https://server-canary.invalid"
NAME_CANARY = "private-config-name-canary"


def completed(
    returncode: int, stdout: bytes, stderr: bytes = b""
) -> subprocess.CompletedProcess[bytes]:
    """Build the byte-oriented result returned by the mocked CLI."""
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr=stderr)


class CheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="sotto-check-test-")
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name).resolve()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.template = self.workspace / "templates" / "service.env.example"
        self.template.parent.mkdir()
        self.template.write_text("SERVICE_URL=\n", encoding="utf-8")

        binary_name = "sotto.exe" if os.name == "nt" else "sotto"
        self.binary = self.root / binary_name
        self.binary.write_bytes(b"mock binary")
        self.output = self.root / "github-output"
        self.summary = self.root / "github-summary"
        self.summary.write_text("", encoding="utf-8")
        self.environment = {
            "SOTTO_BINARY_PATH": str(self.binary.resolve()),
            "GITHUB_WORKSPACE": str(self.workspace.resolve()),
            "SOTTO_TEMPLATE": "templates/service.env.example",
            "SOTTO_SERVER": SERVER_CANARY,
            "SOTTO_TOKEN": TOKEN_CANARY,
            "GITHUB_OUTPUT": str(self.output),
            "GITHUB_STEP_SUMMARY": str(self.summary),
        }

    def invoke(
        self,
        responses: list[subprocess.CompletedProcess[bytes]] | None = None,
        environment: dict[str, str] | None = None,
    ) -> tuple[int, str, str, list[object]]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        test_environment = self.environment if environment is None else environment
        with patch.dict(os.environ, test_environment, clear=True):
            with patch.object(
                checker.subprocess, "run", side_effect=responses or []
            ) as run_mock:
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    result = checker.main()
        self.assertIsInstance(result, int)
        return result, stdout.getvalue(), stderr.getvalue(), run_mock.call_args_list

    def output_text(self) -> str:
        return self.output.read_text(encoding="utf-8") if self.output.exists() else ""

    def summary_text(self) -> str:
        return self.summary.read_text(encoding="utf-8")

    def assert_no_canaries(self, stdout: str, stderr: str) -> None:
        self.assertEqual(self.summary_text(), "")
        for text in (stdout, stderr, self.output_text(), self.summary_text()):
            for canary in (TOKEN_CANARY, SERVER_CANARY, NAME_CANARY):
                self.assertNotIn(canary, text)

    def test_complete_report_probes_version_without_credentials_then_checks_absolute_template(
        self,
    ) -> None:
        result, stdout, stderr, calls = self.invoke(
            [
                completed(0, b"sotto 0.16.0\n"),
                completed(0, b'{"missing":[]}'),
            ]
        )

        self.assertEqual(result, 0)
        self.assertEqual(self.output_text(), "missing-count=0\n")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].args[0], [str(self.binary), "--version"])
        self.assertEqual(
            calls[1].args[0],
            [
                str(self.binary),
                "check",
                "--machine",
                str(self.template.resolve()),
                "--json",
            ],
        )
        version_environment = calls[0].kwargs["env"]
        check_environment = calls[1].kwargs["env"]
        self.assertNotIn("SOTTO_TOKEN", version_environment)
        self.assertNotIn("SOTTO_SERVER", version_environment)
        self.assertNotIn("GITHUB_OUTPUT", version_environment)
        self.assertNotIn("GITHUB_OUTPUT", check_environment)
        self.assertNotIn("GITHUB_STEP_SUMMARY", check_environment)
        self.assertEqual(check_environment["SOTTO_TOKEN"], TOKEN_CANARY)
        self.assertEqual(check_environment["SOTTO_SERVER"], SERVER_CANARY)
        self.assertEqual(calls[0].kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(calls[0].kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(calls[0].kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr, "")
        self.assertEqual(self.summary_text(), "")
        self.assert_no_canaries(stdout, stderr)

    def test_missing_names_return_failure_and_write_only_the_count(self) -> None:
        result, stdout, stderr, calls = self.invoke(
            [
                completed(0, b"sotto 0.16.0\n"),
                completed(
                    1,
                    json.dumps({"missing": [NAME_CANARY]}).encode("utf-8"),
                    (TOKEN_CANARY + " " + SERVER_CANARY).encode("utf-8"),
                ),
            ]
        )

        self.assertEqual(result, 1)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.output_text(), "missing-count=1\n")
        self.assertEqual(stderr, "Missing required configuration names: 1\n")
        self.assert_no_canaries(stdout, stderr)

    def test_malformed_report_fails_without_writing_a_count(self) -> None:
        result, stdout, stderr, _ = self.invoke(
            [completed(0, b"sotto 0.16.0\n"), completed(0, b"not-json")]
        )

        self.assertEqual(result, 1)
        self.assertEqual(self.output_text(), "")
        self.assert_no_canaries(stdout, stderr)

    def test_duplicate_report_keys_fail_without_writing_a_count(self) -> None:
        result, stdout, stderr, _ = self.invoke(
            [
                completed(0, b"sotto 0.16.0\n"),
                completed(
                    0,
                    b'{"missing":["'
                    + NAME_CANARY.encode()
                    + b'"],"missing":[]}',
                ),
            ]
        )

        self.assertEqual(result, 1)
        self.assertEqual(self.output_text(), "")
        self.assert_no_canaries(stdout, stderr)

    def test_duplicate_missing_names_fail_without_writing_a_count(self) -> None:
        duplicate_names = json.dumps(
            {"missing": [NAME_CANARY, NAME_CANARY]}
        ).encode("utf-8")
        result, stdout, stderr, _ = self.invoke(
            [completed(0, b"sotto 0.16.0\n"), completed(1, duplicate_names)]
        )

        self.assertEqual(result, 1)
        self.assertEqual(self.output_text(), "")
        self.assert_no_canaries(stdout, stderr)

    def test_extra_report_keys_fail_without_writing_a_count(self) -> None:
        result, stdout, stderr, _ = self.invoke(
            [
                completed(0, b"sotto 0.16.0\n"),
                completed(
                    0,
                    b'{"missing":[],"details":"'
                    + TOKEN_CANARY.encode()
                    + b'"}',
                ),
            ]
        )

        self.assertEqual(result, 1)
        self.assertEqual(self.output_text(), "")
        self.assert_no_canaries(stdout, stderr)

    def test_report_and_exit_status_must_agree_including_server_failure(self) -> None:
        cases = (
            (0, {"missing": [NAME_CANARY]}),
            (5, {"missing": [NAME_CANARY]}),
            (1, {"missing": [None]}),
            (1, {"missing": [""]}),
            (1, {"missing": NAME_CANARY}),
            (1, {"missing": []}),  # The server can fail even when the report claims completeness.
        )
        for check_status, report in cases:
            with self.subTest(check_status=check_status, report=report):
                result, stdout, stderr, _ = self.invoke(
                    [
                        completed(0, b"sotto 0.16.0\n"),
                        completed(check_status, json.dumps(report).encode("utf-8")),
                    ]
                )

                self.assertEqual(result, 1)
                self.assertEqual(self.output_text(), "")
                self.assert_no_canaries(stdout, stderr)

    def test_failed_fetch_never_writes_a_count(self) -> None:
        result, stdout, stderr, _ = self.invoke([
            completed(0, b"sotto 0.16.0\n"),
            completed(1, b"", TOKEN_CANARY.encode()),
        ])
        self.assertEqual(result, 1)
        self.assertEqual(self.output_text(), "")
        self.assert_no_canaries(stdout, stderr)

    def test_template_outside_checkout_is_refused_before_launch(self) -> None:
        environment = dict(self.environment, SOTTO_TEMPLATE="../outside.env")
        (self.root / "outside.env").touch()
        result, _, _, calls = self.invoke([], environment)
        self.assertEqual(result, 1)
        self.assertEqual(calls, [])

    def test_remote_http_is_refused_before_launch(self) -> None:
        for server in ("http://example.org", "http://127.0.0.1.example.org",
                       "http://127.0.0.1@remote.invalid", "http://remote.invalid\\@127.0.0.1"):
            with self.subTest(server=server):
                env = dict(self.environment, SOTTO_SERVER=server)
                result, stdout, stderr, calls = self.invoke([
                    completed(0, b"sotto 0.16.0\n"), completed(0, b'{"missing":[]}')
                ], env)
                self.assertEqual(result, 1)
                self.assertEqual(calls, [])
                self.assertEqual(self.output_text(), "")
                self.assert_no_canaries(stdout, stderr)

    def test_old_cli_fails_before_machine_check(self) -> None:
        result, stdout, stderr, calls = self.invoke([completed(0, b"sotto 0.15.9\n")])

        self.assertEqual(result, 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].args[0], [str(self.binary), "--version"])
        self.assertEqual(self.output_text(), "")
        self.assert_no_canaries(stdout, stderr)

    def test_missing_inputs_fail_before_running_the_cli(self) -> None:
        required = (
            "SOTTO_BINARY_PATH",
            "GITHUB_WORKSPACE",
            "SOTTO_TEMPLATE",
            "SOTTO_SERVER",
            "SOTTO_TOKEN",
            "GITHUB_OUTPUT",
        )
        for name in required:
            with self.subTest(missing=name):
                environment = self.environment.copy()
                del environment[name]
                result, stdout, stderr, calls = self.invoke([], environment)

                self.assertEqual(result, 1)
                self.assertEqual(calls, [])
                self.assertEqual(self.output_text(), "")
                self.assert_no_canaries(stdout, stderr)

    def test_empty_server_or_token_fails_before_running_the_cli(self) -> None:
        for name in ("SOTTO_SERVER", "SOTTO_TOKEN"):
            with self.subTest(empty=name):
                environment = self.environment.copy()
                environment[name] = "  "
                result, stdout, stderr, calls = self.invoke([], environment)

                self.assertEqual(result, 1)
                self.assertEqual(calls, [])
                self.assertEqual(self.output_text(), "")
                self.assert_no_canaries(stdout, stderr)

    def test_template_path_with_spaces_is_passed_as_one_absolute_argument(self) -> None:
        spaced_template = self.workspace / "templates with spaces" / "service config.env"
        spaced_template.parent.mkdir()
        spaced_template.write_text("SERVICE_URL=\n", encoding="utf-8")
        environment = self.environment.copy()
        environment["SOTTO_TEMPLATE"] = "templates with spaces/service config.env"

        result, stdout, stderr, calls = self.invoke(
            [completed(0, b"sotto 0.16.0\n"), completed(0, b'{"missing":[]}')],
            environment,
        )

        self.assertEqual(result, 0)
        self.assertEqual(calls[1].args[0][3], str(spaced_template.resolve()))
        self.assertEqual(self.output_text(), "missing-count=0\n")
        self.assert_no_canaries(stdout, stderr)


if __name__ == "__main__":
    unittest.main()
