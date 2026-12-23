"""Compare repository pins with GitHub's latest published Sotto CLI release."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ".github/workflows/test.yml"
RELEASES = "https://github.com/getsotto/sotto/releases"
VERSION = r"v[0-9]+\.[0-9]+\.[0-9]+"
TARGETS = (
    "aarch64-apple-darwin",
    "x86_64-apple-darwin",
    "aarch64-unknown-linux-gnu",
    "x86_64-unknown-linux-gnu",
    "x86_64-pc-windows-msvc",
)


def latest_release():
    try:
        response = subprocess.run(
            ["gh", "api", "repos/getsotto/sotto/releases/latest"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=30,
        )
        return json.loads(response.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def required_assets(tag):
    yield "SHA256SUMS"
    for target in TARGETS:
        suffix = "zip" if target.endswith("-msvc") else "tar.gz"
        yield f"sotto-{tag}-{target}.{suffix}"


def check_pins(text, path, key, tag):
    """Check the shared workflow env or README input lines, ignoring version history."""
    pins = []
    in_env = False
    for number, line in enumerate(text.splitlines(), 1):
        if line and not line[0].isspace() and not line.startswith("#"):
            in_env = bool(re.fullmatch(r"""(['"]?)env\1\s*:(?:\s+#.*)?\s*""", line))
        if path == WORKFLOW and not in_env:
            continue
        match = re.fullmatch(rf"""\s*(['"]?){key}\1\s*:\s*(.*)""", line)
        if match:
            pins.append((number, match[2].strip()))

    if not pins or (path == WORKFLOW and len(pins) != 1):
        return [f"- `{path}` — check the `{key}` declaration."]
    literal = re.compile(rf"""(['"]?)({VERSION})\1""")
    problems = []
    for number, value in pins:
        # Only reproduce stable version literals in the Markdown summary.
        match = literal.fullmatch(re.split(r"\s+#", value, maxsplit=1)[0])
        current = match[2] if match else None
        if current != tag:
            found = f"`{current}`" if current else "an unrecognised pin"
            problems.append(f"- `{path}:{number}` — `{key}` has {found}, expected `{tag}`.")
    return problems


def evaluate(release, workflow, readme):
    if not isinstance(release, dict):
        return 2, f"Release evidence unavailable. Check [GitHub Releases]({RELEASES}) and API access."
    tag = release.get("tag_name")
    if (release.get("draft") is not False or release.get("prerelease") is not False
            or not release.get("published_at") or not isinstance(tag, str)
            or not re.fullmatch(VERSION, tag)):
        return 2, f"No published stable CLI could be confirmed on [GitHub Releases]({RELEASES})."

    link = f"[{tag}]({RELEASES}/tag/{tag})"
    assets = release.get("assets")
    if not isinstance(assets, list):
        return 2, f"Asset evidence unavailable for {link}."
    uploaded = {
        asset["name"] for asset in assets
        if isinstance(asset, dict) and isinstance(asset.get("name"), str)
        and asset.get("state") == "uploaded" and type(asset.get("size")) is int
        and asset["size"] > 0
    }
    required = set(required_assets(tag))
    missing = (required | {f"{name}.sigstore.json" for name in required}) - uploaded
    if missing:
        files = "\n".join(f"- `{name}`" for name in sorted(missing))
        return 2, f"Incomplete release evidence for {link}. Missing or empty assets\n\n{files}"

    problems = check_pins(workflow, WORKFLOW, "SOTTO_TEST_VERSION", tag)
    problems.extend(check_pins(readme, "README.md", "sotto-version", tag))
    if problems:
        return 1, f"CLI pin drift against {link}. Review compatibility before updating.\n\n" + "\n".join(problems)
    return 0, f"All required assets are present and CLI pins match {link}. Installers verify signatures."


def main():
    status, message = evaluate(
        latest_release(), (ROOT / WORKFLOW).read_text(encoding="utf-8"),
        (ROOT / "README.md").read_text(encoding="utf-8"),
    )
    print(message)
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write(f"## Published CLI drift\n\n{message}\n")
    return status


if __name__ == "__main__":
    sys.exit(main())
