#!/usr/bin/env python3
"""Pinpoint the exact faulting statement inside CoreAddRange.

Device: >m5, >B=A0001000 L=1A904000 M=8E4000, >p1, then reboot.
So it faults inside CoreAddRange (between CoreAcquireMemoryLock and
CoreReleaseMemoryLock). This adds short markers around each statement:
  >r1  CoreNotifySignalList done
  >r2  merge loop entered
  >r3  merge loop done
  >r4  mMapStack write done
  >r5  InsertTailList done
Run from edk2-msm checkout. Keeps .bak; re-run is a no-op.
"""
import re
import shutil
import sys
from pathlib import Path

TARGET = Path('Common/edk2/MdeModulePkg/Core/Dxe/Mem/Page.c')

# anchor line (unique in CoreAddRange) -> marker placed BEFORE it
MARKERS = [
    ('  //', '>r0'),  # placeholder, replaced below with specific anchors
]

ANCHORS = [
    ('  CoreNotifySignalList (&gEfiEventMemoryMapChangeGuid);', '>r0'),
    ('  Link = gMemoryMap.ForwardLink;', '>r1'),
    ('  mMapStack[mMapDepth].Signature    = MEMORY_MAP_SIGNATURE;', '>r2'),
    ('  InsertTailList (&gMemoryMap, &mMapStack[mMapDepth].Link);', '>r3'),
    ('  mMapDepth += 1;', '>r4'),
]


def func_span(text, name):
    s = text.find(name + ' (')
    if s < 0:
        return None
    bo = text.find('{', s)
    d = 0
    for i in range(bo, len(text)):
        if text[i] == '{':
            d += 1
        elif text[i] == '}':
            d -= 1
            if d == 0:
                return (s, i)
    return None


if not TARGET.is_file():
    sys.exit(f'{TARGET} not found; run from edk2-msm checkout')
text = TARGET.read_text().replace('\r\n', '\n').replace('\r', '\n')
if '>r0' in text or '>addrange' in text:
    sys.exit('already patched, nothing to do')

sp = func_span(text, 'CoreAddRange')
if sp is None:
    sys.exit('CoreAddRange not found')
region = text[sp[0]:sp[1]]

n = 0
for anchor, marker in ANCHORS:
    idx = region.find(anchor)
    if idx < 0:
        print(f'{marker}: NO MATCH ({anchor[:30]})')
        continue
    if region.find(anchor, idx + 1) >= 0:
        print(f'{marker}: AMBIGUOUS, skip')
        continue
    abs_idx = sp[0] + idx
    ls = text.rfind('\n', 0, abs_idx) + 1
    if text[ls:abs_idx].strip():
        print(f'{marker}: NOT AT LINE START, skip')
        continue
    indent = re.match(r'[ \t]*', text[ls:]).group(0)
    text = text[:ls] + f'{indent}DEBUG ((DEBUG_ERROR, "{marker}\\n"));\n' + text[ls:]
    # refresh region span since text grew
    sp = func_span(text, 'CoreAddRange')
    region = text[sp[0]:sp[1]]
    print(f'{marker}: ok')
    n += 1

# add a sentinel comment so re-run is detected even if markers get stripped
if n:
    text = text.replace('CoreAddRange (', 'CoreAddRange (  // >addrange', 1)

if not n:
    sys.exit('no anchors matched; file left untouched')

backup = TARGET.with_suffix(TARGET.suffix + '.bak')
if not backup.exists():
    shutil.copyfile(TARGET, backup)
    print(f'backup: {backup}')
TARGET.write_text(text)
print(f'patched: {TARGET} ({n} insertions)')
