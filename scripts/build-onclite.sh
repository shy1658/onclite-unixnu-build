#!/usr/bin/env bash
# Build UniXNU + iPadOS 17.7.11 payload for Redmi 7 (onclite) on an Ubuntu host.
# Usage:
#   chmod +x build-onclite.sh
#   ./build-onclite.sh
# Set SKIP_APT=1 to skip apt install/update on an already prepared machine.
set -euo pipefail

WORKDIR="${WORKDIR:-$HOME/onclite-build}"
DEVICE="onclite"
OS_PROFILE="ipados-17.7.11-21H461"
JOBS="${JOBS:-4}"

# Pinned source revisions used by the GitHub Actions workflow.
UNIXNU_COMMIT="${UNIXNU_COMMIT:-7b1237932be1c66c85b39ddb702e1473deb1cc3b}"
DEVICE_COMMIT="${DEVICE_COMMIT:-3fdceedfb8818db05e8452206aa30101e8593de9}"
EDK2_COMMIT="${EDK2_COMMIT:-3aea0f807233d8aec683bed67ab6a5e62702058d}"

export CCACHE_DIR="${CCACHE_DIR:-$WORKDIR/.ccache}"
export CCACHE_COMPILER="${CCACHE_COMPILER:-/opt/unixnu-linux/llvm/bin/clang}"
export CCACHE_MAXSIZE="${CCACHE_MAXSIZE:-2G}"

SUDO=""
if [[ "$(id -u)" -ne 0 ]]; then
  SUDO="sudo"
fi

log() {
  printf '\n=== %s ===\n' "$*"
}

ensure_repo() {
  local url="$1" dir="$2" commit="$3" branch="${4:-}"
  if [[ -d "$dir/.git" ]]; then
    log "repo already present: $dir"
    if [[ "$(git -C "$dir" rev-parse HEAD)" != "$commit" ]]; then
      git -C "$dir" fetch --depth 1 origin "$commit"
      git -C "$dir" checkout --detach "$commit"
    fi
    return
  fi
  log "cloning $url -> $dir"
  if [[ -n "$branch" ]]; then
    git clone --depth 1 --branch "$branch" "$url" "$dir"
  else
    git clone --depth 1 "$url" "$dir"
  fi
  git -C "$dir" fetch --depth 1 origin "$commit"
  git -C "$dir" checkout --detach "$commit"
}

mkdir -p "$WORKDIR" "$CCACHE_DIR" "$WORKDIR/artifacts"
cd "$WORKDIR"

if [[ "${SKIP_APT:-0}" != "1" ]]; then
  log "disabling needrestart interactive service restart"
  $SUDO mkdir -p /etc/needrestart/conf.d
  printf '%s\n' "\$nrconf{restart} = 'l';" | \
    $SUDO tee /etc/needrestart/conf.d/99-onclite-no-restart.conf >/dev/null
  export DEBIAN_FRONTEND=noninteractive

  log "installing host dependencies"
  $SUDO env DEBIAN_FRONTEND=noninteractive apt-get update
  $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    -o Dpkg::Options::="--force-confdef" \
    -o Dpkg::Options::="--force-confold" \
    git make cmake ninja-build python3 python3-pip \
    unifdef mtools device-tree-compiler qemu-system-arm \
    gcc-aarch64-linux-gnu uuid-dev build-essential \
    bison flex libssl-dev libclang-dev clang lld llvm \
    iasl acpica-tools gettext ccache
fi

ensure_repo https://github.com/UniXNU/UniXNU.git "$WORKDIR/UniXNU" "$UNIXNU_COMMIT"
ensure_repo https://github.com/bodammadob/UniXNU-onclite.git "$WORKDIR/UniXNU-onclite" "$DEVICE_COMMIT"
ensure_repo https://github.com/ishakumari5/edk2-msm.git "$WORKDIR/edk2-msm-onclite" "$EDK2_COMMIT" onclite

log "initializing edk2 submodules (skip openssl test-only submodules)"
cd "$WORKDIR/edk2-msm-onclite"
git submodule init
git config submodule.Common/edk2.url https://github.com/ishakumari5/edk2.git
# Pull only the five top-level submodules first. Do NOT use --recursive here:
# that would drag in openssl's test-only submodules (boringssl/wycheproof/krb5/
# pyca-cryptography), which are huge and not needed by the UEFI build.
git submodule update --init --jobs "$JOBS"
# Pull edk2's own submodules (openssl main source, softfloat, brotli, ...).
# Still non-recursive, so openssl's test submodules are intentionally skipped.
git -C Common/edk2 submodule update --init --jobs "$JOBS"
# SimpleInit pulls freetype from gitlab.freedesktop.org, which is unreachable
# from mainland China. The official GitHub mirror carries the same commit
# (6a2b3e4007e794bfc6c91030d0ed987f925164a8, verified present).
# libs/FreeType.inf is listed in [Components], so this is a hard dependency.
SI=GPLDrivers/Library/SimpleInit
FREETYPE_DIR="$SI/libs/freetype"
git -C "$SI" submodule init
git -C "$SI" config submodule.libs/freetype.url https://github.com/freetype/freetype.git
if ! git -C "$SI" submodule update --init --jobs "$JOBS"; then
  echo "freetype checkout failed; clearing partial state and retrying once"
  git -C "$SI" submodule deinit -f libs/freetype >/dev/null 2>&1 || true
  # SimpleInit is itself a submodule, so its git dir is usually a pointer file.
  # Resolve the real git dir before removing the nested module cache.
  SI_GITDIR=$(git -C "$SI" rev-parse --absolute-git-dir 2>/dev/null || echo "$SI/.git")
  rm -rf "$FREETYPE_DIR" "$SI_GITDIR/modules/libs/freetype"
  git -C "$SI" submodule update --init --jobs "$JOBS"
