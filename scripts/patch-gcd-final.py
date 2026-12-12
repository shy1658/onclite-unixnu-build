#!/usr/bin/env python3
"""Final one-shot instrumentation of CoreInitializeMemoryServices.

Device reaches DxeMain, prints GCD markers up to call-add-descriptor, then
reboots with garbled serial output (buffer not flushed before reset). Short
markers (>m1..>m6) minimise serial drop. A marker is placed BEFORE and AFTER
CoreAddMemoryDescriptor so we can tell if the fault is inside that call.
BaseAddress/Length are dumped in a short form right after the HOB scan.

Covers CoreInitializeMemoryServices and CoreInitializeGcdServices.
Run from edk2-msm checkout. Keeps .bak; re-run is a no-op.
"""
import re
import shutil
import sys
from pathlib import Path

TARGET = Path('Common/edk2/MdeModulePkg/Core/Dxe/Gcd/Gcd.c')

# (function, anchor line unique in that function, replacement marker line)
MARKERS = [
    ('CoreInitializeMemoryServices', '  Hob.Raw = *HobStart;', '>m1'),
    ('CoreInitializeMemoryServices', '  CoreInitializePool ();', '>m2'),
    ('CoreInitializeMemoryServices',
     '  MinimalMemorySizeNeeded = MINIMUM_INITIAL_MEMORY_SIZE + CalculateTotalMemoryBinSizeNeeded ();', '>m3'),
    ('CoreInitializeMemoryServices',
     '  DEBUG ((DEBUG_INFO, "CoreInitializeMemoryServices:\\n"));', '>m4'),
    ('CoreInitializeMemoryServices', '  CoreAddMemoryDescriptor (', '>m5'),
    # right after the CoreAddMemoryDescriptor call, before *MemoryBaseAddress
    ('CoreInitializeMemoryServices', '  *MemoryBaseAddress = BaseAddress;', '>m6'),
    ('CoreInitializeGcdServices', '  CpuHob = GetFirstHob (EFI_HOB_TYPE_CPU);', '>g1'),
    ('CoreInitializeGcdServices', '  NewHobList = AllocateCopyPool (', '>g2'),
]

# Short numeric dump right before the CoreAddMemoryDescriptor call.
DUMP = ('DEBUG ((DEBUG_ERROR, ">B=%lx L=%lx M=%lx\\n", '
        '(UINT64)BaseAddress, (UINT64)Length, (UINT64)MinimalMemorySizeNeeded));')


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


def ins_before(text, fname, anchor, code):
    sp = func_span(text, fname)
    if sp is None:
        print(f'{fname}/{code[:8]}: FUNCTION NOT FOUND'); return text, False
    region = text[sp[0]:sp[1]]
    idx = region.find(anchor)
    if idx < 0:
        print(f'{fname}/{code[:8]}: NO MATCH'); return text, False
    if region.find(anchor, idx + 1) >= 0:
        print(f'{fname}/{code[:8]}: AMBIGUOUS'); return text, False
    abs_idx = sp[0] + idx
    ls = text.rfind('\n', 0, abs_idx) + 1
    prefix = text[ls:abs_idx]
    if prefix.strip():
        print(f'{fname}/{code[:8]}: ANCHOR NOT AT LINE START'); return text, False
    indent = re.match(r'[ \t]*', text[ls:]).group(0)
    text = text[:ls] + f'{indent}{code}\n' + text[ls:]
    print(f'{fname}: {code[:20]} ok')
    return text, True


if not TARGET.is_file():
    sys.exit(f'{TARGET} not found; run from edk2-msm checkout')
text = TARGET.read_text().replace('\r\n', '\n').replace('\r', '\n')
if '>m1' in text:
    sys.exit('already patched, nothing to do')

n = 0
for fname, anchor, marker in MARKERS:
    text, ok = ins_before(text, fname, anchor,
                          f'DEBUG ((DEBUG_ERROR, "{marker}\\n"));')
    n += 1 if ok else 0
text, ok = ins_before(text, 'CoreInitializeMemoryServices',
                      '  CoreAddMemoryDescriptor (', DUMP)
n += 1 if ok else 0

if not n:
    sys.exit('no anchors matched; file left untouched')

backup = TARGET.with_suffix(TARGET.suffix + '.bak')
if not backup.exists():
    shutil.copyfile(TARGET, backup)
    print(f'backup: {backup}')
TARGET.write_text(text)
print(f'patched: {TARGET} ({n} insertions)')
