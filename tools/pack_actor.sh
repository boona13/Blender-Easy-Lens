#!/bin/bash
# Run tools/actor.py in this working directory first.
set -eu
dest="$(cd "$(dirname "$0")"/../blender_easy_lens/data && pwd)"
ffmpeg -nostdin -v error -y -framerate 24 -i avatar-%03d.png -vf "tile=12x8" -frames:v 1 -q:v 2 -pix_fmt yuvj444p "$dest/portrait.jpg"
cp portrait.json "$dest/"