fi
git -C tools/Installer submodule update --init --jobs "$JOBS" 2>/dev/null || true

log "resolving kernel source commit"
cd "$WORKDIR/UniXNU"
KERNEL_COMMIT=$(python3 - <<'PY'
import re
p = 'profiles/os/ipados-17.7.11-21H461/profile.toml'
s = open(p).read()
m = re.search(r'xnu_revision"?\s*=\s*"([0-9a-f]{40})"', s)
if not m:
    raise SystemExit('xnu_revision not found in OS profile')
print(m.group(1))
PY
)
echo "kernel source commit: $KERNEL_COMMIT"

if [[ ! -x /opt/unixnu-linux/llvm/bin/clang ]]; then
  log "building UniXNU Linux toolchain (this can take 30-40 minutes)"
  cd "$WORKDIR/UniXNU"
  $SUDO python3 scripts/linux/setup-toolchain.py
fi
$SUDO chown -R "$(id -un):$(id -gn)" /opt/unixnu-linux 2>/dev/null || true
python3 scripts/linux/setup-toolchain.py --check

log "routing kernel compiler through ccache"
cd "$WORKDIR/UniXNU"
python3 - <<'PY'
from pathlib import Path
p = Path('scripts/unixnu/kernel.py')
s = p.read_text()
old = "'CROSS_CLANG': str(toolchain / 'llvm/bin/clang')"
new = "'CROSS_CLANG': '/usr/bin/ccache'"
if old in s:
    p.write_text(s.replace(old, new))
    print('patched kernel.py: ccache enabled')
elif new in s:
    print('kernel.py already uses ccache')
else:
    raise SystemExit('CROSS_CLANG assignment not found')
PY

log "writing unixnu.local.toml"
cat > unixnu.local.toml <<'EOF'
[build]
device = "../UniXNU-onclite"
uefi = "../edk2-msm-onclite"
dtb = "../edk2-msm-onclite/Platform/Xiaomi/msm8953/FdtBlob_compat/onclite.dtb"
jobs = 4
target = "DEBUG"
kernel_args = ["-v", "serial=3", "debug=0x14e"]
EOF
cat unixnu.local.toml

log "resolving UniXNU configuration"
./unixnu defconfig "${DEVICE}_defconfig" -D ../UniXNU-onclite
./unixnu fetch -D ../UniXNU-onclite
./unixnu status --json -D ../UniXNU-onclite | tee status.json

# ArmCpu only exists after fetch() has pulled the components from feeds, so
# this patch must run here, not before. The out tree may be a copy or a link
# of the base checkout, so handle both.
log "patching ArmCpu optional platform sleep hook"
python3 - <<'PY'
from pathlib import Path

paths = [Path('drivers/ArmCpu/ArmCpu.cpp')]
paths += sorted(Path('out').glob('*/ipados-*/onclite/tree/drivers/ArmCpu/ArmCpu.cpp'))

decl_old = 'extern "C" void (*arm64_platform_sleep_hook) (boolean_t boot_cpu) __attribute__((weak_import));'
decl_new = 'extern "C" void (*arm64_platform_sleep_hook) (boolean_t boot_cpu) = nullptr;'
# Taking the address of a real variable is always true and trips
# -Werror,-Wpointer-bool-conversion. Test the pointer value instead.
use_old = 'sleep == 1 && &arm64_platform_sleep_hook &&'
use_new = 'sleep == 1 && arm64_platform_sleep_hook &&'

patched = False
seen = False
for p in paths:
    if not p.exists():
        print(f'skip (missing): {p}')
        continue
    seen = True
    s = p.read_text()
    orig = s
    if decl_old in s:
        s = s.replace(decl_old, decl_new)
    if use_old in s:
        s = s.replace(use_old, use_new)
    if s != orig:
        p.write_text(s)
        print(f'patched: {p}')
        patched = True
    else:
        print(f'already patched or pattern absent: {p}')
if not seen:
    raise SystemExit('ArmCpu.cpp not found after fetch')
if not patched:
    print('warning: nothing to patch; verify the hook is already defined')
PY

log "building UEFI firmware with edk2-msm"
cd "$WORKDIR/edk2-msm-onclite"
./build.sh --device onclite --release RELEASE

log "building kernel, package and payload"
cd "$WORKDIR/UniXNU"
./unixnu build kernel package -D ../UniXNU-onclite -j "$JOBS"
./unixnu payload -D ../UniXNU-onclite -j "$JOBS" --init-data --unique-chip-id 0x8011

log "ccache statistics"
ccache -s

log "staging artifacts"
cd "$WORKDIR"
cp UniXNU/status.json artifacts/ 2>/dev/null || true
cp edk2-msm-onclite/boot-onclite.img artifacts/ 2>/dev/null || true
cp edk2-msm-onclite/workspace/Build/onclite/RELEASE_CLANG38/FV/MSM8953_UEFI.fd artifacts/ 2>/dev/null || true
find UniXNU/out -path '*payload*' -type f -exec cp {} artifacts/ \; 2>/dev/null || true
find UniXNU/out -name '*.log' -type f -exec cp {} artifacts/ \; 2>/dev/null || true
ls -la artifacts

log "done"
echo "Artifacts are in: $WORKDIR/artifacts"
