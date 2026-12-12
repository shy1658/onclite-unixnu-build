#!/usr/bin/env bash
# Build lk2nd for MSM8953 / Xiaomi Redmi 7 (onclite).
#
# Why: edk2-msm's BootShim is written for "Entry from lk2nd". The stock ABL on
# onclite turns the panel off and does not hand over a usable handoff state, so
# the UEFI image crashes invisibly (black screen, ~3 s reset). lk2nd is a second
# stage bootloader that keeps the display alive, passes a correct device tree and
# provides its own fastboot, so the firmware has something to run on.
#
# Usage:
#   chmod +x build-lk2nd.sh
#   ./build-lk2nd.sh
# Set SKIP_APT=1 on a machine whose packages are already installed.
set -euo pipefail

WORKDIR="${WORKDIR:-$HOME/lk2nd-build}"
JOBS="${JOBS:-$(nproc)}"
REPO="${REPO:-https://github.com/msm8953-mainline/lk2nd.git}"
TARGET="${TARGET:-msm8953-secondary}"

SUDO=""
if [[ "$(id -u)" -ne 0 ]]; then
  SUDO="sudo"
fi

log() { printf '\n=== %s ===\n' "$*"; }

mkdir -p "$WORKDIR"
cd "$WORKDIR"

if [[ "${SKIP_APT:-0}" != "1" ]]; then
  log "installing ARM cross toolchain"
  $SUDO mkdir -p /etc/needrestart/conf.d
  printf '%s\n' "\$nrconf{restart} = 'l';" | \
    $SUDO tee /etc/needrestart/conf.d/99-no-restart.conf >/dev/null
  $SUDO env DEBIAN_FRONTEND=noninteractive apt-get update
  $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    -o Dpkg::Options::="--force-confdef" \
    -o Dpkg::Options::="--force-confold" \
    git make python3 gcc-arm-none-eabi binutils-arm-none-eabi \
    device-tree-compiler libnewlib-arm-none-eabi
fi

if [[ ! -d lk2nd/.git ]]; then
  log "cloning lk2nd"
  git clone --depth 1 "$REPO" lk2nd
else
  log "lk2nd already present"
fi

cd lk2nd
log "building $TARGET"
make TOOLCHAIN_PREFIX=arm-none-eabi- "$TARGET" -j"$JOBS" 2>&1 | tail -n 40

log "locating the built image"
mapfile -t images < <(find . -maxdepth 3 \( -name 'lk2nd*.img' -o -name 'lk.bin' -o -name 'boot.img' \) -type f | sort)
if [[ ${#images[@]} -eq 0 ]]; then
  echo "no image produced; build output above may explain why" >&2
  exit 1
fi
for img in "${images[@]}"; do
  printf '  %-40s %s bytes\n' "$img" "$(stat -c %s "$img")"
done

mkdir -p "$WORKDIR/out"
for img in "${images[@]}"; do
  cp "$img" "$WORKDIR/out/$(basename "$img")"
done
log "done: images copied to $WORKDIR/out"
ls -lh "$WORKDIR/out"
