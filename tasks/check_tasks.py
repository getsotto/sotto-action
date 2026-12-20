#!/usr/bin/env python3
"""Validate Sotto task declarations, and optionally enforce a trusted policy.

This script is the whole engine behind the companion ``tasks`` action. It
splits into three jobs that must not be conflated. Reading the version proves
the binary we were handed is a supported release. Reading the directory proves
the project we are about to check is the one the caller selected, not a parent
the CLI walked up to. Running the CLI and checking its exit status against its
report proves the declaration itself is sound.

Two failure families look alike in a log and must stay apart. An operational
failure means the wrapper could not obtain a trustworthy answer, for example a
missing policy file or a report that contradicts its exit status. A policy
failure means the trusted policy was evaluated cleanly and the tasks broke it.
The first is reported as an error with no counts. The second is reported as a
failed check with a violation count and the recognised rule identifiers, and
those identifiers are all that ever reaches the summary. Task names,
descriptions, arguments, executables and raw reports stay out of every output,
because a pull request author controls all of them.

Inputs arrive through environment variables, never through generated shell, so
a path containing spaces or shell metacharacters is data throughout. The child
CLI is invoked with an argument array and the selected directory as its working
directory. Credentials are stripped from the child environment because these
commands read declarations only and must never need a vault, a token or an
installed task executable.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

MINIMUM_CLI_VERSION = (0, 15, 0)
VERSION_LINE = re.compile(r"^sotto (\d+)\.(\d+)\.(\d+)$")
VALID_LINE = re.compile(r"^valid: (\d+) tasks?$")

# The six rule identifiers a v0.15.0 policy report can contain. Anything else is
# a report this wrapper does not understand, which is an operational failure
# rather than a violation to summarise.
RECOGNISED_RULES = frozenset(
    {
        "allowed_environments",
        "allowed_secrets",
        "allowed_approvals",
        "allow_inherit_environment",
        "max_timeout_seconds",
        "require_ephemeral_home",
    }
)

# The declaration commands need no credentials. Removing them also proves the
# check cannot silently fall back to a runner's saved server or local vault.
STRIPPED_ENVIRONMENT = (
    "SOTTO_TOKEN",
    "SOTTO_SERVER",
    "SOTTO_PASSWORD",
    "SOTTO_SECRET_KEY",
)

PROJECT_FILES = ("sotto.toml", "sotto.tasks.toml")


class CheckError(Exception):
    """An operational failure. The message is safe to log and contains no data
    supplied by the pull request under test."""


def fail(message: str) -> None:
    raise CheckError(message)


def require_regular_file(path: Path, label: str) -> None:
    """Require a regular file that is not a symlink.

    ``lstat`` is deliberate. Following a symlink here would let a pull request
    point the wrapper at a parent project, or at a policy it controls, while
    the path in the log still names the selected directory.
    """
    try:
        mode = path.lstat().st_mode
    except OSError:
        fail(f"{label} was not found")
    if stat.S_ISLNK(mode):
        fail(f"{label} must not be a symlink")
    if not stat.S_ISREG(mode):
        fail(f"{label} must be a regular file")


def is_at_or_below(candidate: Path, root: Path) -> bool:
    try:
        candidate.relative_to(root)
    except ValueError:
        return False
    return True


def write_output(name: str, value: int) -> None:
    target = os.environ.get("GITHUB_OUTPUT", "")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(f"{name}={value}\n")


def append_summary(lines: list[str]) -> None:
    target = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")


def child_environment() -> dict[str, str]:
    environment = dict(os.environ)
    for name in STRIPPED_ENVIRONMENT:
        environment.pop(name, None)
    return environment


def run_cli(binary: Path, arguments: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            [str(binary), *arguments],
            cwd=str(cwd),
            env=child_environment(),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        fail("the Sotto CLI could not be executed")


def check_cli_version(binary: Path) -> None:
    result = run_cli(binary, ["--version"], binary.parent)
    if result.returncode != 0:
        fail("the Sotto CLI did not report a version")
    lines = result.stdout.splitlines()
    if len(lines) != 1:
        fail("the Sotto CLI version output was not recognised")
    match = VERSION_LINE.match(lines[0])
    if match is None:
        fail("the Sotto CLI version output was not recognised")
    version = tuple(int(part) for part in match.groups())
    if version < MINIMUM_CLI_VERSION:
        fail(
            "this action requires Sotto CLI v0.15.0 or a qualified newer stable version"
        )


def require_project_files(directory: Path) -> None:
    if not directory.is_dir():
        fail("the selected working directory does not exist")
    # The CLI walks upward from the working directory, so this direct check is
    # what stops an empty nested directory from validating its parent project.
    for name in PROJECT_FILES:
        require_regular_file(directory / name, f"required file {name}")


def parse_validate_count(stdout: str) -> int:
    lines = stdout.splitlines()
    if len(lines) != 1:
        fail("the task validation report was not recognised")
    match = VALID_LINE.match(lines[0])
    if match is None:
        fail("the task validation report was not recognised")
    return int(match.group(1))


def parse_task_list(stdout: str) -> int:
    try:
        report = json.loads(stdout)
    except ValueError:
        fail("the task list report was malformed")
    if not isinstance(report, list) or not report:
        fail("the task list report was malformed")
    names: list[str] = []
    for entry in report:
        if not isinstance(entry, dict):
            fail("the task list report was malformed")
        name = entry.get("name")
        description = entry.get("description")
        environments = entry.get("environments")
        if not isinstance(name, str) or not name:
            fail("the task list report was malformed")
        if not isinstance(description, str):
            fail("the task list report was malformed")
        if not isinstance(environments, list) or not all(
            isinstance(item, str) for item in environments
        ):
            fail("the task list report was malformed")
        names.append(name)
    if len(set(names)) != len(names):
        fail("the task list report was malformed")
    return len(names)


def validate_declarations(binary: Path, directory: Path) -> int:
    """Run both declaration commands and require them to agree.

    Neither command is trusted alone. Validation proves the declaration parses
    and satisfies the project policy loaded from the selected directory, while
    the list proves the same directory yields a readable task set. Writing the
    count only after both agree stops a partial answer becoming a green check.
    """
    validated = run_cli(binary, ["task", "validate"], directory)
    if validated.returncode != 0:
        fail("task validation failed")
    validated_count = parse_validate_count(validated.stdout)
    if validated_count < 1:
        fail("the task validation report was not recognised")

    listed = run_cli(binary, ["task", "ls", "--json"], directory)
    if listed.returncode != 0:
        fail("listing the declared tasks failed")
    listed_count = parse_task_list(listed.stdout)
    if listed_count != validated_count:
        fail("the task validation and task list counts disagree")
    return validated_count


def evaluate_policy(
    binary: Path, directory: Path, policy_file: Path
) -> tuple[bool, int, list[str]]:
    """Evaluate the trusted policy and check its status and report together.

    A violating report still exits non-zero, so the exit status alone cannot
    separate a policy failure from a broken CLI. The pair is accepted only in
    the two shapes the CLI can legitimately produce. Every other combination
    is an operational failure, because acting on a contradictory report would
    mean guessing which half to believe.
    """
    result = run_cli(
        binary,
        ["task", "policy", "--policy", str(policy_file), "--json"],
        directory,
    )
    try:
        report = json.loads(result.stdout)
    except ValueError:
        fail("the task policy report was malformed")
    if not isinstance(report, dict) or set(report) != {"version", "passed", "violations"}:
        fail("the task policy report was malformed")
    if report["version"] != 1 or not isinstance(report["passed"], bool):
        fail("the task policy report was malformed")
    violations = report["violations"]
    if not isinstance(violations, list):
        fail("the task policy report was malformed")
    rules: list[str] = []
    for entry in violations:
        if not isinstance(entry, dict) or set(entry) != {"task", "rule"}:
            fail("the task policy report was malformed")
        if not isinstance(entry["task"], str) or not entry["task"]:
            fail("the task policy report was malformed")
        if entry["rule"] not in RECOGNISED_RULES:
            fail("the task policy report contained an unrecognised rule")
        rules.append(entry["rule"])

    if result.returncode == 0:
        if report["passed"] is not True or violations:
            fail("the task policy status and report disagree")
        return True, 0, []
    if report["passed"] is not False or not violations:
        fail("the task policy status and report disagree")
    return False, len(violations), rules


def require_trusted_policy(policy_file: Path, protected_roots: list[Path]) -> Path:
    if not policy_file.is_absolute():
        fail("policy-file must be an absolute path in policy mode")
    require_regular_file(policy_file, "the trusted policy file")
    resolved = policy_file.resolve()
    # The protected roots are the trees a pull request controls. Rejecting a
    # policy under any of them stops the common failure where each checkout
    # lands under the same workspace root and the trusted copy would otherwise
    # count as "outside" only by accident of layout.
    for root in protected_roots:
        if is_at_or_below(resolved, root):
            fail("the trusted policy file must be outside the proposed checkout")
    return resolved


def main() -> int:
    try:
        binary_raw = os.environ.get("SOTTO_BINARY_PATH", "")
        if not binary_raw:
            fail("binary-path is required. Run the Sotto Setup action first")
        binary = Path(binary_raw)
        if not binary.is_absolute():
            fail("binary-path must be an absolute path")
        if not binary.is_file() or not os.access(binary, os.X_OK):
            fail("the Sotto binary named by binary-path was not found or is not executable")

        mode = os.environ.get("SOTTO_TASK_MODE", "")
        if mode not in ("validate", "policy"):
            fail("mode must be validate or policy")
        policy_raw = os.environ.get("SOTTO_TASK_POLICY_FILE", "")
        if mode == "policy" and not policy_raw:
            fail("policy-file is required in policy mode")
        if mode == "validate" and policy_raw:
            fail("policy-file must not be set in validate mode")

        checkout_raw = os.environ.get("SOTTO_CHECKOUT_ROOT", "")
        if not checkout_raw:
            fail("the checkout root is required")
        checkout_root = Path(checkout_raw).resolve()
        if not checkout_root.is_absolute():
            fail("the checkout root must be an absolute path")

        working_raw = os.environ.get("SOTTO_TASK_WORKING_DIRECTORY", "")
        if not working_raw:
            fail("working-directory is required")
        working = Path(working_raw)
        if working.is_absolute():
            directory = working.resolve()
        else:
            # A relative working-directory is named against the checkout root
            # by the workflow author. Resolving it here, rather than against
            # whatever directory the step happens to start in, keeps the same
            # meaning on every runner.
            directory = (checkout_root / working).resolve()
            if not is_at_or_below(directory, checkout_root):
                fail("working-directory must stay inside the checkout")

        check_cli_version(binary)
        require_project_files(directory)

        if mode == "policy":
            # SOTTO_CHECKOUT_ROOT is github.workspace. A workflow may check
            # out the proposed code into a subdirectory of that workspace and
            # copy the trusted policy to runner temporary storage elsewhere
            # under the same workspace, so the workspace alone is too broad a
            # boundary and the selected project directory is the tree the
            # pull request controls. When the project sits directly under the
            # workspace, the workspace boundary still applies. Either way a
            # policy inside the proposed project is rejected.
            if is_at_or_below(directory, checkout_root):
                protected_roots = [directory]
            else:
                protected_roots = [checkout_root, directory]
            policy_file = require_trusted_policy(Path(policy_raw), protected_roots)
            # The trusted policy runs first, before any command that loads the
            # project policy from the proposed checkout. A relaxed in-tree
            # policy then cannot weaken the result, and a strict or malformed
            # in-tree policy cannot mask the trusted violations behind an
            # operational error. There is no fallback to validation alone.
            passed, violation_count, rules = evaluate_policy(binary, directory, policy_file)
            if not passed:
                write_output("violation-count", violation_count)
                summary = [
                    "## Sotto task policy",
                    "",
                    f"{violation_count} violation(s) found.",
                    "",
                    "Rules breached:",
                ]
                summary.extend(f"- {rule}" for rule in sorted(set(rules)))
                append_summary(summary)
                print("error: the declared tasks violate the trusted policy", file=sys.stderr)
                return 1
            task_count = validate_declarations(binary, directory)
            write_output("task-count", task_count)
            write_output("violation-count", 0)
            append_summary(
                [
                    "## Sotto task policy",
                    "",
                    f"{task_count} task(s) checked, 0 violations.",
                ]
            )
            return 0

        task_count = validate_declarations(binary, directory)
        write_output("task-count", task_count)
        append_summary(
            [
                "## Sotto task validation",
                "",
                f"{task_count} task(s) validated.",
            ]
        )
        return 0
    except CheckError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
