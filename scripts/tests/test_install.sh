#!/usr/bin/env bash
# Runs the real POSIX installer offline and checks where it stops. Downloads, cosign and the
# platform are stubbed, so this covers how the installer reacts to a failed check. It says nothing
# about cosign's cryptography, which the live installation jobs exercise.
#
# Usage: test_install.sh [path to install.sh]
set -euo pipefail

installer="${1:-$(cd "$(dirname "$0")/.." && pwd)/install.sh}"
root="$(mktemp -d)"
trap 'rm -rf "$root"' EXIT

target="x86_64-unknown-linux-gnu"
stage="sotto-v1.2.3-$target"
asset="$stage.tar.gz"
real_tar="$(command -v tar)"

mkdir -p "$root/bin" "$root/release/$stage"

# Quoted delimiters keep every variable literal until the stub itself runs.
cat > "$root/release/$stage/sotto" <<'STUB'
#!/bin/sh
printf '%s\n' "$*" >> "$EXECUTION_LOG"
printf 'sotto %s\n' "$REPORTED_VERSION"
STUB

cat > "$root/bin/uname" <<'STUB'
#!/bin/sh
case "$1" in
-s) echo Linux ;;
-m) echo x86_64 ;;
*) exit 1 ;;
esac
STUB

cat > "$root/bin/curl" <<'STUB'
#!/bin/sh
while [ "$#" -gt 1 ]; do
    [ "$1" != -o ] || destination="$2"
    shift
done
dirname "$destination" >> "$DOWNLOAD_LOG"
cp "$RELEASE_DIR/${1##*/}" "$destination"
printf 200
STUB

cat > "$root/bin/cosign" <<'STUB'
#!/bin/sh
for file in "$@"; do :; done
printf '%s\n' "${file##*/}" >> "$COSIGN_LOG"
[ "${file##*/}" != "$REJECTED_FILE" ]
STUB

cat > "$root/bin/tar" <<'STUB'
#!/bin/sh
echo extracted >> "$EXTRACTION_LOG"
exec "$REAL_TAR" "$@"
STUB

chmod +x "$root/release/$stage/sotto" "$root/bin/"*

"$real_tar" -czf "$root/release/$asset" -C "$root/release" "$stage/sotto"
: > "$root/release/$asset.sigstore.json"
: > "$root/release/SHA256SUMS.sigstore.json"
if command -v sha256sum >/dev/null 2>&1; then
    digest="$(sha256sum "$root/release/$asset")"
else
    digest="$(shasum -a 256 "$root/release/$asset")"
fi
digest="${digest%% *}"

fail() {
    printf 'FAIL %s: %s\n%s\n' "$name" "$1" "$output" >&2
    exit 1
}

expect() {
    [ "$2" = "$3" ] || fail "$1 was '$2', expected '$3'"
}

contents() {
    [ ! -e "$1" ] || cat "$1"
}

# run_case NAME REJECTED_FILE DIGEST REPORTED_VERSION [standalone]
run_case() {
    name="$1"
    case_dir="$root/$name"
    install_dir="$case_dir/sotto bin"
    mkdir "$case_dir"
    printf 'path-sentinel\n' > "$case_dir/path"
    printf 'output-sentinel\n' > "$case_dir/output"
    printf '%s  %s\n' "$3" "$asset" > "$root/release/SHA256SUMS"

    status=0
    output="$(
        if [ "${5:-}" = standalone ]; then
            unset GITHUB_PATH GITHUB_OUTPUT
        else
            export GITHUB_PATH="$case_dir/path" GITHUB_OUTPUT="$case_dir/output"
        fi
        PATH="$root/bin:$PATH" \
        REAL_TAR="$real_tar" \
        RELEASE_DIR="$root/release" \
        REJECTED_FILE="$2" \
        REPORTED_VERSION="$4" \
        DOWNLOAD_LOG="$case_dir/downloads" \
        COSIGN_LOG="$case_dir/cosign" \
        EXTRACTION_LOG="$case_dir/extractions" \
        EXECUTION_LOG="$case_dir/executions" \
        SOTTO_VERSION=v1.2.3 \
        SOTTO_INSTALL_DIR="$install_dir" \
        "$installer" 2>&1
    )" || status=$?

    # An empty record would let the clean-up assertion pass without checking anything.
    download_dir="$(contents "$case_dir/downloads" | sort -u)"
    [ -n "$download_dir" ] || fail "no download destination was recorded"
    [ ! -e "$download_dir" ] || fail "the temporary download directory was left behind"
}

