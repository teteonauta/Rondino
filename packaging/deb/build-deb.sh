#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERSION="${1:-1.0.0~beta1}"
RELEASE="${2:-1}"
OUT_DIR="${3:-$ROOT_DIR/dist}"
mkdir -p "$OUT_DIR"

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

PKG_ROOT="$WORK_DIR/rondino_${VERSION}-${RELEASE}_all"
install -d "$PKG_ROOT/DEBIAN"
install -d "$PKG_ROOT/usr/bin"
install -d "$PKG_ROOT/usr/share/rondino"
install -d "$PKG_ROOT/usr/share/applications"
install -d "$PKG_ROOT/usr/share/metainfo"
install -d "$PKG_ROOT/usr/share/icons/hicolor"
install -d "$PKG_ROOT/usr/share/doc/rondino"

cp -a "$ROOT_DIR/rondino" "$PKG_ROOT/usr/share/rondino/"
find "$PKG_ROOT/usr/share/rondino" -type d -name "__pycache__" -exec rm -rf {} +
install -m 0644 "$ROOT_DIR/data/style.css" "$PKG_ROOT/usr/share/rondino/style.css"
cp -a "$ROOT_DIR/data/icons/hicolor/"* "$PKG_ROOT/usr/share/icons/hicolor/"
install -m 0644 "$ROOT_DIR/data/io.github.teteonauta.Rondino.desktop" \
    "$PKG_ROOT/usr/share/applications/io.github.teteonauta.Rondino.desktop"
install -m 0644 "$ROOT_DIR/data/io.github.teteonauta.Rondino.metainfo.xml" \
    "$PKG_ROOT/usr/share/metainfo/io.github.teteonauta.Rondino.metainfo.xml"
install -m 0644 "$ROOT_DIR/LICENSE" "$PKG_ROOT/usr/share/doc/rondino/copyright"
install -m 0644 "$ROOT_DIR/README.md" "$PKG_ROOT/usr/share/doc/rondino/README.md"

cat > "$PKG_ROOT/usr/bin/rondino" <<'EOF'
#!/usr/bin/env sh
export RONDINO_DATA_DIR="/usr/share/rondino"
export PYTHONPATH="/usr/share/rondino${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m rondino "$@"
EOF
chmod 0755 "$PKG_ROOT/usr/bin/rondino"

INSTALLED_KB="$(du -sk "$PKG_ROOT/usr" | cut -f1)"

cat > "$PKG_ROOT/DEBIAN/control" <<EOF
Package: rondino
Version: ${VERSION}-${RELEASE}
Section: sound
Priority: optional
Architecture: all
Installed-Size: ${INSTALLED_KB}
Depends: python3 (>= 3.11), python3-gi, python3-gi-cairo, python3-pil, gir1.2-gtk-4.0, gir1.2-adw-1, gir1.2-gstreamer-1.0, gir1.2-gst-plugins-base-1.0, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good
Recommends: gstreamer1.0-plugins-ugly, gstreamer1.0-plugins-bad
Maintainer: Matheus <teteonauta@users.noreply.github.com>
Homepage: https://github.com/teteonauta/Rondino
Description: Local music player for GNOME
 Native local music player built with GTK 4, Libadwaita, and GStreamer.
 Features gapless playback, smooth crossfade, ReplayGain normalization,
 10-band live equalizer, Smart Playlists, playlist folders, synchronized
 lyrics, and batch metadata editing.
EOF

OUT_DEB="$OUT_DIR/rondino_${VERSION}-${RELEASE}_all.deb"

if command -v dpkg-deb >/dev/null 2>&1; then
    dpkg-deb --build --root-owner-group "$PKG_ROOT" "$OUT_DEB"
else
    # Pure standard ar + tar fallback producing an identical Debian binary package
    BUILD_STAGE="$WORK_DIR/deb-ar"
    mkdir -p "$BUILD_STAGE"
    printf '2.0\n' > "$BUILD_STAGE/debian-binary"
    tar --owner=0 --group=0 -C "$PKG_ROOT/DEBIAN" -czf "$BUILD_STAGE/control.tar.gz" .
    tar --owner=0 --group=0 -C "$PKG_ROOT" --exclude='./DEBIAN' -cJf "$BUILD_STAGE/data.tar.xz" ./usr
    rm -f "$OUT_DEB"
    (cd "$BUILD_STAGE" && ar rcs "$OUT_DEB" debian-binary control.tar.gz data.tar.xz)
fi

echo "Built DEB: $OUT_DEB"
