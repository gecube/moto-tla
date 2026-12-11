#!/bin/bash
# TLC for Idempotency.tla: 3 variants x 2 invariants, in docker.
set -eu
cd "$(dirname "$0")/.."
rm -rf idempotency/cfg && mkdir -p idempotency/cfg
for v in "aws FALSE FALSE" "IgnoreToken TRUE FALSE" "UniqueName FALSE TRUE"; do
  set -- $v
  for inv in NoDuplicate RetrySucceeds; do
    printf 'SPECIFICATION Spec\nINVARIANT %s\nCHECK_DEADLOCK FALSE\nCONSTANTS\n    MaxAttempts = 3\n    IgnoreToken = %s\n    UniqueName = %s\n' \
      "$inv" "$2" "$3" > "idempotency/cfg/$1-$inv.cfg"
  done
done
docker run --rm -v "$PWD":/spec:ro -v "${TLA_TOOLS_DIR:-$HOME/.cache/tla-tools}":/tools:ro -w /tmp eclipse-temurin:21-jre sh -c '
  for c in /spec/idempotency/cfg/*.cfg; do j=$(basename $c .cfg); mkdir -p /tmp/w/$j && cd /tmp/w/$j
    echo "$j: $(java -cp /tools/tla2tools.jar tlc2.TLC -workers 1 -metadir st -config $c /spec/Idempotency.tla 2>&1 |
      grep -E "is violated|No error has been found|Error:" | head -1)"; done'
