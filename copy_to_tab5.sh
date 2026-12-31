#!/bin/bash
# Copies Tab5 MeshCore to the M5Stack Tab5 (needs https://github.com/oxinon/tab5-firmware, which has a ROMFS partition).
# config-meshcore.json (own settings), auth.json (login), tls/ (certificate) and logo.bmp on the device stay as they are.
# config.json belongs to Tab5 Home: it is read once for the network settings and never written.
#
# Files are collected automatically (no list to maintain):
#   all *.py in the project folder (except boot.py/main.py) -> ROMFS partition (/rom, .mpy, run from flash)
#   main.py                                              -> /rom/mesh_main.mpy, /flash/main.py is only a starter
#   web/*.html, web/*.png, web/default-logo.lgp          -> /flash/web (logo shown until the user uploads another)
#   everything below web/static (CSS/JS also as .gz)     -> /flash/web/static
# ROMFS: the bytecode is not in the heap, so the garbage collection does not have to search it. The ROMFS is only
# written again if a module has changed (id in /rom/romfs_id.txt). ROMFS=0: modules as .mpy to /flash.
#
# Everything runs in ONE serial connection (tools/upload.py): wait for the start, stop the program with Ctrl-C,
# raw REPL, write the ROMFS, copy files, restart. Needs python3, pyserial, mpy-cross (mpy v6) and
# mpremote (only to build the ROMFS image, without the device).
#   DRY=1 bash copy_to_tab5.sh           only collect and list the files
#   VERBOSE=1 bash copy_to_tab5.sh       complete output of the device
#   NORESET=1 bash copy_to_tab5.sh       do not restart afterwards
#
# Usage:    bash copy_to_tab5.sh [PORT]     (default: /dev/serial/by-id/*Tab5*)
#
# HTTPS: if the device has no certificate in /flash/tls yet, one is made (tools/make_cert.py) and copied.
#   CERT_IP=192.168.1.50 bash copy_to_tab5.sh    IP address for the certificate (to import it in the browser)
#   NEW_CERT=1 bash copy_to_tab5.sh              make and install a new certificate
#   FORCE_ROMFS=1 bash copy_to_tab5.sh           write the ROMFS even if the id is the same
#
# The firmware itself is NOT installed by this script, see the repository tab5-firmware.

set -e

# Further folders of the application that go 1:1 to /flash/<folder>. NOTE: a folder must not have the
# name of a module (it would hide the module).
EXTRA_DIRS=""
# Files to delete on the device (paths on the device, e.g. "/flash/old.py").
# Do NOT enter files of UIFlow2 (apps, libs, res ...).
OLD_FILES=""

