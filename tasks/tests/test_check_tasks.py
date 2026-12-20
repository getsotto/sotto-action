#!/usr/bin/env python3
"""Unit tests for the tasks companion checker.

The tests run the real checker as a subprocess against a stub CLI, because the
contract under test is the process boundary: exit status, outputs, summary and
log text. A stub lets each test hand the checker a contradictory or malformed
report that the real CLI would never produce, which is exactly the shape a
future CLI change could produce by accident. Canary strings ride inside the
stub reports so a test can prove they never reach an output, the summary or
the wrapper's own error text.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECKER = Path(__file__).resolve().parents[1] / "check_tasks.py"
CANARY_TASK = "forbidden-canary-task"
CANARY_DESCRIPTION = "Forbidden canary description"
CANARY_SECRET = "SECRET_CANARY"
STUB = r'''
import json, os, sys
mode = os.environ.get("STUB_MODE", "")
version = os.environ.get("STUB_VERSION", "sotto 0.15.0")
args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as handle:
    handle.write(json.dumps({"args": args, "cwd": os.getcwd(), "token_present": "SOTTO_TOKEN" in os.environ}) + "\n")
if args == ["--version"]:
    print(os.environ.get("STUB_VERSION", "sotto 0.15.0"))
    sys.exit(int(os.environ.get("STUB_VERSION_EXIT", "0")))
if args[:2] == ["task", "validate"]:
    if mode == "validate-fail":
        print("error: invalid declaration mentioning forbidden-canary-task", file=sys.stderr)
        sys.exit(1)
    print(os.environ.get("STUB_VALIDATE_LINE", "valid: 1 task"))
    sys.exit(0)
if args[:2] == ["task", "ls"]:
    report = os.environ.get("STUB_LIST_JSON", '[{"name":"forbidden-canary-task","description":"Forbidden canary description","environments":["dev"]}]')
    print(report)
    sys.exit(int(os.environ.get("STUB_LIST_EXIT", "0")))
if args[:2] == ["task", "policy"]:
    report = os.environ.get("STUB_POLICY_JSON", '{"version":1,"passed":true,"violations":[]}')
    print(report)
    if "false" in report:
        print("error: task policy check failed", file=sys.stderr)
    sys.exit(int(os.environ.get("STUB_POLICY_EXIT", "0")))
print("unexpected arguments", file=sys.stderr)
sys.exit(9)
'''


class CheckerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="sotto-tasks-test-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        (self.checkout / "sotto.toml").write_text("project = \"probe\"\n")
        (self.checkout / "sotto.tasks.toml").write_text("version = 2\n")
        self.stub = self.root / ("stub.cmd" if os.name == "nt" else "sotto-stub")
        if os.name == "nt":
            self.stub.write_text("@echo off\r\n\"" + sys.executable + "\" -I \"" + str(self.root / "stub.py") + "\" %*\r\n")
        else:
            self.stub.write_text("#!/bin/sh\nexec \"" + sys.executable + "\" -I \"" + str(self.root / "stub.py") + "\" \"$@\"\n")
        (self.root / "stub.py").write_text(STUB)
        if os.name != "nt":
            self.stub.chmod(0o755)
        self.policy = self.root / "trusted" / "baseline.toml"
        self.policy.parent.mkdir()
        self.policy.write_text("version = 1\n")
        self.output = self.root / "github-output"
        self.summary = self.root / "github-summary"
        self.log = self.root / "stub-log"

    def run_checker(self, **overrides: str) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ)
        env.update(
            {
                "SOTTO_BINARY_PATH": str(self.stub),
                "SOTTO_TASK_WORKING_DIRECTORY": ".",
                "SOTTO_TASK_MODE": "validate",
                "SOTTO_TASK_POLICY_FILE": "",
                "SOTTO_CHECKOUT_ROOT": str(self.checkout),
                "GITHUB_OUTPUT": str(self.output),
                "GITHUB_STEP_SUMMARY": str(self.summary),
                "STUB_LOG": str(self.log),
                "SOTTO_TOKEN": "token-that-must-not-reach-the-stub",
            }
        )
        env.update(overrides)
        return subprocess.run(
            [sys.executable, "-I", str(CHECKER)],
            env=env,
            text=True,
            capture_output=True,
            timeout=60,
        )

    def outputs(self) -> str:
        return self.output.read_text() if self.output.exists() else ""

    def summary_text(self) -> str:
        return self.summary.read_text() if self.summary.exists() else ""

    def assert_no_canary(self, result: subprocess.CompletedProcess[str]) -> None:
        for text in (result.stdout, result.stderr, self.outputs(), self.summary_text()):
            self.assertNotIn(CANARY_TASK, text)
            self.assertNotIn(CANARY_DESCRIPTION, text)
            self.assertNotIn(CANARY_SECRET, text)

    def assert_failed_without_counts(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("task-count=", self.outputs())
        self.assert_no_canary(result)


class ValidateModeTests(CheckerCase):
    def test_valid_fixture_passes_with_agreed_counts(self) -> None:
        result = self.run_checker()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("task-count=1", self.outputs())
        self.assertNotIn("violation-count=", self.outputs())
        self.assertIn("1 task(s) validated.", self.summary_text())
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertTrue(all(not call["token_present"] for call in calls))
        self.assert_no_canary(result)

    def test_plural_validation_line_is_accepted(self) -> None:
        two = json.dumps(
            [
                {"name": "one", "description": "d", "environments": ["dev"]},
                {"name": "two", "description": "d", "environments": ["dev"]},
            ]
        )
        result = self.run_checker(STUB_VALIDATE_LINE="valid: 2 tasks", STUB_LIST_JSON=two)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("task-count=2", self.outputs())

    def test_validation_failure_fails_closed(self) -> None:
        result = self.run_checker(STUB_MODE="validate-fail")
        self.assert_failed_without_counts(result)

    def test_count_mismatch_fails_closed(self) -> None:
        result = self.run_checker(STUB_VALIDATE_LINE="valid: 2 tasks")
        self.assert_failed_without_counts(result)

    def test_malformed_list_report_fails_closed(self) -> None:
        result = self.run_checker(STUB_LIST_JSON="not json")
        self.assert_failed_without_counts(result)

    def test_empty_list_report_fails_closed(self) -> None:
        result = self.run_checker(STUB_LIST_JSON="[]", STUB_VALIDATE_LINE="valid: 0 tasks")
        self.assert_failed_without_counts(result)

    def test_duplicate_task_names_fail_closed(self) -> None:
        duplicate = json.dumps(
            [
                {"name": "same", "description": "d", "environments": []},
                {"name": "same", "description": "d", "environments": []},
            ]
        )
        result = self.run_checker(STUB_VALIDATE_LINE="valid: 2 tasks", STUB_LIST_JSON=duplicate)
        self.assert_failed_without_counts(result)

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_symlinked_project_file_fails_closed(self) -> None:
        target = self.root / "elsewhere.toml"
        target.write_text("project = \"elsewhere\"\n")
        (self.checkout / "sotto.toml").unlink()
        (self.checkout / "sotto.toml").symlink_to(target)
        self.assert_failed_without_counts(self.run_checker())

    @unittest.skipIf(os.name == "nt", "nested fixture still applies but cwd proof is stronger on Unix")
    def test_empty_nested_directory_does_not_select_parent(self) -> None:
        nested = self.checkout / "empty" / "child"
        nested.mkdir(parents=True)
        result = self.run_checker(SOTTO_TASK_WORKING_DIRECTORY="empty/child")
        self.assert_failed_without_counts(result)

    def test_working_directory_escaping_checkout_fails_closed(self) -> None:
        result = self.run_checker(SOTTO_TASK_WORKING_DIRECTORY="../outside")
        self.assert_failed_without_counts(result)

    def test_path_with_spaces_passes(self) -> None:
        spaced = self.root / "project with spaces"
        spaced.mkdir()
        (spaced / "sotto.toml").write_text("project = \"spaced\"\n")
        (spaced / "sotto.tasks.toml").write_text("version = 2\n")
        checkout = self.root / "checkout with spaces"
        checkout.mkdir()
        result = self.run_checker(
            SOTTO_TASK_WORKING_DIRECTORY=str(spaced),
            SOTTO_CHECKOUT_ROOT=str(checkout),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(Path(calls[1]["cwd"]), spaced.resolve())

    def test_policy_file_rejected_in_validate_mode(self) -> None:
        result = self.run_checker(SOTTO_TASK_POLICY_FILE=str(self.policy))
        self.assert_failed_without_counts(result)

    def test_unknown_mode_fails_closed(self) -> None:
        result = self.run_checker(SOTTO_TASK_MODE="check")
        self.assert_failed_without_counts(result)


class VersionTests(CheckerCase):
    def test_older_version_fails_closed(self) -> None:
        result = self.run_checker(STUB_VERSION="sotto 0.14.9")
        self.assert_failed_without_counts(result)

    def test_newer_qualified_version_passes(self) -> None:
        result = self.run_checker(STUB_VERSION="sotto 1.2.3")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_partial_version_fails_closed(self) -> None:
        result = self.run_checker(STUB_VERSION="sotto 0.15")
        self.assert_failed_without_counts(result)

    def test_prerelease_version_fails_closed(self) -> None:
        result = self.run_checker(STUB_VERSION="sotto 0.16.0-rc.1")
        self.assert_failed_without_counts(result)

    def test_two_line_version_output_fails_closed(self) -> None:
        result = self.run_checker(STUB_VERSION="sotto 0.15.0\nextra line")
        self.assert_failed_without_counts(result)

    def test_version_command_failure_fails_closed(self) -> None:
        result = self.run_checker(STUB_VERSION_EXIT="1")
        self.assert_failed_without_counts(result)


class PolicyModeTests(CheckerCase):
    def policy_env(self, **extra: str) -> dict[str, str]:
        env = {"SOTTO_TASK_MODE": "policy", "SOTTO_TASK_POLICY_FILE": str(self.policy)}
        env.update(extra)
        return env

    def test_passing_policy_writes_both_counts(self) -> None:
        result = self.run_checker(**self.policy_env())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("task-count=1", self.outputs())
        self.assertIn("violation-count=0", self.outputs())
        self.assert_no_canary(result)

    def test_violations_fail_with_count_and_rules_only(self) -> None:
        report = json.dumps(
            {
                "version": 1,
                "passed": False,
                "violations": [
                    {"task": CANARY_TASK, "rule": "allowed_secrets"},
                    {"task": CANARY_TASK, "rule": "max_timeout_seconds"},
                    {"task": "other-canary", "rule": "allowed_secrets"},
                ],
            }
        )
        result = self.run_checker(**self.policy_env(STUB_POLICY_JSON=report, STUB_POLICY_EXIT="1"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("violation-count=3", self.outputs())
        self.assertNotIn("task-count=", self.outputs())
        summary = self.summary_text()
        self.assertIn("allowed_secrets", summary)
        self.assertIn("max_timeout_seconds", summary)
        self.assert_no_canary(result)
        self.assertNotIn("other-canary", summary)

    def test_missing_policy_file_fails_without_fallback(self) -> None:
        result = self.run_checker(
            SOTTO_TASK_MODE="policy",
            SOTTO_TASK_POLICY_FILE=str(self.root / "absent.toml"),
        )
        self.assert_failed_without_counts(result)

    def test_missing_policy_input_fails_without_fallback(self) -> None:
        result = self.run_checker(SOTTO_TASK_MODE="policy", SOTTO_TASK_POLICY_FILE="")
        self.assert_failed_without_counts(result)

    def test_relative_policy_path_fails_closed(self) -> None:
        result = self.run_checker(**self.policy_env(SOTTO_TASK_POLICY_FILE="baseline.toml"))
        self.assert_failed_without_counts(result)

    def test_policy_inside_checkout_fails_closed(self) -> None:
        inside = self.checkout / "sotto.policy.toml"
        inside.write_text("version = 1\n")
        result = self.run_checker(**self.policy_env(SOTTO_TASK_POLICY_FILE=str(inside)))
        self.assert_failed_without_counts(result)

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_symlinked_policy_fails_closed(self) -> None:
        link = self.root / "linked.toml"
        link.symlink_to(self.policy)
        result = self.run_checker(**self.policy_env(SOTTO_TASK_POLICY_FILE=str(link)))
        self.assert_failed_without_counts(result)

    def test_passed_report_with_zero_exit_but_violations_fails_closed(self) -> None:
        report = json.dumps(
            {"version": 1, "passed": True, "violations": [{"task": CANARY_TASK, "rule": "allowed_secrets"}]}
        )
        result = self.run_checker(**self.policy_env(STUB_POLICY_JSON=report, STUB_POLICY_EXIT="0"))
        self.assert_failed_without_counts(result)

    def test_zero_exit_with_failed_report_fails_closed(self) -> None:
        report = json.dumps(
            {"version": 1, "passed": False, "violations": [{"task": CANARY_TASK, "rule": "allowed_secrets"}]}
        )
        result = self.run_checker(**self.policy_env(STUB_POLICY_JSON=report, STUB_POLICY_EXIT="0"))
        self.assert_failed_without_counts(result)

    def test_failure_exit_with_passing_report_fails_closed(self) -> None:
        result = self.run_checker(**self.policy_env(STUB_POLICY_EXIT="1"))
        self.assert_failed_without_counts(result)

    def test_failure_exit_with_empty_violations_fails_closed(self) -> None:
        report = json.dumps({"version": 1, "passed": False, "violations": []})
        result = self.run_checker(**self.policy_env(STUB_POLICY_JSON=report, STUB_POLICY_EXIT="1"))
        self.assert_failed_without_counts(result)

    def test_malformed_policy_report_fails_closed(self) -> None:
        result = self.run_checker(**self.policy_env(STUB_POLICY_JSON="not json", STUB_POLICY_EXIT="1"))
        self.assert_failed_without_counts(result)

    def test_unknown_rule_fails_closed(self) -> None:
        report = json.dumps(
            {"version": 1, "passed": False, "violations": [{"task": CANARY_TASK, "rule": "made_up_rule"}]}
        )
        result = self.run_checker(**self.policy_env(STUB_POLICY_JSON=report, STUB_POLICY_EXIT="1"))
        self.assert_failed_without_counts(result)

    def test_policy_runs_before_validation_commands(self) -> None:
        # A relaxed in-tree policy must not hide trusted violations, so the
        # policy command has to be the first declaration command issued. This
        # ordering is what the strict and malformed local-policy probes showed
        # the wrapper needs.
        report = json.dumps(
            {"version": 1, "passed": False, "violations": [{"task": CANARY_TASK, "rule": "allowed_environments"}]}
        )
        self.run_checker(**self.policy_env(STUB_POLICY_JSON=report, STUB_POLICY_EXIT="1"))
        calls = [json.loads(line)["args"] for line in self.log.read_text().splitlines()]
        declaration_calls = [call for call in calls if call[:1] == ["task"]]
        self.assertEqual(declaration_calls[0][:2], ["task", "policy"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
