#!/usr/bin/env sh
# Validate a commit message file against Conventional Commits 1.0.0
# https://www.conventionalcommits.org/en/v1.0.0/
#
# Usage: validate-conventional-commit.sh <path-to-commit-msg-file>
set -eu

msg_file="${1:-}"
if [ -z "$msg_file" ] || [ ! -f "$msg_file" ]; then
  echo "usage: $0 <commit-msg-file>" >&2
  exit 2
fi

subject="$(
  grep -v '^#' "$msg_file" | sed '/./,$!d' | head -n 1 | tr -d '\r'
)"

if [ -z "$subject" ]; then
  echo "error: empty commit message" >&2
  exit 1
fi

skip_subject=0
case "$subject" in
  "Merge "*|"Revert "*|"fixup! "*|"squash! "*)
    skip_subject=1
    ;;
esac

if [ "$skip_subject" -eq 0 ]; then

if ! printf '%s\n' "$subject" | grep -Eq \
  '^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([a-zA-Z0-9][a-zA-Z0-9._/-]*\))?(!)?: [^[:space:]].*$'
then
  cat >&2 <<'EOF'
error: commit message does not follow Conventional Commits 1.0.0

  <type>[optional scope][optional !]: <description>

Allowed types: feat, fix, docs, style, refactor, perf, test, build, ci, chore, revert

Examples:
  feat(identity): require a second factor for every session
  fix(pki): renew host certificates before they expire
  ci(security): add CodeQL on pull requests

Spec: https://www.conventionalcommits.org/en/v1.0.0/
EOF
  echo >&2
  echo "got: $subject" >&2
  exit 1
fi

if printf '%s\n' "$subject" | grep -Eq '\.$'; then
  echo "error: subject must not end with a period" >&2
  echo "got: $subject" >&2
  exit 1
fi

# Squash-merge adds " (#N)" (~7 characters). Keep headers ≤ 93 so the
# subject on main stays within 100.
if [ "${#subject}" -gt 93 ]; then
  echo "error: header must be at most 93 characters (squash adds the PR number)" >&2
  echo "got (${#subject}): $subject" >&2
  exit 1
fi
fi

# The lines under the header, at most 100 characters each.
# A line that holds an address is left whole.
long="$(
  grep -v '^#' "$msg_file" | sed '/./,$!d' | tail -n +2 | tr -d '\r' |
    grep -v '://' | awk 'length($0) > 100' | head -n 1
)"
if [ -n "$long" ]; then
  echo "error: a line under the header must be at most 100 characters" >&2
  echo "got (${#long}): $long" >&2
  exit 1
fi

exit 0
