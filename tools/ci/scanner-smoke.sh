#!/bin/sh
# Smoke test of the cloud scanner image, without a cloud and without a server.
#
#   tools/ci/scanner-smoke.sh [image]
#
# Checks that every scanner in it starts, that the Python of cloudg has the AWS library with which
# the scanner asks which account it is in, that it runs with the limits of the compose files, and
# that it becomes healthy, says what it waits for and stops when it is told to.
set -eu

image="${1:-stackweight-scanner:smoke}"
name=stackweight-scanner-smoke

inside() {
  docker run --rm --read-only --tmpfs /tmp:size=1g,mode=1777 --entrypoint sh "$image" -ec "$1"
}

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then docker logs "$name" 2>&1 | tail -50 || true; fi
  docker rm --force "$name" >/dev/null 2>&1 || true
  exit "$status"
}
trap cleanup EXIT INT TERM

echo "what is in it"
inside 'cloudg --version | tail -1; prowler --version; checkov --version; trivy --version | head -1'
inside '/opt/stackweight/bin/stackweight --version; id -u | grep -qvx 0'
# shellcheck disable=SC2016  # expanded in the container
inside '$(head -1 "$(command -v cloudg)" | cut -c3-) -I -c "import boto3, azure.identity, google.auth"'

# shellcheck disable=SC2016  # expanded in the container
inside '"$STACKWEIGHT_GVA_PYTHON" -I -c "import boto3, gva.ingest.fingerprints, gva.ingest.sources"'

echo "it says what is missing"
docker run --rm "$image" 2>&1 | tee /dev/stderr | grep -q "no server URL"

echo "it starts, waits for the server, and stops"
docker run --detach --name "$name" --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  --tmpfs /tmp:size=2g,mode=1777 --memory 4g --health-interval 2s \
  --env STACKWEIGHT_AGENT_URL=http://server:8000 --env AWS_PROFILE= \
  --env "STACKWEIGHT_SCANNER_KEYS=swk_smoke_$(printf 'k%.0s' $(seq 40))" "$image" >/dev/null
wait_for() {
  i=0
  until eval "$1"; do
    i=$((i + 1))
    if [ "$i" -gt 45 ]; then
      echo "$2" >&2
      return 1
    fi
    sleep 1
  done
}
# shellcheck disable=SC2016  # expanded by wait_for
wait_for '[ "$(docker inspect --format "{{.State.Health.Status}}" "$name")" = healthy ]' \
  "it did not become healthy"
# It tries a few times before it says so.
# shellcheck disable=SC2016
wait_for 'docker logs "$name" 2>&1 | grep "can.t ask for work"' "it does not say what it waits for"
docker stop -t 20 "$name" >/dev/null
docker logs "$name" 2>&1 | tail -1 | grep -x stopped
[ "$(docker inspect --format '{{.State.ExitCode}}' "$name")" = 0 ]
echo "all good"
