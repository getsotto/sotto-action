# Releasing Sotto Setup

Action releases use exact `v1.x.y` tags that the release workflow treats as immutable. The moving
`v1` tag is a convenience pointer for users who want compatible updates without changing their
workflow. The initial bootstrap release used `v1` directly; `v1.1.0` is the first numbered release
and there is no `v1.0.0` tag.

## Cutting a release

1. Merge the release changes to `main` and wait for its test workflow to pass.
2. Run the `release` workflow from `main` with the exact action version, for example `v1.1.0`.
3. Wait for its reused test matrix and release job to finish.
4. Confirm both tags resolve to the validated commit and the exact release is latest:

   ```sh
   git fetch --tags origin
   test "$(git rev-parse v1^{commit})" = "$(git rev-parse v1.1.0^{commit})"
   gh release view v1.1.0
   ```

The workflow creates the exact annotated tag and GitHub Release first. It verifies that release
exists before force-moving `v1`, then updates the existing `v1` release notes to name the exact
release it tracks. All release runs share one concurrency queue. GitHub keeps one active and one
pending run, so a newer pending dispatch can replace an older pending dispatch; version ordering
and git ancestry are checked before any run moves `v1`.

Rerunning the same version is safe when its exact tag already points to the workflow commit. Never
move an exact release tag or move `v1` manually. If a published release needs a fix, merge the fix
and release a higher patch version.

## Updating the tested CLI

The CLI has its own release cycle. `SOTTO_TEST_VERSION` in
[the test workflow](.github/workflows/test.yml) selects the exact CLI used by the
positive matrix and its version assertions. Changing it leaves the Action tags and
existing consumers' pins untouched.

[Published CLI drift](.github/workflows/cli-drift.yml) runs on Mondays at 08:37 UTC
and on manual dispatch. Run `python3 -I scripts/check_cli_drift.py` locally with
an authenticated GitHub CLI to see the same report. Only offline fixtures run in
the normal test workflow.

1. If evidence is unavailable (exit 2), check GitHub API access and the published
   stable release. A tag alone is insufficient. Expect five archives covering
   Linux and macOS on x86_64 and ARM64, plus Windows x86_64, along with
   `SHA256SUMS` and a `.sigstore.json` bundle for each of those six files.
   Other assets are allowed. The check inspects metadata. The installers verify
   signatures and checksums.
2. If pins differ (exit 1), review the linked release and the listed files.
   Check companion compatibility before proposing changes to the matrix and
   README `sotto-version` examples. In particular, `check/` requires an exact CLI
   version. Qualify a new version and update its guard and tests before recommending
   it for deployments. The workflow never pushes changes or upgrades consumers.
3. Run the test workflow on the PR and check installation on every target, the
   version reported through both PATH and `binary-path`, and all output assertions.
   Confirm the companion tests pass before cutting an Action release with the new pin.
