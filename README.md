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

Install [Sotto Setup v1.1.0](https://github.com/getsotto/sotto-action/releases/tag/v1.1.0) in your workflow:

```yaml
name: CI

on:
  push:
  pull_request:

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0
      - name: Install Sotto
        uses: getsotto/sotto-action@v1.1.0 # Sotto Setup v1.1.0
        with:
          sotto-version: v0.4.0

      - name: Run tests with Sotto
        run: sotto run -- npm test
        env:
          SOTTO_SERVER: ${{ vars.SOTTO_SERVER }}
          SOTTO_TOKEN: ${{ secrets.SOTTO_TOKEN }}
```

Set the repository variable `SOTTO_SERVER` for a self-hosted Sotto server. Leave it unset to use
the hosted instance. `sotto-version` is **required** and must be an exact release, so a new Sotto
release can never silently change your CI's behaviour.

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
    sotto-version: v0.4.0

- run: echo "installed ${{ steps.sotto.outputs.version }} for ${{ steps.sotto.outputs.target }}"
```

| Output | Description | macOS example | Windows example |
| --- | --- | --- | --- |
| `version` | Selected release tag | `v0.4.0` | `v0.4.0` |
| `target` | Resolved release target | `aarch64-apple-darwin` | `x86_64-pc-windows-msvc` |
| `binary-path` | Absolute installed binary path | `/Users/runner/work/_temp/sotto-bin/sotto` | `D:\a\_temp\sotto-bin\sotto.exe` |

### Invoking the binary directly

If you need to invoke the installed binary by its absolute path (for example, when testing a specific installation or when PATH is not available), use the `binary-path` output through an environment variable:

```yaml
- uses: getsotto/sotto-action@v1.1.0 # Sotto Setup v1.1.0
  id: sotto
  with:
    sotto-version: v0.4.0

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
    sotto-version: v0.4.0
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

If installation fails, check the error message below for the likely cause and the next steps.

### `sotto-version must be an exact release such as v0.4.0`

The CLI version must be an exact release in `vX.Y.Z` format, such as `v0.4.0`. Passing the format check does not confirm that the release exists.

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
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0
      - uses: getsotto/sotto-action@v1.1.0 # Sotto Setup v1.1.0
        with:
          sotto-version: v0.4.0
      - run: sotto --version
```

### Windows PowerShell

```yaml
jobs:
  windows:
    runs-on: windows-latest
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0
      - uses: getsotto/sotto-action@v1.1.0 # Sotto Setup v1.1.0
        with:
          sotto-version: v0.4.0
      - name: Run a command with Sotto
        shell: pwsh
        run: sotto run -- powershell -NoProfile -Command "Write-Output 'Sotto is ready'"
        env:
          SOTTO_SERVER: ${{ vars.SOTTO_SERVER }}
          SOTTO_TOKEN: ${{ secrets.SOTTO_TOKEN }}
```

### Reusable workflow

Define the installation once and call it from other workflows:

```yaml
# .github/workflows/sotto.yml
name: Sotto

on:
  workflow_call:
    inputs:
      sotto-version:
        required: true
        type: string
    secrets:
      SOTTO_TOKEN:
        required: true

jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0
      - uses: getsotto/sotto-action@v1.1.0 # Sotto Setup v1.1.0
        with:
          sotto-version: ${{ inputs.sotto-version }}
      - run: sotto run -- npm test
        env:
          SOTTO_SERVER: ${{ vars.SOTTO_SERVER }}
          SOTTO_TOKEN: ${{ secrets.SOTTO_TOKEN }}
```

Call it from a workflow in the same repository and pass only the secret the callee declares:

```yaml
jobs:
  ci:
    uses: ./.github/workflows/sotto.yml
    with:
      sotto-version: v0.4.0
    secrets:
      SOTTO_TOKEN: ${{ secrets.SOTTO_TOKEN }}
```

## Versioning

This action is tagged independently of the `sotto` CLI's own version (`v0.1.0`, `v0.2.0`, ...).
The action ref and `sotto-version: v0.4.0` are two unrelated version numbers. The moving major
tag is updated only after the exact action release has passed the full test matrix and been
published by the release workflow. Manually pushing tags bypasses the workflow and is not a
supported release path. Maintainers should follow [RELEASING.md](RELEASING.md).

## Licence

Licensed under the [Apache License, Version 2.0](LICENSE).
