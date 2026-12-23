"""Gate deployment on a complete machine check without publishing the CLI report."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit


def missing_count(status, data):
    # Reject duplicate keys before the decoder can silently pick the last report.
    pairs = json.loads(data.decode("utf-8"), object_pairs_hook=tuple)
    if not isinstance(pairs, tuple) or len(pairs) != 1 or pairs[0][0] != "missing":
        raise ValueError
    names = pairs[0][1]
    if not isinstance(names, list) or not all(isinstance(n, str) and n.strip() for n in names):
        raise ValueError
    if len(set(names)) != len(names) or status != int(bool(names)):
        raise ValueError
    return len(names)


def main():
    try:
        binary = Path(os.environ["SOTTO_BINARY_PATH"])
        root = Path(os.environ["GITHUB_WORKSPACE"]).resolve(strict=True)
        relative = Path(os.environ["SOTTO_TEMPLATE"])
        if not binary.is_absolute() or not binary.is_file() or relative.anchor:
            raise ValueError
        if os.name == "nt" and binary.suffix.lower() != ".exe":
            raise ValueError
        template = (root / relative).resolve(strict=True)
        template.relative_to(root)
        if not template.is_file():
            raise ValueError
        token = os.environ["SOTTO_TOKEN"]
        server = os.environ["SOTTO_SERVER"].strip()
        # Match the entire fixture authority to exclude userinfo and lookalike hosts.
        loopback = re.fullmatch(r"http://127[.]0[.]0[.]1:[0-9]{1,5}/?", server)
        url = urlsplit(server)
        if not token.strip() or not url.hostname or (url.scheme != "https" and not loopback):
            raise ValueError
        output = os.environ["GITHUB_OUTPUT"]
    except (KeyError, OSError, RuntimeError, ValueError):
        print("Invalid binary, template or machine configuration.", file=sys.stderr)
        return 1

    # Do not pass runner command files or unrelated credentials to either process.
    env = {k: os.environ[k] for k in (
        "PATH", "HOME", "SYSTEMROOT", "USERPROFILE", "TEMP", "TMP", "TMPDIR",
        "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR",
    ) if k in os.environ}

    if loopback:
        env["NO_PROXY"] = "127.0.0.1"

    def run(*args):
        return subprocess.run(
            [str(binary), *args], env=env.copy(), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=90, check=False,
        )

    try:
        version = run("--version")
        if version.returncode or version.stdout.splitlines() != [b"sotto 0.16.0"]:
            print("Sotto Check requires CLI v0.16.0.", file=sys.stderr)
            return 1
        env.update(SOTTO_TOKEN=token, SOTTO_SERVER=server)
        result = run("check", "--machine", str(template), "--json")
        count = missing_count(result.returncode, result.stdout)
        with open(output, "a", encoding="utf-8") as stream:
            stream.write(f"missing-count={count}\n")
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        print("Sotto could not complete the machine check.", file=sys.stderr)
        return 1
    if count:
        print(f"Missing required configuration names: {count}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
