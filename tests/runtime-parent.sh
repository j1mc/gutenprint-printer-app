#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/project/scripts" "$tmp/project/runtime-parent" "$tmp/bin"
cp "$root/Justfile" "$tmp/project/Justfile"
cp "$root/scripts/fetch-runtime-parent.sh" "$tmp/project/scripts/"
printf 'old\n' > "$tmp/project/runtime-parent/old"
REAL_JUST="$(command -v just)"
export REAL_JUST
export LOG="$tmp/log"
export SLEEPS="$tmp/sleeps"
export PATH="$tmp/bin:$PATH"
cat > "$tmp/bin/uname" <<'EOF'
#!/bin/sh
echo x86_64
EOF
cat > "$tmp/bin/just" <<'EOF'
#!/bin/sh
if [ "${1:-}" = "bst" ]; then
  printf '%064d\n' 1
  exit 0
fi
exec "$REAL_JUST" "$@"
EOF
cat > "$tmp/bin/sleep" <<'EOF'
#!/bin/sh
printf '%s\n' "$1" >> "$SLEEPS"
EOF
cat > "$tmp/bin/skopeo" <<'EOF'
#!/bin/bash
printf 'skopeo %s\n' "$*" >> "$LOG"
if [[ "$1" == inspect ]]; then
  missing="$(cat "$MISSING")"
  if (( missing > 0 )); then
    echo "$((missing - 1))" > "$MISSING"
    echo 'manifest unknown' >&2
    exit 1
  fi
  printf 'sha256:%064d\n' 2
else
  dest="${4#oci:}"
  dest="${dest%:layer}"
  mkdir -p "$dest"
  fail_copy="$(cat "$FAIL_COPY")"
  if (( fail_copy > 0 )); then
    echo "$((fail_copy - 1))" > "$FAIL_COPY"
    printf 'partial\n' > "$dest/partial"
    echo 'unexpected EOF' >&2
    exit 1
  fi
  printf 'ok\n' > "$dest/copied"
fi
EOF
cat > "$tmp/bin/cosign" <<'EOF'
#!/bin/sh
printf 'cosign %s\n' "$*" >> "$LOG"
[ "${FAIL_VERIFY:-0}" = 0 ]
EOF
chmod +x "$tmp/bin/"*
repo=ghcr.io/projectbluefin/printing-runtime-layer
digest="sha256:$(printf '%064d' 2)"
export MISSING="$tmp/missing"
export FAIL_COPY="$tmp/fail_copy"
echo 0 > "$MISSING"
echo 0 > "$FAIL_COPY"
: > "$SLEEPS"
export FAIL_VERIFY=1
if bash "$tmp/project/scripts/fetch-runtime-parent.sh"; then
  echo 'unverified parent accepted' >&2; exit 1
fi
[[ -f "$tmp/project/runtime-parent/old" ]]
if grep -q '^skopeo copy ' "$LOG"; then
  echo 'unverified parent was downloaded' >&2; exit 1
fi
# The layer for the pinned key never appears: give up within the bounded
# wait and keep the previous parent.
echo 1000 > "$MISSING"
: > "$LOG"
if RUNTIME_PARENT_WAIT=0 RUNTIME_PARENT_POLL=0 bash "$tmp/project/scripts/fetch-runtime-parent.sh"; then
  echo 'unpublished parent accepted' >&2; exit 1
fi
[[ -f "$tmp/project/runtime-parent/old" ]]
if grep -q '^skopeo copy \|^cosign ' "$LOG"; then
  echo 'unpublished parent was verified or downloaded' >&2; exit 1
fi
# The layer is published while the merge queue is already building: keep
# polling until it appears, then verify and copy it.
echo 2 > "$MISSING"
: > "$LOG"
: > "$SLEEPS"
export FAIL_VERIFY=0
RUNTIME_PARENT_WAIT=60 RUNTIME_PARENT_POLL=0 bash "$tmp/project/scripts/fetch-runtime-parent.sh"
[[ "$(grep -c '^skopeo inspect ' "$LOG")" == 3 ]]
[[ ! -e "$tmp/project/runtime-parent/old" ]]
grep -F -- "--certificate-identity https://github.com/projectbluefin/fsdk-containers/.github/workflows/printing-runtime-layer.yml@refs/heads/main" "$LOG" >/dev/null
grep -F -- "skopeo copy --preserve-digests docker://${repo}@${digest} " "$LOG" >/dev/null

# Transient copy failure (once, then twice): `just prepare-parent` retries
# only `skopeo copy` without repeating inspect or cosign, cleans partial files
# between attempts, and replaces runtime-parent once the copy succeeds.
printf 'old\n' > "$tmp/project/runtime-parent/old"
echo 0 > "$MISSING"
echo 1 > "$FAIL_COPY"
: > "$LOG"
: > "$SLEEPS"
(cd "$tmp/project" && just prepare-parent)
[[ "$(grep -c '^skopeo inspect ' "$LOG")" == 1 ]]
[[ "$(grep -c '^cosign ' "$LOG")" == 1 ]]
[[ "$(grep -c '^skopeo copy ' "$LOG")" == 2 ]]
[[ "$(paste -sd' ' "$SLEEPS")" == "5" ]]
[[ ! -e "$tmp/project/runtime-parent/old" ]]
[[ ! -e "$tmp/project/runtime-parent/partial" ]]
[[ -f "$tmp/project/runtime-parent/copied" ]]
[[ -f "$tmp/project/runtime-parent/.gitkeep" ]]

printf 'old\n' > "$tmp/project/runtime-parent/old"
echo 2 > "$FAIL_COPY"
: > "$LOG"
: > "$SLEEPS"
(cd "$tmp/project" && just prepare-parent)
[[ "$(grep -c '^skopeo inspect ' "$LOG")" == 1 ]]
[[ "$(grep -c '^cosign ' "$LOG")" == 1 ]]
[[ "$(grep -c '^skopeo copy ' "$LOG")" == 3 ]]
[[ "$(paste -sd' ' "$SLEEPS")" == "5 5" ]]
[[ ! -e "$tmp/project/runtime-parent/old" ]]
[[ ! -e "$tmp/project/runtime-parent/partial" ]]
[[ -f "$tmp/project/runtime-parent/copied" ]]

# Persistent copy failure: `just prepare-parent` fails after 3 copy attempts,
# preserves the previous runtime-parent, and cleans up its temporary directory.
printf 'old\n' > "$tmp/project/runtime-parent/old"
echo 99 > "$FAIL_COPY"
: > "$LOG"
: > "$SLEEPS"
if (cd "$tmp/project" && just prepare-parent); then
  echo 'persistent copy failure accepted' >&2; exit 1
fi
[[ "$(grep -c '^skopeo inspect ' "$LOG")" == 1 ]]
[[ "$(grep -c '^cosign ' "$LOG")" == 1 ]]
[[ "$(grep -c '^skopeo copy ' "$LOG")" == 3 ]]
[[ "$(paste -sd' ' "$SLEEPS")" == "5 5" ]]
[[ -f "$tmp/project/runtime-parent/old" ]]
shopt -s nullglob
leftover=("$tmp/project"/.runtime-parent.*)
[[ ${#leftover[@]} -eq 0 ]]
echo 'runtime-parent OK'
