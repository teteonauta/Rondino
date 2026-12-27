#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERSION="${1:-1.0.0~beta2}"
OUT_DIR="${2:-$ROOT_DIR/dist}"
mkdir -p "$OUT_DIR"

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

TAR_STAGE="$WORK_DIR/rondino-${VERSION}"
mkdir -p "$TAR_STAGE"
cp -a "$ROOT_DIR/rondino" "$ROOT_DIR/data" "$ROOT_DIR/LICENSE" "$ROOT_DIR/README.md" "$TAR_STAGE/"
find "$TAR_STAGE" -type d -name "__pycache__" -exec rm -rf {} +

mkdir -p "$WORK_DIR/rpmbuild"/{BUILD,RPMS,SOURCES,SPECS,SRPMS}
tar -C "$WORK_DIR" -czf "$WORK_DIR/rpmbuild/SOURCES/rondino-${VERSION}.tar.gz" "rondino-${VERSION}"
cp "$ROOT_DIR/packaging/rpm/rondino.spec" "$WORK_DIR/rpmbuild/SPECS/rondino.spec"

if command -v rpmbuild >/dev/null 2>&1; then
    rpmbuild --define "_topdir $WORK_DIR/rpmbuild" -bb "$WORK_DIR/rpmbuild/SPECS/rondino.spec"
elif command -v podman >/dev/null 2>&1; then
    podman run --rm \
        -v "$WORK_DIR/rpmbuild:/rpmbuild:Z" \
        registry.fedoraproject.org/fedora:42 \
        bash -c 'dnf install -y --setopt=install_weak_deps=False rpm-build python3 >/dev/null && rpmbuild --define "_topdir /rpmbuild" --define "dist %{nil}" -bb /rpmbuild/SPECS/rondino.spec'
else
    echo "Neither rpmbuild nor podman is available." >&2
    exit 1
fi

cp "$WORK_DIR/rpmbuild/RPMS/noarch/"*.rpm "$OUT_DIR/"
echo "Built RPM(s):"
ls -lh "$OUT_DIR/"*.rpm
