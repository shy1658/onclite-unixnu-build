#!/usr/bin/env python3
"""Fix the DXE reboot: mMapStack[MAX_MAP_DEPTH=6] overflows during early init.

Evidence (boot-onclite(7)): CoreAddRange runs clean once (r0-r4), then on the
5th CoreAddMemoryDescriptor call it faults at r2, the write to
mMapStack[mMapDepth]. MAX_MAP_DEPTH is 6; mMapDepth accumulates because
ApplyMemoryProtectionPolicy -> CoreConvertPagesEx also writes mMapStack
without an intervening CoreFreeMemoryMapStack in this early phase. RELEASE
builds compile out the ASSERT(mMapDepth < MAX_MAP_DEPTH), so it overruns the
static array instead of trapping.

Fix: enlarge the static stack from 6 to 128 entries. 128 * sizeof(MEMORY_MAP)
is a few KB of .data, harmless. Run from edk2-msm checkout. Keeps .bak.
"""
import sys
from pathlib import Path

TARGET = Path('Common/edk2/MdeModulePkg/Core/Dxe/Mem/Page.c')
MARK = '#define MAX_MAP_DEPTH  128'

if not TARGET.is_file():
    sys.exit(f'{TARGET} not found; run from edk2-msm checkout')
text = TARGET.read_text().replace('\r\n', '\n').replace('\r', '\n')
if MARK in text:
    sys.exit('already patched, nothing to do')

old = '#define MAX_MAP_DEPTH  6'
count = text.count(old)
if count != 1:
    sys.exit(f'expected exactly one "{old}", found {count}')

text = text.replace(old, MARK, 1)

backup = TARGET.with_suffix(TARGET.suffix + '.bak')
if not backup.exists():
    import shutil
    shutil.copyfile(TARGET, backup)
    print(f'backup: {backup}')
TARGET.write_text(text)
print(f'patched: {TARGET}')
print('MAX_MAP_DEPTH: 6 -> 128')
