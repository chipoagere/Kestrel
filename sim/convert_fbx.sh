#!/usr/bin/env bash
# Turn Mixamo .fbx files in sim/actors/ into the .dae files Gazebo needs.
#
#   sim/convert_fbx.sh                 every .fbx that has no .dae yet
#   sim/convert_fbx.sh dig             just dig.fbx, replacing dig.dae
#
# Needs Blender 4.5 or older: Blender 5 can no longer write .dae files.
# Point BLENDER at it if it isn't the `blender` on your PATH:
#   BLENDER=~/blender-4.5.18-linux-x64/blender sim/convert_fbx.sh
set -euo pipefail
cd "$(dirname "$0")"
BLENDER=${BLENDER:-blender}
if ! command -v "$BLENDER" >/dev/null; then
  echo "Blender not found. Get 4.5 from https://download.blender.org/release/Blender4.5/ and set BLENDER=."
  exit 1
fi
if [ $# -gt 0 ]; then
  names=("$@")
else
  names=()
  for f in actors/*.fbx; do
    [ -e "$f" ] || continue
    n=$(basename "$f" .fbx)
    [ -e "actors/$n.dae" ] || names+=("$n")
  done
fi
if [ ${#names[@]} -eq 0 ]; then echo "nothing to convert"; exit 0; fi
log=$(mktemp)
trap 'rm -f "$log"' EXIT
for n in "${names[@]}"; do
  "$BLENDER" -b --factory-startup --python-exit-code 1 --python convert_fbx.py -- \
    "actors/$n.fbx" "actors/$n.dae" >"$log" 2>&1 \
    || { echo "$n: conversion failed:"; tail -5 "$log"; exit 1; }
  python3 clips.py "actors/$n.dae"
done
