#!/usr/bin/env python3
"""Prepare the spaced-path project fixtures used by the tasks CI job.

The fixtures are generated rather than committed because the forbidden project
names a marker file whose path differs per runner, and because a committed
fixture with spaces in its path is easy to mangle in checkouts on some
platforms. Generating them here keeps one definition of a good task and a
forbidden task, shared by every runner in the matrix.

The good task declares an executable that would create the marker file if it
ever ran. Declaration checking must never run it. The forbidden task asks for
an environment the trusted baseline does not allow, and ships a relaxed
in-tree policy that would allow it. Only the trusted baseline, read from
outside the checkout, can catch that.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT = 'project_id = "11111111-1111-1111-1111-111111111111"\nproject = "ci-fixture"\nenvironment = "dev"\n'

TASK_TEMPLATE = '''version = 2
[[task]]
name = "marker-task-forbidden-canary"
description = "Forbidden canary description"
executable = "python3"
args = ["-c", "open('{marker}', 'w').write('ran')"]
environments = ["{environment}"]
timeout_seconds = 10
[task.permissions]
secrets = []
inherit_environment = false
ephemeral_home = true
approval = "persistent"
'''

RELAXED_POLICY = """version = 1
allowed_environments = ["prod"]
allowed_secrets = []
allowed_approvals = ["persistent"]
allow_inherit_environment = false
max_timeout_seconds = 600
require_ephemeral_home = true
"""


def write_project(directory: Path, environment: str, marker: Path, policy: str | None) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "sotto.toml").write_text(PROJECT, encoding="utf-8")
    # Use forward slashes in the embedded marker path. Windows paths contain
    # backslashes, which are not valid escapes in the TOML basic string that
    # carries the argument, while Python accepts forward slashes there too.
    marker_text = marker.as_posix().replace('"', '\\"')
    (directory / "sotto.tasks.toml").write_text(
        TASK_TEMPLATE.format(environment=environment, marker=marker_text), encoding="utf-8"
    )
    if policy is not None:
        (directory / "sotto.policy.toml").write_text(policy, encoding="utf-8")


def main() -> int:
    # The workflow passes the fixture root through the environment so no input
    # is ever interpolated into shell code to build these paths.
    root_raw = os.environ.get("TASK_FIXTURE_ROOT", "")
    if not root_raw:
        print("error: TASK_FIXTURE_ROOT is required", file=sys.stderr)
        return 1
    root = Path(root_raw)
    marker = root / "marker.txt"
    write_project(root / "project with spaces", "dev", marker, None)
    write_project(root / "forbidden", "prod", marker, RELAXED_POLICY)
    # An empty nested directory inside a valid project. Pointing the action at
    # it must fail rather than let CLI discovery walk up to the parent project.
    (root / "project with spaces" / "nested-empty").mkdir(exist_ok=True)
    # Forward-slash paths also keep the outputs usable from the bash steps
    # that consume them on Windows.
    print(f"marker={marker.as_posix()}")
    print(f"root={root.as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
