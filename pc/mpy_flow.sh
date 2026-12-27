#!/bin/bash
# Runs pc/mpy_flow.py under MicroPython (unix port) against the simulated node. Must end with OK.
cd "$(dirname "$0")/.."
MPY=${MPY:-$(command -v micropython || echo ../tab5-fw/uiflow_micropython/micropython/ports/unix/build-standard/micropython)}
PORT=${1:-5057}
DATA=$(mktemp -d)
python3 pc/fake_node.py "$PORT" >/dev/null & NODE=$!
trap 'kill $NODE; rm -rf "$DATA"' EXIT
sleep 1
timeout 60 "$MPY" -X heapsize=64M pc/mpy_flow.py "$PORT" "$DATA"
