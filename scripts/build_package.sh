#!/usr/bin/env bash
# Build the Lambda zip. No third-party dependencies: the Lambda Python
# runtime already includes boto3. Stamps the git sha into the package so
# every answer can be traced to a commit.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BUILD="$ROOT/build"
DIST="$ROOT/dist"
GIT_SHA="${GIT_SHA:-$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo local)}"

rm -rf "$BUILD" && mkdir -p "$BUILD" "$DIST"
cp -r "$ROOT/app" "$ROOT/config" "$ROOT/prompts" "$ROOT/knowledge" "$BUILD/"
find "$BUILD" -name "__pycache__" -type d -prune -exec rm -rf {} +
printf '{"git_sha": "%s", "built_at": "%s"}\n' "$GIT_SHA" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$BUILD/config/build_info.json"

rm -f "$DIST/lambda.zip"
(cd "$BUILD" && zip -qr "$DIST/lambda.zip" .)
echo "Built $DIST/lambda.zip (git_sha=$GIT_SHA, $(du -h "$DIST/lambda.zip" | cut -f1))"
