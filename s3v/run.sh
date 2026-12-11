#!/bin/sh
# Run the S3Versioning jobs of s3v/jobs.txt (see matrix.py) inside one container, in
# parallel; each job writes out/NAME.txt.  With REDO=1 only the jobs whose
# output has no verdict yet.  JOBS=8 by default.
set -eu
cd "$(dirname "$0")"
tools="${TLA_TOOLS_DIR:-$HOME/.cache/tla-tools}"
mkdir -p out
list=jobs.txt
if [ "${REDO:-}" = 1 ]; then
  list=jobs.redo
  while read -r j; do
    grep -qsE 'is violated|No error has been found' "out/$j.txt" || echo "$j"
  done <jobs.txt >"$list"
fi
echo "$(wc -l <"$list") jobs"
# Each job in its own directory: TLC unpacks the standard modules into the
# working directory, and parallel runs in one directory break each other.
docker run --rm -v "$PWD/..":/spec:ro -v "$PWD/out":/out -v "$tools":/tools:ro -w /tmp \
  eclipse-temurin:21-jre sh -c '
    xargs -P '"${JOBS:-8}"' -I{} sh -c "
      mkdir -p /tmp/w/{} && cd /tmp/w/{} &&
      java -Xmx1g -Djava.io.tmpdir=/tmp/w/{} -XX:+UseParallelGC -cp /tools/tla2tools.jar tlc2.TLC -workers 1 \
        -metadir /tmp/w/{}/st -config /spec/s3v/cfg/m/{}.cfg /spec/S3Versioning.tla > /out/{}.txt 2>&1 || true
      rm -rf /tmp/w/{}" < /spec/s3v/'"$list"
