#!/usr/bin/env bash
# Build a clean release archive in dist/ax-meeting-<VERSION>.tar.gz.
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION="$(tr -d '[:space:]' < VERSION)"
if [ -z "$VERSION" ]; then
  echo "ERROR: VERSION file is empty" >&2
  exit 1
fi

PKG_NAME="ax-meeting-${VERSION}"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

DEST="${STAGE}/${PKG_NAME}"
mkdir -p "$DEST"

for f in VERSION LICENSE THIRD_PARTY_NOTICES.md README.md CHANGELOG.md pyproject.toml requirements.txt; do
  cp "$f" "$DEST/$f"
done

mkdir -p "$DEST/app" "$DEST/web/vendor" "$DEST/deploy" "$DEST/scripts" "$DEST/models/campplus"
cp app/*.py "$DEST/app/"
cp web/index.html web/summary.html web/app.js web/summary.js web/pcm-worklet.js web/style.css "$DEST/web/"
cp web/vendor/marked.min.js web/vendor/purify.min.js "$DEST/web/vendor/"
cp deploy/*.service "$DEST/deploy/"
cp scripts/install-board.sh scripts/fetch-models.sh scripts/run.sh scripts/run-https.sh "$DEST/scripts/"
chmod +x "$DEST/scripts/"*.sh
cp models/campplus/README.md models/campplus/SOURCE.md models/campplus/config.yaml models/campplus/configuration.json \
  "$DEST/models/campplus/"

mkdir -p dist
ARCHIVE="dist/${PKG_NAME}.tar.gz"
tar -czf "$ARCHIVE" -C "$STAGE" "$PKG_NAME"
echo "Built ${ARCHIVE} ($(du -h "$ARCHIVE" | awk '{print $1}'))"
