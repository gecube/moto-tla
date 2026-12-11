#!/bin/sh
# Run the Paginator.tla jobs of pagination/jobs.txt in docker, in parallel;
# each job writes pagination/out/NAME.txt.
set -eu
cd "$(dirname "$0")/.."
tools="${TLA_TOOLS_DIR:-$HOME/.cache/tla-tools}"
mkdir -p pagination/out
docker run --rm -v "$PWD":/spec:ro -v "$PWD/pagination/out":/out -v "$tools":/tools:ro -w /tmp \
  eclipse-temurin:21-jre sh -c '
    xargs -P '"${JOBS:-8}"' -I{} sh -c "
      mkdir -p /tmp/w/{} && cd /tmp/w/{} &&
      java -Xmx512m -Djava.io.tmpdir=/tmp/w/{} -XX:+UseParallelGC -cp /tools/tla2tools.jar tlc2.TLC -workers 1 \
        -metadir /tmp/w/{}/st -config /spec/pagination/cfg/{}.cfg /spec/Paginator.tla > /out/{}.txt 2>&1 || true
      rm -rf /tmp/w/{}" < /spec/pagination/jobs.txt'
