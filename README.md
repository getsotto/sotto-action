# Sotto Setup

Installs the [Sotto](https://github.com/getsotto/sotto) CLI - end-to-end encrypted secret sync
for developer teams - and puts it on `PATH`.

> [!WARNING]
> Sotto is pre-1.0 and has not had a third-party cryptographic audit. It works end to end, but
> should not yet be trusted with critical production secrets. See
> [SECURITY.md](https://github.com/getsotto/sotto/blob/main/SECURITY.md).

This action **only installs the binary**. It does not decrypt, export, or otherwise touch secret
values. Secret use stays entirely under your workflow's control via `sotto run --` or
`sotto export`, using a machine token from `sotto token create` (see
[the Sotto README](https://github.com/getsotto/sotto#github-actions)).

## Quick start

### Check installation on pull requests

This workflow uses [Sotto Setup v1.1.0](https://github.com/getsotto/sotto-action/releases/tag/v1.1.0)
to install the CLI and print its version. It needs no Sotto credentials, so it also works for fork and
Dependabot pull requests where GitHub normally withholds repository secrets.

```yaml
name: Check Sotto
on: pull_request
permissions:
  contents: read

jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: getsotto/sotto-action@v1.1.0 # Sotto Setup v1.1.0
        with:
          sotto-version: v0.15.0
      - run: sotto --version
```

Set `sotto-version` to an exact published CLI release. New releases never change the
version your workflow installs.

### Run tests on a trusted push

For an npm project with a lockfile, save this second workflow separately. Protect
`main` and review the workflow, test code and dependencies before merging. The test
process can read the credentials it receives.

1. Set the repository variable `SOTTO_SERVER` to `https://getsotto.co.uk` for Sotto
   Cloud or to the trusted HTTPS URL of your self-hosted server. Use HTTPS from the
   first request because the CLI sends a bearer credential. Machine mode has no
   default server on a fresh runner.
2. In your local Sotto project, run `sotto --env staging token create --name github-ci`
   for the environment you want to test. Replace `staging` with its name.
3. Save the credential shown once as the repository secret `SOTTO_TOKEN`. Each
   machine token grants access to one environment. Pass it only to the step that needs it.

```yaml
name: Integration tests
on:
  push:
    branches: [main]
permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0
        with:
          persist-credentials: false
      - run: npm ci
      - uses: getsotto/sotto-action@v1.1.0 # Sotto Setup v1.1.0
        with:
          sotto-version: v0.15.0
      - name: Run tests with Sotto
        shell: bash
        env:
          SOTTO_SERVER: ${{ vars.SOTTO_SERVER }}
          SOTTO_TOKEN: ${{ secrets.SOTTO_TOKEN }}
        run: |
          : "${SOTTO_SERVER:?Set the SOTTO_SERVER repository variable}"
          : "${SOTTO_TOKEN:?Set the SOTTO_TOKEN repository secret}"
          if [[ "$SOTTO_SERVER" != https://?* ]]; then
            echo "Set SOTTO_SERVER to a trusted HTTPS URL" >&2
            exit 1
          fi
          sotto run -- npm test
```

New tokens expire after 90 days by default. When the CLI warns that expiry is near,
create a replacement, update the GitHub secret, verify the next trusted run and
revoke the old token by ID. See [machine tokens and CI](https://github.com/getsotto/sotto#machine-tokens-and-ci).

## Inputs and outputs

### Inputs

| Input | Required | Description |
| --- | --- | --- |
| `sotto-version` | Yes | Exact CLI release in `vX.Y.Z` form. Floating, partial, and prerelease values are rejected. |

### Outputs

Give the step an `id` to use the resolved installation details in later steps:

```yaml
- uses: getsotto/sotto-action@v1.1.0 # Sotto Setup v1.1.0
  id: sotto
  with:
    sotto-version: v0.15.0

- run: echo "installed ${{ steps.sotto.outputs.version }} for ${{ steps.sotto.outputs.target }}"
```

| Output | Description | macOS example | Windows example |
| --- | --- | --- | --- |
| `version` | Selected release tag | `v0.15.0` | `v0.15.0` |
| `target` | Resolved release target | `aarch64-apple-darwin` | `x86_64-pc-windows-msvc` |
| `binary-path` | Absolute installed binary path | `/Users/runner/work/_temp/sotto-bin/sotto` | `D:\a\_temp\sotto-bin\sotto.exe` |

### Invoking the binary directly

If you need to invoke the installed binary by its absolute path (for example, when testing a specific installation or when PATH is not available), use the `binary-path` output through an environment variable:

```yaml
- uses: getsotto/sotto-action@v1.1.0 # Sotto Setup v1.1.0
  id: sotto
  with:
    sotto-version: v0.15.0

- name: Verify installed binary (Bash)
  shell: bash
  run: |
    "$SOTTO_BINARY_PATH" --version
  env:
    SOTTO_BINARY_PATH: ${{ steps.sotto.outputs.binary-path }}

- name: Verify installed binary (PowerShell)
  shell: pwsh
  run: |
    & $env:SOTTO_BINARY_PATH --version
  env:
    SOTTO_BINARY_PATH: ${{ steps.sotto.outputs.binary-path }}
```

Ordinary consumers can continue using `sotto` through PATH in subsequent steps, as the action adds the binary to PATH automatically. The `binary-path` output is primarily useful for testing, debugging, or when you need precise control over which binary is invoked.

## Pinning the action

Choose the action ref independently of the CLI version.

- `@v1` is a mutable major tag that tracks compatible releases.
- `@v1.1.0` selects the published Sotto Setup v1.1.0 release.
- A reviewed full commit SHA pins the exact code even if a tag moves.

To pin the commit behind v1.1.0, use the following step.

```yaml
- uses: getsotto/sotto-action@e54f962ac722614a38ccf4c2e84bdc14d0c8d8dd # v1.1.0
  with:
    sotto-version: v0.15.0
```

## Security model

Sotto Setup v1.1.0 fails closed during installation.

- It rejects missing, floating, partial, or prerelease CLI versions before downloading anything.
- It downloads the selected archive, its checksum manifest, and their Sigstore bundles.
- Signature verification is mandatory. A missing or invalid bundle fails the job rather than falling
  back to a checksum-only install.
- It verifies the bundles against Sotto's tagged release workflow, then verifies the archive checksum
  and the installed binary's reported version.
- It installs cosign from a pinned action commit, rather than trusting a floating installer ref.
- It never reads, decrypts, exports, or logs secret values. Only later workflow steps use
  `SOTTO_SERVER` and `SOTTO_TOKEN`.

The action supports x86_64 and ARM64 Linux, x86_64 and ARM64 macOS, and x86_64 Windows. See
[SECURITY.md](https://github.com/getsotto/sotto/blob/main/SECURITY.md) for Sotto's release and
verification model.

## Troubleshooting

### Installation succeeds but the test step fails

Check that `SOTTO_SERVER` is set even for Cloud and that the trusted job has access to
`SOTTO_TOKEN`. If the server rejects the token, check its expiry and revocation status.
For pull requests that lack repository secrets, use the [installation check](#check-installation-on-pull-requests).
Never print the token to diagnose a failure.

### `sotto-version must be an exact release such as v0.4.0`

The version in this error illustrates the required `vX.Y.Z` format. Passing the format check does not confirm that the release exists.

Check the [Sotto releases](https://github.com/getsotto/sotto/releases) page and use an exact release tag.

### `release asset not found: $1` / `release asset not found: $Uri`

The requested release or the required asset for the runner's operating system and architecture could not be found.

Check that the requested CLI release exists and that it provides an asset for the runner target.

### `download failed: $1` / `download failed: $Uri`

The installer could not download the requested file.

Inspect the failed URL in the runner logs and check the runner's network connectivity, proxy, or firewall configuration. This is different from a missing release asset.

### `Sigstore verification failed for $file` / `Sigstore verification failed for $Asset` / `Sigstore verification failed for SHA256SUMS`

The downloaded file or checksum manifest could not be successfully verified using Sigstore.

Inspect the failed verification step and its logs. If the failure persists, report the action ref, Sotto CLI version, runner, and relevant logs. Do not disable verification.

### `checksum verification failed for $asset` / `checksum verification failed for $Asset`

The downloaded file's SHA-256 checksum does not match the expected checksum in `SHA256SUMS`.

Inspect the checksum verification step and its logs. If the failure persists, report the action ref, Sotto CLI version, runner, and relevant logs.

### `no prebuilt Sotto binary for $os/$arch` / `no prebuilt Sotto binary for Windows/$Architecture`

No prebuilt Sotto binary is available for the runner's operating system and architecture. On Windows, the error includes the architecture.

Check the [Security model](#security-model) for supported platforms and confirm that the runner's operating system and architecture are supported.

When reporting a persistent installation problem, include the relevant error message and logs, but remove tokens, secrets, and other sensitive information before sharing them.

For unresolved problems, open an issue in the [Sotto Action repository](https://github.com/getsotto/sotto-action/issues).

## Examples

### Linux, macOS, and Windows matrix

```yaml
name: Sotto smoke test

on: [push, pull_request]

jobs:
  smoke:
    strategy:
      fail-fast: false
      matrix:
        os: [ubuntu-latest, macos-latest, windows-latest]
    runs-on: ${{ matrix.os }}
    steps:
      - uses: getsotto/sotto-action@v1.1.0 # Sotto Setup v1.1.0
        with:
          sotto-version: v0.15.0
      - run: sotto --version
```

### Windows PowerShell

```yaml
name: Check Sotto on Windows
on: pull_request
permissions:
  contents: read

jobs:
  windows:
    runs-on: windows-latest
    steps:
      - uses: getsotto/sotto-action@v1.1.0 # Sotto Setup v1.1.0
        with:
          sotto-version: v0.15.0
      - shell: pwsh
        run: sotto --version
```

### Reusable workflow

To reuse the [trusted test job](#run-tests-on-a-trusted-push), save that workflow as
`.github/workflows/sotto.yml`. Replace its entire `on` block with the following declaration
and keep the permissions and job unchanged.

```yaml
on:
  workflow_call:
    secrets:
      SOTTO_TOKEN:
        required: true
```

Call it from another workflow in the same repository on a protected branch.
The called job reads the repository variable `SOTTO_SERVER` and receives only the
Sotto secret declared above.

```yaml
name: Run integration tests
on:
  push:
    branches: [main]
permissions:
  contents: read

jobs:
  ci:
    uses: ./.github/workflows/sotto.yml
    secrets:
      SOTTO_TOKEN: ${{ secrets.SOTTO_TOKEN }}
```

## Versioning

This action is tagged independently of the `sotto` CLI's own version (`v0.1.0`, `v0.2.0`, ...).
The action ref and `sotto-version: v0.15.0` are two unrelated version numbers. The moving major
tag is updated only after the exact action release has passed the full test matrix and been
published by the release workflow. Manually pushing tags bypasses the workflow and is not a
supported release path. Maintainers should follow [RELEASING.md](RELEASING.md).

## Licence

Licensed under the [Apache License, Version 2.0](LICENSE).
