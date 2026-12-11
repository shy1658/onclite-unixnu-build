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

log "restoring the real cross compiler in kernel.py"
cd "$WORKDIR/UniXNU"
python3 - <<'PY'
from pathlib import Path
p = Path('scripts/unixnu/kernel.py')
s = p.read_text()
old = "'CROSS_CLANG': str(toolchain / 'llvm/bin/clang')"
bad = "'CROSS_CLANG': '/usr/bin/ccache'"
if bad in s:
    p.write_text(s.replace(bad, old))
    print('kernel.py: reverted ccache routing to the real clang')
elif old in s:
    print('kernel.py: already uses the real clang')
else:
    raise SystemExit('CROSS_CLANG assignment not found')
PY

# ccache is NOT wired into CROSS_CLANG on purpose: MakeInc.cmd sets
# MIGCC := $(CC), and CC resolves through the clang shim to CROSS_CLANG.
# Pointing that at ccache makes MIG fail to build osfmk/mach/clock.h from
# clock.defs (Makefile:306, Error 1), which kills installhdrs before the
# kernel is compiled. The kernel compile is only a few minutes anyway.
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

log "prefetching Apple DriverKit headers over git"
# prepare-xnu-source.py downloads 26 headers from raw.githubusercontent.com,
# which dies with SSL EOF here. Seed them with git and let that script read
# them locally. Same implementation as scripts/prefetch-apple-headers.py;
# inlined so this file stays self-contained for a single wget.
python3 - "$PWD" <<'PREFETCH' || echo "warning: header prefetch failed; build may hit the network"
import hashlib, json, shutil, subprocess, sys, tempfile
from pathlib import Path

DRIVERKIT_TAG = 'xnu-10063.121.3'
TRUST_TAG = 'xnu-8796.101.5'
DIRECTORIES = [(DRIVERKIT_TAG, 'iokit/DriverKit'),
               (DRIVERKIT_TAG, 'iokit/DriverKit/crypto'),
               (TRUST_TAG, 'EXTERNAL_HEADERS/TrustCache')]
REPO = 'https://github.com/apple-oss-distributions/xnu'

unixnu = Path(sys.argv[1]).resolve()
# The tree is out/<device>/<profile>/<device>/tree, but do not hard-code the
# depth: identify it by the script that consumes these headers.
trees = [p for p in sorted(unixnu.glob('out/**/tree'))
         if (p / 'scripts' / 'prepare-xnu-source.py').is_file()]
if not trees:
    print('warning: no out tree yet; skipping')
    raise SystemExit(0)
tree = trees[0]
print(f'out tree: {tree.relative_to(unixnu)}')
destination = tree / '.cache' / 'apple-headers'
sources = tree / '.cache' / 'sources'

by_tag = {}
for tag, directory in DIRECTORIES:
    by_tag.setdefault(tag, []).append(directory)

seeded = False
for tag, directories in by_tag.items():
    with tempfile.TemporaryDirectory(prefix=f'apple-{tag}-') as tmp:
        work = Path(tmp) / 'xnu'
        # Apple's release tags are annotated, so "clone --branch <tag>" warns
        # that the tag is not a commit. init + fetch + detached checkout of the
        # peeled commit is the reliable way to land on the right tree.
        try:
            subprocess.run(['git', 'init', '--quiet', str(work)], check=True)
            subprocess.run(['git', '-C', str(work), 'remote', 'add', 'origin', REPO], check=True)
            subprocess.run(['git', '-C', str(work), 'fetch', '--quiet', '--depth', '1',
                            '--filter=blob:none', 'origin',
                            f'refs/tags/{tag}:refs/tags/{tag}'], check=True)
            subprocess.run(['git', '-C', str(work), 'sparse-checkout', 'init',
                            '--no-cone'], check=True)
            subprocess.run(['git', '-C', str(work), 'sparse-checkout', 'set',
                            *directories], check=True)
            subprocess.run(['git', '-C', str(work), 'checkout', '--quiet',
                            '--detach', f'refs/tags/{tag}^{{commit}}'], check=True)
        except (subprocess.CalledProcessError, OSError) as error:
            print(f'warning: cannot clone {tag}: {error}')
            continue
        copied = 0
        for directory in directories:
            source = work / directory
            if not source.is_dir():
                continue
            target_dir = destination / tag / directory
            target_dir.mkdir(parents=True, exist_ok=True)
            for header in sorted(source.glob('*.h')):
                shutil.copyfile(header, target_dir / header.name)
                copied += 1
        print(f'seeded {copied} headers from {tag}')
        seeded = seeded or copied > 0

