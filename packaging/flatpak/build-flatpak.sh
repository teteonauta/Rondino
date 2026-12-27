#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERSION="${1:-1.0.0-beta.2}"
OUT_DIR="${2:-$ROOT_DIR/dist}"
RUNTIME_VER="${FLATPAK_RUNTIME_VERSION:-50}"
APP_ID="io.github.teteonauta.Rondino"
ARCH="$(uname -m)"
mkdir -p "$OUT_DIR"

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

BUILD_DIR="$WORK_DIR/build"
REPO_DIR="$WORK_DIR/repo"

# Initialize Flatpak app tree against the installed GNOME Platform runtime
flatpak build-init "$BUILD_DIR" "$APP_ID" "org.gnome.Platform" "org.gnome.Platform" "$RUNTIME_VER"

APP_FILES="$BUILD_DIR/files"
install -d "$APP_FILES/bin"
install -d "$APP_FILES/share/rondino"
install -d "$APP_FILES/share/applications"
install -d "$APP_FILES/share/metainfo"
install -d "$APP_FILES/share/icons/hicolor"
install -d "$APP_FILES/lib/rondino-deps"

# Copy Rondino sources and shared data
cp -a "$ROOT_DIR/rondino" "$APP_FILES/share/rondino/"
find "$APP_FILES/share/rondino" -type d -name "__pycache__" -exec rm -rf {} +
install -m 0644 "$ROOT_DIR/data/style.css" "$APP_FILES/share/rondino/style.css"
# Keep internal symbolic icons inside /app/share/rondino/icons (and export only APP_ID icons to host)
cp -a "$ROOT_DIR/data/icons" "$APP_FILES/share/rondino/icons"
cp -a "$ROOT_DIR/data/icons/hicolor/"* "$APP_FILES/share/icons/hicolor/"
rm -f "$APP_FILES/share/icons/hicolor/symbolic/apps/rondino-"*.svg
install -m 0644 "$ROOT_DIR/data/io.github.teteonauta.Rondino.desktop" \
    "$APP_FILES/share/applications/${APP_ID}.desktop"
install -m 0644 "$ROOT_DIR/data/io.github.teteonauta.Rondino.metainfo.xml" \
    "$APP_FILES/share/metainfo/${APP_ID}.metainfo.xml"

# Bundle Pillow matching the GNOME Platform's exact Python ABI (downloaded as manylinux wheel)
RT_PY_VER="$(flatpak run --command=python3 "org.gnome.Platform//${RUNTIME_VER}" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
RT_PY_TAG="cp${RT_PY_VER/./}"
echo "Bundling Pillow for GNOME Platform ${RUNTIME_VER} (Python ${RT_PY_VER} / ${RT_PY_TAG}, ${ARCH})..."
python3 - "$RT_PY_TAG" "$ARCH" "$APP_FILES/lib/rondino-deps" <<'PY'
import io, json, sys, urllib.request, zipfile
from pathlib import Path

py_tag, arch, dest_dir = sys.argv[1], sys.argv[2], Path(sys.argv[3])
with urllib.request.urlopen("https://pypi.org/pypi/pillow/json", timeout=30) as resp:
    meta = json.loads(resp.read().decode("utf-8"))

urls = meta["urls"]
candidates = [
    u for u in urls
    if u.get("packagetype") == "bdist_wheel"
    and f"-{py_tag}-" in u.get("filename", "")
    and f"manylinux" in u.get("filename", "")
    and f"_{arch}.whl" in u.get("filename", "")
]
if not candidates:
    raise SystemExit(f"No matching Pillow manylinux wheel found for {py_tag} / {arch}")
# Prefer manylinux_2_28 over older/musllinux wheels
candidates.sort(key=lambda u: ("2_28" not in u["filename"], u["filename"]))
chosen = candidates[0]
print(f"Downloading {chosen['filename']}...")
with urllib.request.urlopen(chosen["url"], timeout=60) as resp:
    whl_bytes = resp.read()
dest_dir.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(io.BytesIO(whl_bytes)) as zf:
    zf.extractall(dest_dir)
PY

cat > "$APP_FILES/bin/rondino" <<'EOF'
#!/usr/bin/env sh
export RONDINO_DATA_DIR="/app/share/rondino"
export PYTHONPATH="/app/share/rondino:/app/lib/rondino-deps${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m rondino "$@"
EOF
chmod 0755 "$APP_FILES/bin/rondino"

flatpak build-finish "$BUILD_DIR" \
    --command=rondino \
    --share=ipc \
    --share=network \
    --socket=wayland \
    --socket=fallback-x11 \
    --device=dri \
    --socket=pulseaudio \
    --filesystem=xdg-music:rw \
    --own-name=org.mpris.MediaPlayer2.Rondino \
    --talk-name=org.freedesktop.portal.Desktop \
    --talk-name=org.freedesktop.Notifications

flatpak build-export "$REPO_DIR" "$BUILD_DIR"
OUT_BUNDLE="$OUT_DIR/rondino-${VERSION}-${ARCH}.flatpak"
flatpak build-bundle "$REPO_DIR" "$OUT_BUNDLE" "$APP_ID" \
    --runtime-repo="https://dl.flathub.org/repo/flathub.flatpakrepo"

echo "Built Flatpak bundle: $OUT_BUNDLE"
