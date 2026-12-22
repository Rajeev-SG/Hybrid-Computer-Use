#!/bin/bash
# Build the Linux desktop image for the host architecture. usage: build_image.sh <binary> <image-tag>
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
ctx="$(mktemp -d)"
cp "$here/Dockerfile.desktop" "$here/start_desktop.sh" "$ctx/"
cp "$1" "$ctx/computer-use"
docker build -f "$ctx/Dockerfile.desktop" -t "$2" "$ctx"
