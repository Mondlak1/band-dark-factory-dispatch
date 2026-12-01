#!/bin/bash
# Upgrade checks into a stage-3 image from the frozen stage-1 (3a32908) and stage-2 (091f979) images.
# $1 = stage-3 image
P=$(cd "$(dirname "$0")" && pwd)
export KICKOFF=/mnt/c/BAND-Factory-20261124/kickoff
for prev in "rv-3a32908 1" "rv-091f979 2" "rv-0b0b114 3"; do
  set -- "$1" $prev
  img=$1; pimg=$2; pst=$3
  for args in "41:600:20 900" "42:300:10 200" "43:1500:40 3000"; do
    docker rm -f rv-up1 rv-up2 >/dev/null 2>&1
    docker run -d --name rv-up1 --cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:18091:8080 $pimg >/dev/null
    docker run -d --name rv-up2 --cpus 2 --memory 3g -e PORT=8080 -p 127.0.0.1:18092:8080 $img >/dev/null
    for i in $(seq 1 100); do curl -sf localhost:18091/health >/dev/null && curl -sf localhost:18092/health >/dev/null && break; sleep 0.1; done
    /root/band-harness-venv/bin/python $P/upgrade_check.py http://127.0.0.1:18091 http://127.0.0.1:18092 $args $pst 2>&1 | tail -1 | cut -c1-400
  done
  set -- "$img"
done
docker rm -f rv-up1 rv-up2 >/dev/null 2>&1