if [ -n "$1" ]; then PORT="$1"
else   # USB name "M5Stack Tab5(UiFlow2)" -- the number of ttyACM changes, so by-id
  PORT=$(ls /dev/serial/by-id/*Tab5* 2>/dev/null | head -1); [ -n "$PORT" ] || PORT=/dev/ttyACM0
fi
cd "$(dirname "$0")"
SLUG=$(python3 -c "import app_info; print(app_info.SLUG)")

die() { echo; echo "ERROR: $*" >&2; exit 1; }

# ---------------------------------------------------------------- 1. Check first
if [ "${DRY:-0}" != "1" ]; then
echo ">>> Checking ($PORT)"
python3 -c "import serial" 2>/dev/null || die "pyserial is missing:  pip install --user pyserial  (also comes with mpremote)"
[ -e "$PORT" ] || die "$PORT does not exist. Available: $(ls /dev/ttyACM* /dev/ttyUSB* 2>/dev/null | tr '\n' ' ')
  Connect the device by USB-C (data cable!); it may be /dev/ttyACM1 or /dev/ttyUSB0."
[ -r "$PORT" ] && [ -w "$PORT" ] || die "No permission for $PORT:  sudo usermod -aG dialout $USER  (then log in again)"
if command -v fuser >/dev/null && fuser "$PORT" >/dev/null 2>&1; then
    echo "    $PORT is already opened by:"; fuser -v "$PORT" 2>&1 | sed 's/^/      /'
    die "Close this program first (e.g. an open 'mpremote repl', screen/minicom, Thonny, a logger)."
fi
fi

# ---------------------------------------------------------------- 2. Collect everything in one folder
echo ">>> Collecting files"
STAGE=$(mktemp -d /tmp/tab5-stage.XXXXXX)
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/files/web/static" "$STAGE/tls"
F="$STAGE/files"
RM=""
if [ "${MPY:-auto}" = "auto" ]; then
    if command -v mpy-cross >/dev/null 2>&1 && mpy-cross --version 2>/dev/null | grep -q "mpy v6"; then
        MPY=1
    else
        MPY=0
        echo "    Note: no suitable mpy-cross (pip install mpy-cross) - installing .py; garbage collection can take"
        echo "    much longer then (see the head of this script)."
    fi
fi
put_py() {   # $1 = source (.py), $2 = target without extension (relative)
    if [ "${MPY:-0}" = "1" ]; then
        mpy-cross "$1" -o "$F/$2.mpy"
        RM="$RM /flash/$2.py"           # otherwise MicroPython loads the old .py instead of the .mpy
    else
        cp "$1" "$F/$2.py"
        RM="$RM /flash/$2.mpy"
    fi
}
cp boot.py "$F/"
NMOD=0
ROMFS=${ROMFS:-1}
if [ "$ROMFS" = "1" ]; then
    command -v mpy-cross >/dev/null 2>&1 || die "ROMFS needs mpy-cross (pip install mpy-cross) or ROMFS=0"
    command -v mpremote >/dev/null 2>&1 || die "ROMFS needs mpremote to build (pip install mpremote) or ROMFS=0"
    ROM="$STAGE/rom"; mkdir -p "$ROM"
    for f in *.py; do
        case "$f" in boot.py|main.py) continue ;; esac
        mpy-cross "$f" -o "$ROM/${f%.py}.mpy"; NMOD=$((NMOD + 1))
        RM="$RM /flash/${f%.py}.py /flash/${f%.py}.mpy"   # otherwise MicroPython loads the old file from /flash
    done
    mpy-cross main.py -o "$ROM/mesh_main.mpy"
    ROM_ID=$(cat *.py | sha256sum | cut -c1-16)
    echo "$ROM_ID" > "$ROM/romfs_id.txt"
    mpremote romfs -o "$STAGE/romfs.img" build "$ROM" >/dev/null || die "building the ROMFS image failed"
    cat > "$F/main.py" <<'PYEOF'
# Tab5 MeshCore: the program is in the ROMFS partition (/rom), installed with copy_to_tab5.sh.
# This is only the start.
import sys
if "/rom" not in sys.path:
    sys.path.insert(1, "/rom")
import mesh_main
PYEOF
    echo "    ROMFS: $NMOD modules + mesh_main, $(( $(stat -c %s "$STAGE/romfs.img") / 1024 )) KB, id $ROM_ID"
else
    cp main.py "$F/"
    for f in *.py; do
        case "$f" in boot.py|main.py) continue ;; esac
        put_py "$f" "${f%.py}"; NMOD=$((NMOD + 1))
    done
fi
for f in web/*.html web/*.png web/*.lgp; do [ -e "$f" ] && cp "$f" "$F/web/"; done
( cd web/static && find . -type f ! -name "*.gz" ) | sed 's|^\./||' | while read -r f; do
    mkdir -p "$F/web/static/$(dirname "$f")"; cp "web/static/$f" "$F/web/static/$f"
    # CSS/JS also precompressed: the web server sends the .gz if the browser accepts gzip
    # (-n: without name/time, so that unchanged files are skipped in the next run)
    case "$f" in *.css|*.js|*.svg|*.json) gzip -9 -n -c "web/static/$f" > "$F/web/static/$f.gz" ;; esac
done
for d in $EXTRA_DIRS; do [ -d "$d" ] && { mkdir -p "$F/$d"; cp -r "$d"/. "$F/$d/"; }; done
RM="$RM $OLD_FILES"

# Make a certificate in any case; it is only installed if the device has none yet (or NEW_CERT=1)
CARGS=""
[ -n "${CERT_IP:-}" ] && CARGS="$CARGS --ip $CERT_IP"
[ -n "${CERT_NAME:-}" ] && CARGS="$CARGS --name $CERT_NAME"
python3 tools/make_cert.py --out "$STAGE/tls" --force $CARGS | sed 's/^/    /'
echo "    $NMOD modules, $(find "$F" -type f | wc -l) files, $(du -sk "$F" | cut -f1) KB"
if [ "${DRY:-0}" = "1" ]; then
    ( cd "$F" && find . -type f | sort | sed 's|^\./|    /flash/|' )
    echo "    to delete:$RM"
    exit 0
fi

# ---------------------------------------------------------------- 3. Copy in ONE connection
echo ">>> Copying to the device (the first time some minutes, then only what has changed)"
UPARGS=(--port "$PORT" --src "$F" --dest /flash --tls "$STAGE/tls" --rm $RM)
[ "$ROMFS" = "1" ] && UPARGS+=(--romfs "$STAGE/romfs.img" --romfs-id "$ROM_ID")
[ "${NORESET:-0}" = "1" ] || UPARGS+=(--reset)
[ "${NEW_CERT:-0}" = "1" ] && UPARGS+=(--force-tls)
[ "${FORCE_ROMFS:-0}" = "1" ] && UPARGS+=(--force-romfs)
[ "${VERBOSE:-0}" = "1" ] && UPARGS+=(-v)
OUT="$STAGE/upload.log"
set +e
python3 tools/upload.py "${UPARGS[@]}" 2>&1 | tee "$OUT"
RC=${PIPESTATUS[0]}
set -e
if [ "$RC" != "0" ]; then
    die "Copying failed (see above). What helps:
  - Press the reset button of the device briefly and start the script again right after.
  - VERBOSE=1 bash copy_to_tab5.sh $PORT  shows everything the device prints.
  Starting again is safe: unchanged files are skipped."
fi
if grep -q "^TLS_UPLOADED" "$OUT"; then
    mkdir -p tls
    cp "$STAGE/tls/$SLUG.crt" "tls/$SLUG.crt"
    cp "$STAGE/tls/$SLUG.crt" "tls/$SLUG-$(date +%Y%m%d-%H%M%S).crt"
    echo "    HTTPS certificate installed. To import into browser/operating system: tls/$SLUG.crt"
fi

echo ">>> Done! The Tab5 restarts (with NORESET=1: press the reset button briefly)."
echo "    Then: web interface at https://<IP>/ (shown on the display at the start; access point: https://192.168.4.1/),"
echo "    the initial password is on the display at the start (and on the page \"System\")."
