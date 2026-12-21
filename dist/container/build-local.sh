#!/bin/bash
# build-local.sh RPM [TAG]: the container image from an omr-service RPM built here
# (osc build in a checkout of the OBS package, see README.md), with homr's Python packages
# and models inside, so that the container needs no network when it runs.
# Needs podman and, while building, the network (zypper, PyPI, GitHub).
set -euo pipefail
rpm=$(readlink -f "${1:?usage: build-local.sh RPM [TAG]}")
tag=${2:-omr-service:local}
here=$(dirname "$(readlink -f "$0")")
exec podman build -t "$tag" \
    -v "$(dirname "$rpm"):/rpms:ro,z" \
    --build-arg "PACKAGE=/rpms/$(basename "$rpm")" \
    --build-arg PRELOAD=1 \
    "$here"
