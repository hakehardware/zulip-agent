#!/usr/bin/env bash
# The project's checks, the same ones CI runs. The pre-commit hook in .githooks/ runs them on
# exactly what is staged, and a commit lands only if they pass.
#
#   ./check.sh           everything
#   ./check.sh static    compile, Ruff, mypy and the secret scan
#   ./check.sh tests     the tests, against the built zipapp
#
# The tools are pinned: Ruff and mypy in requirements-dev.txt, betterleaks below. A missing tool
# or a different version stops the check rather than skipping it.
set -euo pipefail
cd "$(dirname "$0")"

BETTERLEAKS_VERSION=1.10.1
stage=${1:-all}
case $stage in all | static | tests) ;; *) echo "usage: $0 [all|static|tests]" >&2; exit 2 ;; esac

fail() { echo "check: $*" >&2; exit 1; }

pinned() { sed -n "s/^$1==\([^ ]*\).*/\1/p" requirements-dev.txt; }

need() {  # need TOOL WANTED_VERSION ACTUAL_VERSION
  [ "$3" = "$2" ] || fail "$1 $2 is required, found '${3:-none}'. Install with: python3 -m pip install --require-hashes -r requirements-dev.txt"
  echo "check: $1 $3"
}

python3 -c 'import sys; assert sys.version_info >= (3, 11), "needs Python 3.11 or newer"'
echo "check: $(python3 --version)"

if [ "$stage" != tests ]; then
  python3 -m compileall -q src tests scripts >/dev/null

  command -v ruff >/dev/null || fail "Ruff isn't installed"
  need ruff "$(pinned ruff)" "$(ruff --version | awk '{print $2}')"
  ruff check src tests scripts
  ruff format --check src tests scripts

  command -v mypy >/dev/null || fail "mypy isn't installed"
  need mypy "$(pinned mypy)" "$(mypy --version | awk '{print $2}')"
  mypy

  command -v betterleaks >/dev/null || fail "betterleaks isn't installed: https://betterleaks.com"
  need betterleaks "$BETTERLEAKS_VERSION" "$(betterleaks --version | awk '{print $3}')"
  betterleaks dir --no-banner --redact . || fail "the secret scan found something; see above"
fi

if [ "$stage" != static ]; then
  python3 scripts/run_tests.py
fi

echo "check: passed ($stage)"
