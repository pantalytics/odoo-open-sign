#!/usr/bin/env bash
# The scenarios marked `browser` in docs/SCENARIOS.md, on a running Odoo 19 with both modules.
#   tools/e2e/run.sh http://127.0.0.1:8069 mydatabase            all of them
#   tools/e2e/run.sh http://127.0.0.1:8069 mydatabase signer S03 one file, one scenario
# Needs node 22 with playwright, pdftoppm, and a user admin with password admin.
# It makes its own contacts and requests and leaves them there: use a test database.
set -uo pipefail
export ODOO_URL="${1:?url}" ODOO_DB="${2:?database}"
shift 2
here="$(cd "$(dirname "$0")" && pwd)"
files=(positions fields signer sender sending)
if [[ $# -gt 0 ]]; then files=("$1"); shift; fi
status=0
for file in "${files[@]}"; do
  echo "== $file"
  node "$here/$file.cjs" "$@" || status=1
done
exit $status