expect_rejected() {
    [ "$status" -ne 0 ] || fail "the installer succeeded"
    expect "diagnostic" "$(printf '%s\n' "$output" | tail -n 1)" "$1"
    expect "GITHUB_PATH" "$(cat "$case_dir/path")" path-sentinel
    expect "GITHUB_OUTPUT" "$(cat "$case_dir/output")" output-sentinel
}

expect_nothing_unpacked() {
    [ ! -e "$case_dir/extractions" ] || fail "the archive was extracted"
    [ ! -e "$case_dir/executions" ] || fail "the downloaded binary was executed"
    [ ! -e "$install_dir" ] || fail "the install directory was created"
}

both_files="$(printf 'SHA256SUMS\n%s' "$asset")"

run_case manifest-signature SHA256SUMS "$digest" 1.2.3
expect_rejected "error: Sigstore verification failed for SHA256SUMS"
expect "cosign calls" "$(contents "$case_dir/cosign")" SHA256SUMS
expect_nothing_unpacked

run_case archive-signature "$asset" "$digest" 1.2.3
expect_rejected "error: Sigstore verification failed for $asset"
expect "cosign calls" "$(contents "$case_dir/cosign")" "$both_files"
expect_nothing_unpacked

run_case checksum none "$(printf '%064d' 0)" 1.2.3
expect_rejected "error: checksum verification failed for $asset"
expect "cosign calls" "$(contents "$case_dir/cosign")" "$both_files"
expect_nothing_unpacked

# The binary is copied before it is asked for its version, so a mismatch leaves it in place. What
# matters to later steps is that neither PATH nor the outputs point at it.
run_case reported-version none "$digest" 9.9.9
expect_rejected "error: installed binary reported 'sotto 9.9.9', expected 'sotto 1.2.3'"
expect "executions" "$(contents "$case_dir/executions")" --version
[ -x "$install_dir/sotto" ] || fail "the mismatched binary was not copied"

# Without a passing control, a broken fixture could satisfy every case above.
run_case matching-release none "$digest" 1.2.3
expect "exit status" "$status" 0
expect "extractions" "$(contents "$case_dir/extractions")" extracted
expect "GITHUB_PATH" "$(cat "$case_dir/path")" "$(printf 'path-sentinel\n%s' "$install_dir")"
expect "GITHUB_OUTPUT" "$(cat "$case_dir/output")" "$(
    printf 'output-sentinel\nversion=v1.2.3\ntarget=%s\nbinary-path=%s' "$target" "$install_dir/sotto"
)"
export EXECUTION_LOG="$case_dir/executions" REPORTED_VERSION=1.2.3
expect "version through binary-path" "$("$install_dir/sotto" --version)" "sotto 1.2.3"
expect "version through PATH" "$(PATH="$(tail -n 1 "$case_dir/path"):$PATH" sotto --version)" "sotto 1.2.3"

run_case no-runner none "$digest" 1.2.3 standalone
expect "exit status" "$status" 0
expect "installed path" "$(printf '%s\n' "$output" | tail -n 1)" "installed $install_dir/sotto"
expect "executions" "$(contents "$case_dir/executions")" --version
[ -x "$install_dir/sotto" ] || fail "the standalone binary is not executable"

echo "6 installer cases passed"