# Apple ships 17 + 4 + 5 headers across these directories. A short count means
# the sparse patterns did not match, so bail out instead of caching a partial set.
EXPECTED = {'iokit/DriverKit': 17, 'iokit/DriverKit/crypto': 4,
            'EXTERNAL_HEADERS/TrustCache': 5}

# wget succeeds on links where python's urllib dies with SSL EOF, so use it to
# fill whatever git could not fetch. Names are fixed by the two Apple tags.
HEADERS = {
    'iokit/DriverKit': [
        'IOKernelReportStructs.h', 'IOKitKeys.h', 'IORPC.h', 'IOReportTypes.h',
        'IOReturn.h', 'IOTypes.h', 'OSBoundedArray.h', 'OSBoundedArrayRef.h',
        'OSBoundedPtr.h', 'OSBoundedPtrFwd.h', 'bounded_array.h',
        'bounded_array_ref.h', 'bounded_ptr.h', 'bounded_ptr_fwd.h',
        'macro_help.h', 'queue_implementation.h', 'safe_allocation.h'],
    'iokit/DriverKit/crypto': ['aes.h', 'md5.h', 'sha1.h', 'sha2.h'],
    'EXTERNAL_HEADERS/TrustCache': ['API.h', 'RawTypes.h', 'Return.h',
                                    'Types.h', 'TypesConfig.h'],
}
BASE = 'https://raw.githubusercontent.com/apple-oss-distributions/xnu'
for directory, names in HEADERS.items():
    tag = TRUST_TAG if directory.startswith('EXTERNAL_HEADERS') else DRIVERKIT_TAG
    target_dir = destination / tag / directory
    target_dir.mkdir(parents=True, exist_ok=True)
    for name in names:
        target = target_dir / name
        if target.is_file() and target.stat().st_size > 0:
            continue
        url = f'{BASE}/{tag}/{directory}/{name}'
        for tool in (['wget', '-q', '-T', '25', '-t', '3', '-O', str(target)],
                     ['curl', '-fsSL', '--max-time', '25', '--retry', '3',
                      '-o', str(target)]):
            try:
                subprocess.run([*tool, url], check=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                print(f'wget: {directory}/{name}')
                break
            except (subprocess.CalledProcessError, OSError):
                continue

short = []
for directory, expected in EXPECTED.items():
    tag = TRUST_TAG if directory.startswith('EXTERNAL_HEADERS') else DRIVERKIT_TAG
    found = len(list((destination / tag / directory).glob('*.h'))) if (destination / tag / directory).is_dir() else 0
    if found < expected:
        short.append(f'{directory}: {found}/{expected}')
if short:
    print('warning: incomplete header set (' + ', '.join(short) + '); not patching')
    raise SystemExit(0)
print('header set complete: 17 + 4 + 5')

def blob_sha(data):
    return hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()

def write_cache(cache, tag, directory, headers):
    entries = [{'type': 'file', 'name': h.name, 'sha': blob_sha(h.read_bytes()),
                'download_url': f'https://raw.githubusercontent.com/apple-oss-distributions/xnu/{tag}/{directory}/{h.name}'}
               for h in sorted(headers.glob('*.h'))]
    if not entries:
        return
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix('.tmp')
    tmp.write_text(json.dumps(entries) + '\n')
    tmp.replace(cache)
    print(f'cache: {cache.name} ({len(entries)} entries)')

dk = DRIVERKIT_TAG.removeprefix('xnu-')
tr = TRUST_TAG.removeprefix('xnu-')
write_cache(sources / f'xnu-driverkit-{dk}.json', DRIVERKIT_TAG,
            'iokit/DriverKit', destination / DRIVERKIT_TAG / 'iokit/DriverKit')
write_cache(sources / f'xnu-driverkit-crypto-{dk}.json', DRIVERKIT_TAG,
            'iokit/DriverKit/crypto', destination / DRIVERKIT_TAG / 'iokit/DriverKit/crypto')
write_cache(sources / f'xnu-trustcache-{tr}.json', TRUST_TAG,
            'EXTERNAL_HEADERS/TrustCache', destination / TRUST_TAG / 'EXTERNAL_HEADERS/TrustCache')

helper = '''# apple-headers-local: read pre-seeded Apple sources instead of the network.
LOCAL_APPLE_HEADERS = Path(os.environ.get('UNIXNU_APPLE_HEADERS', '.cache/apple-headers'))


def local_apple_header(url):
    marker = '/apple-oss-distributions/xnu/'
    if marker not in url:
        return None
    relative = url.split(marker, 1)[1].split('?', 1)[0]
    candidate = LOCAL_APPLE_HEADERS / relative
    return candidate if candidate.is_file() else None


'''
hook = '''def fetch(url):
    local = local_apple_header(url)
    if local is not None:
        return local.read_bytes()
'''
for script in (tree / 'scripts/prepare-xnu-source.py',
               unixnu / 'scripts/prepare-xnu-source.py'):
    if not script.is_file():
        continue
    text = script.read_text()
    if 'apple-headers-local' in text:
        print(f'{script}: already patched')
        continue
    if 'def fetch(url):\n' not in text:
        print(f'warning: {script}: fetch() anchor missing')
        continue
    text = text.replace('def fetch(url):\n', helper + 'def fetch(url):\n', 1)
    text = text.replace('def fetch(url):\n', hook, 1)
    script.write_text(text)
    print(f'{script}: local headers preferred')
PREFETCH

log "building UEFI firmware with edk2-msm"
cd "$WORKDIR/edk2-msm-onclite"
./build.sh --device onclite --release RELEASE

# The SoC feed's msm8953.dtsi has two problems for a plain /include/:
#   1. a "/dts-v1/; /plugin/;" header, which collides with onclite.dts's own
#      /dts-v1/; (dtc: "Header flags don't match earlier ones")
#   2. its SoC node is written "soc {" with no label, so onclite.dts's "&soc"
#      cannot resolve even once the file parses
# Strip the header and give the node a label so the include behaves as a
# fragment rather than an overlay.
log "normalizing the SoC device tree include"
# The UEFI step above left us in edk2-msm-onclite; the feeds live under UniXNU.
cd "$WORKDIR/UniXNU"
python3 - <<'PY'
from pathlib import Path

found = False
for path in sorted(Path('out/feeds').glob('UniXNU-msm8953-common*/dts/msm8953.dtsi')):
    text = path.read_text()
    body = text.lstrip()
    notes = []

    for directive in ('/dts-v1/;', '/plugin/;'):
        if body.startswith(directive):
            body = body[len(directive):].lstrip()
            notes.append(f'stripped {directive}')

    if 'soc:' not in body and 'soc {' in body:
        body = body.replace('soc {', 'soc: soc {', 1)
        notes.append('added soc label')

    if notes:
        path.write_text(body)
        print(f'{path}: ' + ', '.join(notes))
    else:
        print(f'{path}: already normalized')
    found = True

if not found:
    # Fail loudly: silently skipping this is what let dtc fail on the last run.
    raise SystemExit('msm8953.dtsi not found under out/feeds; check that fetch ran')
PY

# onclite.dts itself carries a duplicated property (cpu@0 declares
# device_type twice), which dtc rejects with duplicate_property_names. That
# error only becomes reachable once the dtsi above parses, so drop the later
# duplicate of any property in the same node. dtc would take the last value
# anyway, so keeping the first identical line changes nothing semantic.
log "removing duplicate device-tree properties"
python3 - <<'PY'
import re
from pathlib import Path

paths = list(Path('out/feeds').glob('UniXNU-msm8953-common*/dts/msm8953.dtsi'))
paths += [Path('../UniXNU-onclite/dts/onclite.dts')]

for path in paths:
    if not path.is_file():
        continue
    lines = path.read_text().splitlines(keepends=True)
    kept, frames, removed = [], [], []
    for number, raw in enumerate(lines, 1):
        line = re.sub(r'//.*$', '', raw)
        line = re.sub(r'/\*.*?\*/', '', line).strip()
        if not line or line.startswith(('/dts-v1/', '/include/', '/plugin/')):
            kept.append(raw)
            continue
        if re.match(r'^(?:[A-Za-z_][\w]*:\s*)?[A-Za-z_][\w@,.\-+]*\s*\{\s*$', line):
            frames.append({})
            kept.append(raw)
            continue
        if line.startswith('}'):
            if frames:
                frames.pop()
            kept.append(raw)
            continue
        match = re.match(r'^([A-Za-z_][\w,.\-+#]*)\s*=', line)
        if match and frames:
            prop = match.group(1)
            if prop in frames[-1]:
                removed.append((number, prop, frames[-1][prop]))
                continue
            frames[-1][prop] = number
        kept.append(raw)
    if removed:
        path.write_text(''.join(kept))
        for number, prop, first in removed:
            print(f'{path}: dropped duplicate {prop} at line {number} (first at {first})')
    else:
        print(f'{path}: no duplicate properties')
PY

# onclite.dts repeats hardware the SoC feed already describes under /soc
# (mmc@07824000 and watchdog@0b017000). dtc rejects the shared label and the
# duplicate nodes would register twice at boot, so fold each root-level copy
# into the /soc node it duplicates: keep the board-specific properties, drop
# compatible/reg (the feed supplies them), and emit an "&label { ... }" merge.
log "merging duplicate device-tree nodes into the SoC node"
python3 - <<'PY'
import re
from pathlib import Path

feeds = list(Path('out/feeds').glob('UniXNU-msm8953-common*/dts/msm8953.dtsi'))
if not feeds:
    raise SystemExit('msm8953.dtsi not found under out/feeds; check that fetch ran')

# Map every direct child of /soc to its label, e.g. mmc@07824000 -> sdc1.
soc_children = {}
stack = []
for line in feeds[0].read_text().splitlines():
    text = re.sub(r'//.*$', '', line).strip()
    if not text:
        continue
    match = re.match(r'^(?:([A-Za-z_][\w]*):\s*)?([A-Za-z_][\w@,.\-+]*)\s*\{\s*$', text)
    if match:
        stack.append((match.group(1), match.group(2)))
        continue
    if text.startswith('}') and stack:
        label, name = stack.pop()
        if '/'.join(entry[1] for entry in stack) == 'soc' and label:
            soc_children[name] = label

dts_path = Path('../UniXNU-onclite/dts/onclite.dts')
lines = dts_path.read_text().splitlines(keepends=True)
kept_lines, merges, index, level, converted = [], [], 0, 0, []

while index < len(lines):
    raw = lines[index]
    text = re.sub(r'//.*$', '', raw).strip()

    info = None
    if re.match(r'^/\s*\{\s*$', text):
        info = (None, '/')
    else:
        match = re.match(r'^(?:([A-Za-z_][\w]*):\s*)?([A-Za-z_][\w@,.\-+]*)\s*\{\s*$', text)
        if match:
            info = (match.group(1), match.group(2))

    if level == 1 and info and info[1] in soc_children:
        label = soc_children[info[1]]
        body, depth, cursor = [], 1, index + 1
        while cursor < len(lines) and depth > 0:
            candidate = lines[cursor]
            depth += candidate.count('{') - candidate.count('}')
            if depth == 0:
                break
            body.append(candidate)
            cursor += 1
        # compatible/reg come from the feed; everything else is board-specific.
        extra = [line for line in body
                 if not re.match(r'^\s*(compatible|reg)\s*=', line)]
        # "&label { ... }" is a top-level construct, so these blocks are
        # collected and appended after the root node rather than left in place.
        merges.append(f'&{label} {{\n' + ''.join(extra) + '};\n')
        converted.append(f'{info[1]} -> &{label}')
        index = cursor + 1
        continue

    if info:
        level += 1
    elif text.startswith('}'):
        level -= 1
    kept_lines.append(raw)
    index += 1

if converted:
    trailing = '' if kept_lines[-1].endswith('\n') else '\n'
    dts_path.write_text(''.join(kept_lines) + trailing + '\n' + '\n'.join(merges))
    print('merged into /soc: ' + ', '.join(converted))
else:
    print('no duplicate root nodes to merge')
PY

# The root node declares no #address-cells/#size-cells, so UniXNU's FDT
# reader falls back to 2 address + 1 size cells and rejects every root-level
# reg (memory@0 is <0 0x40000000 0 0xC0000000>, four cells). Declare <2>/<2>
# on the root so those registers parse; skip if it is already declared.
log "declaring root address/size cells"
python3 - <<'PY'
import re
from pathlib import Path

p = Path('../UniXNU-onclite/dts/onclite.dts')
lines = p.read_text().splitlines(keepends=True)

# Look only at the root node's own property block (before its first child).
root_start = None
for index, raw in enumerate(lines):
    if re.match(r'^/\s*\{\s*$', re.sub(r'//.*$', '', raw).strip()):
        root_start = index
        break
if root_start is None:
    raise SystemExit('root node not found in onclite.dts')

already = False
for raw in lines[root_start + 1:]:
    text = re.sub(r'//.*$', '', raw).strip()
    if not text:
        continue
    if re.match(r'^(?:[A-Za-z_][\w]*:\s*)?[A-Za-z_][\w@,.\-+]*\s*\{\s*$', text):
        break            # first child node: root's own properties ended
    if text.startswith('#address-cells') or text.startswith('#size-cells'):
        already = True
        break

if already:
    print('root already declares #address-cells/#size-cells')
else:
    lines.insert(root_start + 1, '    #address-cells = <2>;\n')
    lines.insert(root_start + 2, '    #size-cells = <2>;\n')
    p.write_text(''.join(lines))
    print('declared #address-cells = <2>, #size-cells = <2> on the root node')
PY

# UniXNU's ADT builder wants /cpus as a direct child of the root node, each CPU
# reg as a single affinity cell, a timebase on the node, and (for more than one
# CPU) a /psci node. onclite.dts nests cpus under /soc, spreads every reg over
# four cells, and has neither a timebase nor a psci node.
log "moving the CPU description to the root node"
python3 - <<'PY'
import re
from pathlib import Path

TIMEBASE = 19200000          # MSM8953 APSS counter, the usual Qualcomm 19.2 MHz


def clean(line):
    return re.sub(r'//.*$', '', line).strip()


def opening(line):
    text = clean(line)
    if re.match(r'^/\s*\{\s*$', text):
        return (None, '/')
    match = re.match(r'^(?:([A-Za-z_][\w]*):\s*)?([A-Za-z_][\w@,.\-+]*)\s*\{\s*$', text)
    return (match.group(1), match.group(2)) if match else None


def block_end(lines, start):
    depth = 0
    for index in range(start, len(lines)):
        text = clean(lines[index])
        depth += text.count('{') - text.count('}')
        if depth == 0 and index > start:
            return index
    raise SystemExit('unbalanced braces around the cpus node')


def root_bounds(lines):
    for index, raw in enumerate(lines):
        if re.match(r'^/\s*\{\s*$', clean(raw)):
            return index, block_end(lines, index)
    raise SystemExit('root node not found in onclite.dts')


def direct_child(lines, start, end, name):
    depth = 1
    for index in range(start + 1, end):
        entry = opening(lines[index])
        if depth == 1 and entry and entry[1] == name:
            return index
        text = clean(lines[index])
        depth += text.count('{') - text.count('}')
    return None


path = Path('../UniXNU-onclite/dts/onclite.dts')
lines = path.read_text().splitlines(keepends=True)
root_start, root_end = root_bounds(lines)

if direct_child(lines, root_start, root_end, 'cpus') is not None:
    print('/cpus already sits directly under the root node')
else:
    start = next((index for index, raw in enumerate(lines)
                  if (opening(raw) or (None, None))[1] == 'cpus'), None)
    if start is None:
        raise SystemExit('no cpus node found in onclite.dts')
    end = block_end(lines, start)
    block = lines[start:end + 1]

    # cpus is the only content of its reference block; drop that wrapper too
    before = [i for i in range(start) if clean(lines[i])]
    after = [i for i in range(end + 1, len(lines)) if clean(lines[i])]
    first, last = start, end
    if (before and after
            and re.match(r'^&[A-Za-z_]\w*\s*\{\s*$', clean(lines[before[-1]]))
            and re.match(r'^\}\s*;?\s*$', clean(lines[after[0]]))):
        first, last = before[-1], after[0]
    kept = lines[:first] + lines[last + 1:]

    out, depth, cpus, timebase = [], 0, [], False
    for position, raw in enumerate(block):
        text = clean(raw)
        indent = re.match(r'^\s*', raw).group()
        entry = opening(raw)
        if position == 0:
            out.append(f'{indent}cpus {{\n')
            depth = 1
            continue
        if re.match(r'^#address-cells\s*=', text):
            out.append(f'{indent}#address-cells = <1>;\n')
            continue
        if re.match(r'^#size-cells\s*=', text):
            out.append(f'{indent}#size-cells = <0>;\n')
            if not timebase:
                out.append(f'{indent}timebase-frequency = <{TIMEBASE}>;\n')
                timebase = True
            continue
        if re.match(r'^timebase-frequency\s*=', text):
            out.append(f'{indent}timebase-frequency = <{TIMEBASE}>;\n')
            timebase = True
            continue
        if entry and depth == 1 and (entry[1] or '').startswith('cpu@'):
            cpus.append(entry[1])
            out.append(raw)
            depth += 1
            continue
        if re.match(r'^reg\s*=\s*<[^>]*>\s*;', text) and depth == 2 and cpus:
            affinity = int(cpus[-1].split('@', 1)[1], 0)
            out.append(f'{indent}reg = <0x{affinity:x}>;\n')
            continue
        out.append(raw)
        depth += text.count('{') - text.count('}')

    if not timebase:
        for index, raw in enumerate(out):
            if re.match(r'^\s*cpus\s*\{\s*$', clean(raw)):
                indent = re.match(r'^\s*', raw).group() + '    '
                out.insert(index + 1, f'{indent}timebase-frequency = <{TIMEBASE}>;\n')
                break

    addition = list(out)
    start2, end2 = root_bounds(kept)
    if len(cpus) > 1 and direct_child(kept, start2, end2, 'psci') is None:
        indent = re.match(r'^\s*', out[0]).group()
        addition += [f'{indent}psci {{\n',
                     f'{indent}    compatible = "arm,psci-1.0";\n',
                     f'{indent}    method = "smc";\n',
                     f'{indent}}};\n']

    path.write_text(''.join(kept[:end2] + addition + kept[end2:]))
    print(f'moved cpus to the root node: {len(cpus)} CPUs, '
          f'timebase-frequency {TIMEBASE}, psci {"added" if len(addition) > len(out) else "already present"}')
PY

# board.toml still ships two unfilled placeholders: [payload.adt] chip_id = "0"
# and root_match_volume_uuid = "REQUIRED_ROOT_VOLUME_UUID". The ADT generator
# rejects a zero chip ID ("Platform identity requires a nonzero u64 seed and u32
# chip ID") and uuid.UUID() rejects the placeholder. chip_id is the SoC msm-id,
# which the device DTB carries as qcom,msm-id: 0x2015d/0x1015d/0x15d share the
# low 16 bits 0x15d, and that is the value other MSM8953-class ports use. The
# volume UUID only matters once a real userdata image exists, so clear it
# instead of inventing one.
log "filling board.toml platform identity placeholders"
python3 - <<'PY'
import re
from pathlib import Path

path = Path('../UniXNU-onclite/board.toml')
text = path.read_text()
changes = []

match = re.search(r'^(\s*chip_id\s*=\s*)"([^"]*)"', text, re.M)
if not match:
    raise SystemExit('chip_id not found in board.toml')
if match.group(2).strip() in ('', '0'):
    text = text[:match.start()] + f'{match.group(1)}"0x15d"' + text[match.end():]
    changes.append('chip_id -> 0x15d')

match = re.search(r'^(\s*root_match_volume_uuid\s*=\s*)"([^"]*)"', text, re.M)
if match and not re.fullmatch(r'[0-9a-fA-F-]{32,36}', match.group(2)):
    text = text[:match.start()] + f'# {match.group(0).strip()}' + text[match.end():]
    changes.append('root_match_volume_uuid placeholder commented out')

if changes:
    path.write_text(text)
    print('; '.join(changes))
else:
    print('board.toml identity already usable')
PY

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
