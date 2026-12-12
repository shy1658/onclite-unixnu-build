#!/usr/bin/env python3
"""Insert stage markers into DxeMain.c right after the MAIN ENTRY print.

The device prints "=== DXE CORE MAIN ENTRY (Hob=A0000000) ===" then reboots,
so a fault occurs in one of the early DxeMain initialization calls. A marker
is placed BEFORE each call; the last marker printed tells us which call
faults. DEBUG_ERROR is used because that is what the existing MAIN ENTRY
print uses and it is visible on the device.

Run from the edk2-msm checkout. A .bak copy is kept; re-run is a no-op.
"""
import re
import shutil
import sys
from pathlib import Path

TARGET = Path('Common/edk2/MdeModulePkg/Core/Dxe/DxeMain/DxeMain.c')
MARK = 'DXE-DBG'

STAGES = [
    ('InitializeDebugAgent (DEBUG_AGENT_INIT_DXE_CORE, HobStart, NULL);', 'debug-agent'),
    ('CoreInitializeMemoryServices (&HobStart, &MemoryBaseAddress, &MemoryLength);', 'memory-services'),
    ('MemoryProfileInit (HobStart);', 'memory-profile'),
    ('gDxeCoreST = AllocateRuntimeCopyPool (sizeof (EFI_SYSTEM_TABLE), &mEfiSystemTableTemplate);', 'alloc-ST'),
    ('gDxeCoreRT = AllocateRuntimeCopyPool (sizeof (EFI_RUNTIME_SERVICES), &mEfiRuntimeServicesTableTemplate);', 'alloc-RT'),
    ('Status = CoreInitializeImageServices (HobStart);', 'image-services'),
    ('Status = CoreInitializeGcdServices (&HobStart, MemoryBaseAddress, MemoryLength);', 'gcd-services'),
    ('ProcessLibraryConstructorList (gDxeCoreImageHandle, gDxeCoreST);', 'library-ctors'),
]

if not TARGET.is_file():
    sys.exit(f'{TARGET} not found; run from the edk2-msm checkout')
text = TARGET.read_text()
if MARK in text:
    sys.exit('already patched, nothing to do')

out = text
matched = 0
for anchor, label in STAGES:
    rx = re.compile(r'(?m)^([ \t]*)' + re.escape(anchor) + r'$')
    m = rx.search(out)
    if not m:
        print(f'{label}: NO MATCH')
        continue
    indent = m.group(1)
    dbg = f'{indent}DEBUG ((DEBUG_ERROR, "{MARK}: enter {label}\\n"));\n'
    out = out[:m.start()] + dbg + out[m.start():]
    print(f'{label}: ok')
    matched += 1

if not matched:
    sys.exit('no anchors matched; file left untouched')

backup = TARGET.with_suffix(TARGET.suffix + '.bak')
if not backup.exists():
    shutil.copyfile(TARGET, backup)
    print(f'backup: {backup}')
TARGET.write_text(out)
print(f'patched: {TARGET}  (markers: {matched}/{len(STAGES)})')
