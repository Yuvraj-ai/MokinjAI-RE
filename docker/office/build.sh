#!/usr/bin/env bash
# Build the office sandbox image: bash docker/office/build.sh <n>
# Tags mokinjay-sandbox-office:<n> and mokinjay-sandbox-office:<n>-lo<version>, and
# labels the image with the installed LibreOffice version.
set -euo pipefail

if [ "$#" -ne 1 ]; then
    echo "usage: bash docker/office/build.sh <n>" >&2
    exit 64
fi
N="$1"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

docker build -f docker/Dockerfile.sandbox-office -t mokinjay-sandbox-office:build .

VERSION="$(docker run --rm --entrypoint dpkg-query mokinjay-sandbox-office:build -W -f '${Version}' libreoffice-core)"
VERSION_TAG="$(python3 docker/office/image_tag.py "$N" "$VERSION")"

printf 'FROM mokinjay-sandbox-office:build\nLABEL org.mokinjay.libreoffice-version=%s\n' "$VERSION" \
    | docker build -t "mokinjay-sandbox-office:${N}" -

docker tag "mokinjay-sandbox-office:${N}" "mokinjay-sandbox-office:${VERSION_TAG}"
docker rmi mokinjay-sandbox-office:build >/dev/null

echo "mokinjay-sandbox-office:${N}"
echo "mokinjay-sandbox-office:${VERSION_TAG}"
