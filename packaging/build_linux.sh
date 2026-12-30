#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="0.4.1"
PYTHON="${PYTHON:-python3}"
VENV="${BUILD_VENV:-${ROOT}/.build-venv}"

if ! command -v dpkg-deb >/dev/null 2>&1; then
    echo "dpkg-deb is required to build the Debian package." >&2
    exit 1
fi

if [[ ! -x "${VENV}/bin/python" ]]; then
    "${PYTHON}" -m venv "${VENV}"
fi
if [[ "${SKIP_PACKAGE_INSTALL:-0}" != "1" ]]; then
    "${VENV}/bin/python" -m pip install --upgrade pip
    "${VENV}/bin/python" -m pip install -e "${ROOT}[gui,dev]"
fi

mkdir -p "${ROOT}/dist" "${ROOT}/build"
"${VENV}/bin/pyinstaller" \
    --noconfirm \
    --clean \
    --onefile \
    --windowed \
    --name vinyl-spliter \
    --distpath "${ROOT}/dist" \
    --workpath "${ROOT}/build/pyinstaller" \
    --specpath "${ROOT}/build" \
    "${ROOT}/vinyl_spliter_app.py"

ARCH="$(dpkg --print-architecture 2>/dev/null || echo amd64)"
STAGE="${ROOT}/build/deb"
rm -rf "${STAGE}"
mkdir -p "${STAGE}/DEBIAN" "${STAGE}/usr/bin" \
    "${STAGE}/usr/share/applications" "${STAGE}/usr/share/doc/vinyl-spliter"
install -m 0755 "${ROOT}/dist/vinyl-spliter" "${STAGE}/usr/bin/vinyl-spliter"
install -m 0644 "${ROOT}/readme.md" "${STAGE}/usr/share/doc/vinyl-spliter/README.md"
cat > "${STAGE}/usr/share/applications/vinyl-spliter.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Vinyl Spliter
Comment=Split digital vinyl sides into tracks
Exec=vinyl-spliter
Terminal=false
Categories=Audio;Player;
EOF
cat > "${STAGE}/DEBIAN/control" <<EOF
Package: vinyl-spliter
Version: ${VERSION}
Section: sound
Priority: optional
Architecture: ${ARCH}
Maintainer: felix <FelixBach@users.noreply.github.com>
Depends: ffmpeg
Description: Vinyl Spliter desktop application
 Splits digital vinyl sides using silence and track lists.
 Includes CLI, interactive GUI, tagging, and project files.
EOF

dpkg-deb --root-owner-group --build "${STAGE}" "${ROOT}/dist/vinyl-spliter_${VERSION}_${ARCH}.deb"
echo "Done: ${ROOT}/dist/vinyl-spliter_${VERSION}_${ARCH}.deb"
