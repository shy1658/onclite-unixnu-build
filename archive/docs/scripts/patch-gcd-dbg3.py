#!/usr/bin/env python3
"""Instrument Gcd.c init to pinpoint the DXE reboot in ONE build.

Covers CoreInitializeMemoryServices and CoreInitializeGcdServices.
Markers before each key step; last one printed identifies the fault.
Also dumps BaseAddress/Length. Keeps a .bak; re-run is a no-op.

Run from the edk2-msm checkout.
"""
import re
import shutil
import sys
from pathlib import Path

TARGET = Path('Common/edk2/MdeModulePkg/Core/Dxe/Gcd/Gcd.c')
MARK = 'GCD-DBG'

STAGES = [
    ('CoreInitializeMemoryServices', '  Hob.Raw = *HobStart;', 'mem-enter'),
    ('CoreInitializeMemoryServices', '  CoreInitializePool ();', 'pool-done'),
    ('CoreInitializeMemoryServices',
     '  MinimalMemorySizeNeeded = MINIMUM_INITIAL_MEMORY_SIZE + CalculateTotalMemoryBinSizeNeeded ();',
     'minsize-done'),
    ('CoreInitializeMemoryServices',
     '  DEBUG ((DEBUG_INFO, "CoreInitializeMemoryServices:\\n"));', 'hobscan-done'),
    ('CoreInitializeMemoryServices', '  CoreAddMemoryDescriptor (', 'call-add-descriptor'),
    ('CoreInitializeGcdServices', '  CpuHob = GetFirstHob (EFI_HOB_TYPE_CPU);', 'gcd-enter'),
    ('CoreInitializeGcdServices', '  NewHobList = AllocateCopyPool (', 'gcd-hobcopy'),
]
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


def line_start_in(region_abs_start, anchor_abs_idx, text):
    return text.rfind('\n', 0, anchor_abs_idx) + 1


if not TARGET.is_file():
    sys.exit(f'{TARGET} not found; run from edk2-msm checkout')

raw = TARGET.read_text()
# Normalize CRLF -> LF so line-start searches are correct.
text = raw.replace('\r\n', '\n').replace('\r', '\n')
if MARK in text:
    sys.exit('already patched, nothing to do')

n = 0
for fname, anchor, label in STAGES + [
        (f, a, '__dump__') for f, a, _ in DUMPS]:
    sp = func_span(text, fname)
    if sp is None:
        print(f'{fname}/{label}: FUNCTION NOT FOUND')
        continue
    region = text[sp[0]:sp[1]]
    idx = region.find(anchor)
    if idx < 0:
        print(f'{fname}/{label}: NO MATCH')
        continue
    if region.find(anchor, idx + 1) >= 0:
        print(f'{fname}/{label}: AMBIGUOUS, skipped')
        continue
    abs_idx = sp[0] + idx
    ls = line_start_in(sp[0], abs_idx, text)
    prefix = text[ls:abs_idx]
    if prefix.strip():
        print(f'{fname}/{label}: ANCHOR NOT AT LINE START (prefix={prefix!r}), skipped')
        continue
    indent = re.match(r'[ \t]*', text[ls:]).group(0)
    if label == '__dump__':
        code = DUMPS[0][2]
        ins = f'{indent}{code}\n'
    else:
        ins = f'{indent}DEBUG ((DEBUG_ERROR, "{MARK}: {label}\\n"));\n'
    text = text[:ls] + ins + text[ls:]
    print(f'{fname}/{label}: ok')
    n += 1

if not n:
    sys.exit('no anchors matched; file left untouched')

backup = TARGET.with_suffix(TARGET.suffix + '.bak')
if not backup.exists():
    shutil.copyfile(TARGET, backup)
    print(f'backup: {backup}')
TARGET.write_text(text)
print(f'patched: {TARGET} ({n} insertions)')
