#!/usr/bin/env bash
# Install pan_sign and its bridges in a fresh database and run their tests,
# against OCA/sign on the same series.
#
# Two ways to run, one script:
#  - Docker (CI, a laptop): the official odoo:<series> image and postgres:16.
#  - A local Odoo source: set ODOO_SRC (and ODOO_PYTHON, PGHOST/PGUSER/PGPASSWORD).
# OCA_SIGN points at an OCA/sign checkout; without it the script clones one.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
series="$(python3 -c "import ast;print('.'.join(ast.literal_eval(open('$here/pan_sign/__manifest__.py').read())['version'].split('.')[:2]))")"
log="$(mktemp)"
work="$(mktemp -d)"
cleanup() {
  rm -rf "$work"
  if [[ -n "${net:-}" ]]; then
    docker rm -f "$net-db" >/dev/null 2>&1 || true
    docker network rm "$net" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

oca_sign="${OCA_SIGN:-}"
if [[ -z "$oca_sign" ]]; then
  git clone -q --depth 1 --branch "$series" https://github.com/OCA/sign.git "$work/sign"
  oca_sign="$work/sign"
fi
modules="pan_sign,pan_sign_sale,pan_sign_certificate,pan_sign_sms"
args=(-i "$modules" --test-enable --test-tags="/${modules//,/,/}" --stop-after-init --log-level=test --without-demo=True)

if [[ -n "${ODOO_SRC:-}" ]]; then
  db="sign_ci_$$"
  (cd "$ODOO_SRC" && "${ODOO_PYTHON:-python3}" odoo-bin -d "$db" \
    --db_host="${PGHOST:-localhost}" --db_user="${PGUSER:-odoo}" --db_password="${PGPASSWORD:-odoo}" \
    --addons-path="addons,$oca_sign,$here" --http-port="${HTTP_PORT:-18569}" "${args[@]}") 2>&1 | tee "$log"
  PGPASSWORD="${PGPASSWORD:-odoo}" dropdb -h "${PGHOST:-localhost}" -U "${PGUSER:-odoo}" --if-exists "$db" || true
else
  net="pan-sign-ci-$$"
  docker network create "$net" >/dev/null
  docker run -d --name "$net-db" --network "$net" \
    -e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=odoo -e POSTGRES_DB=postgres "${PG_IMAGE:-postgres:16}" >/dev/null
  for _ in $(seq 1 30); do docker exec "$net-db" pg_isready -U odoo >/dev/null 2>&1 && break; sleep 1; done
  docker run --rm --network "$net" -v "$here:/mnt/extra-addons:ro" -v "$oca_sign:/mnt/oca-sign:ro" \
    -e HOST="$net-db" -e USER=odoo -e PASSWORD=odoo "${ODOO_IMAGE:-odoo:$series}" \
    odoo -d ci \
    --addons-path=/usr/lib/python3/dist-packages/odoo/addons,/mnt/oca-sign,/mnt/extra-addons \
    "${args[@]}" 2>&1 | tee "$log"
fi

summary="$(grep -E "[0-9]+ failed, [0-9]+ error\(s\) of [0-9]+ tests" "$log" | tail -1 || true)"
echo "summary: ${summary:-none}"
[[ -n "$summary" ]] || { echo "No test summary: the tests did not run."; exit 1; }
[[ "$summary" =~ \ 0\ failed,\ 0\ error ]] || exit 1
[[ ! "$summary" =~ of\ 0\ tests ]] || { echo "Zero tests ran."; exit 1; }
