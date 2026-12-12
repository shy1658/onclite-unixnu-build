#!/usr/bin/env python3
"""Instrument Gcd.c init to pinpoint the DXE reboot in ONE build.

Covers BOTH functions DxeMain calls back-to-back:
  * CoreInitializeMemoryServices  (device currently faults here)
  * CoreInitializeGcdServices     (the very next step)

A marker goes before each key step; the last one printed identifies the
failing call. Also dumps BaseAddress/Length. RELEASE builds compile out
ASSERT(), so bad values just fault silently.

Run from the edk2-msm checkout. Keeps a .bak; re-run is a no-op.
"""
import re
import shutil
import sys
from pathlib import Path

TARGET = Path('Common/edk2/MdeModulePkg/Core/Dxe/Gcd/Gcd.c')
MARK = 'GCD-DBG'

# (function, anchor line unique inside that function, label)
STAGES = [
    ('CoreInitializeMemoryServices', '  Hob.Raw = *HobStart;', 'mem-enter'),
    ('CoreInitializeMemoryServices', '  CoreInitializePool ();', 'pool-done'),
    ('CoreInitializeMemoryServices',
     '  MinimalMemorySizeNeeded = MINIMUM_INITIAL_MEMORY_SIZE + CalculateTotalMemoryBinSizeNeeded ();',
     'minsize-done'),
    ('CoreInitializeMemoryServices',
     '  DEBUG ((DEBUG_INFO, "CoreInitializeMemoryServices:\\n"));', 'hobscan-done'),
    ('CoreInitializeMemoryServices',
     '  CoreAddMemoryDescriptor (', 'call-add-descriptor'),
    ('CoreInitializeGcdServices',
     '  CpuHob = GetFirstHob (EFI_HOB_TYPE_CPU);', 'gcd-enter'),
    ('CoreInitializeGcdServices',
     '  NewHobList = AllocateCopyPool (', 'gcd-hobcopy'),
]

# Extra diagnostic line before an anchor (function, anchor, code).
DUMPS = [
    ('CoreInitializeMemoryServices', '  CoreAddMemoryDescriptor (',
     'DEBUG ((DEBUG_ERROR, "%s: FINAL base=0x%lx len=0x%lx min=0x%lx\\n", '
     '"GCD-DBG", (UINT64)BaseAddress, (UINT64)Length, (UINT64)MinimalMemorySizeNeeded));'),
]


def func_span(text, name):
    start = text.find(name + ' (')
    if start < 0:
        return None
    bo = text.find('{', start)
    depth = 0
    for i in range(bo, len(text)):
        if text[i] == '{':
            depth += 1
        elif text[i] == '}':
            depth -= 1
            if depth == 0:
                return (start, i)
    return None


if not TARGET.is_file():
    sys.exit(f'{TARGET} not found; run from edk2-msm checkout')
text = TARGET.read_text()
if MARK in text:
    sys.exit('already patched, nothing to do')

edits = []
for fname, anchor, label in STAGES:
    sp = func_span(text, fname)
    if sp is None:
        print(f'{fname}/{label}: FUNCTION NOT FOUND')
        continue
    fbody = text[sp[0]:sp[1]]
    idx = fbody.find(anchor)
    if idx < 0:
        print(f'{fname}/{label}: NO MATCH')
        continue
    if fbody.find(anchor, idx + 1) >= 0:
        print(f'{fname}/{label}: AMBIGUOUS, skipped')
        continue
    line_start = fbody.rfind('\n', 0, idx) + 1
    indent = re.match(r'[ \t]*', fbody[line_start:]).group(0)
    dbg = f'{indent}DEBUG ((DEBUG_ERROR, "{MARK}: {label}\\n"));\n'
    edits.append((sp[0] + line_start, dbg))
    print(f'{fname}/{label}: ok')

for fname, anchor, code in DUMPS:
    sp = func_span(text, fname)
    if sp is None:
        continue
    fbody = text[sp[0]:sp[1]]
    idx = fbody.find(anchor)
    if idx < 0:
        print(f'{fname}/dump: NO MATCH')
        continue
    line_start = fbody.rfind('\n', 0, idx) + 1
    indent = re.match(r'[ \t]*', fbody[line_start:]).group(0)
    edits.append((sp[0] + line_start, f'{indent}{code}\n'))
    print(f'{fname}/dump: ok')

if not edits:
    sys.exit('no anchors matched; file left untouched')

out = text
for pos, ins in sorted(edits):
    out = out[:pos] + ins + out[pos:]

backup = TARGET.with_suffix(TARGET.suffix + '.bak')
if not backup.exists():
    shutil.copyfile(TARGET, backup)
    print(f'backup: {backup}')
TARGET.write_text(out)
print(f'patched: {TARGET} ({len(edits)} insertions)')
