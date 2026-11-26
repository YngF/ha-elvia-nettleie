#!/usr/bin/env bash
# Regenerates custom_components/elvia_nettleie/brand/icon.png and icon@2x.png.
#
# The icon is drawn here rather than kept as a source file because
# ImageMagick's built-in SVG renderer silently drops a stroked circle with
# fill="none" — the ring disappeared and only the bars rendered. Its own
# drawing primitives are reliable, so the command below IS the source.
#
# Design: a meter bezel with three ascending bars. The tallest is accented,
# because the margin to the next capacity step is what this integration is
# for. Nothing here uses Elvia's marks: it is an original icon, so there is
# no trademark question.
#
# Encoding follows the Home Assistant brand image rules: PNG, 1:1, square,
# transparent, trimmed to minimum empty space, interlaced, and lossless —
# a 64-colour palette is about a third of the size but is a quantisation,
# which those rules advise against.
set -euo pipefail

out="$(cd "$(dirname "$0")/.." && pwd)/custom_components/elvia_nettleie/brand"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

ring='#0B6E99'
step='#E8A33D'

convert -size 512x512 xc:none \
  -stroke "$ring" -strokewidth 44 -fill none \
  -draw "circle 256,256 256,50" \
  -stroke none \
  -fill "$ring" -draw "roundrectangle 150,296 204,384 18,18" \
  -fill "$ring" -draw "roundrectangle 229,246 283,384 18,18" \
  -fill "$step" -draw "roundrectangle 308,186 362,384 18,18" \
  "$tmp/raw.png"

convert "$tmp/raw.png" -trim +repage -resize 512x512 \
  -background none -gravity center -extent 512x512 \
  -strip -interlace PNG -define png:compression-level=9 "$out/icon@2x.png"

convert "$out/icon@2x.png" -resize 256x256 \
  -strip -interlace PNG -define png:compression-level=9 "$out/icon.png"

identify -format "%f %wx%h %B bytes\n" "$out/icon.png" "$out/icon@2x.png"
