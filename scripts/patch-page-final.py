#!/usr/bin/env python3
"""Instrument CoreAddMemoryDescriptor to find the fault inside it.

Device prints >m5 then >B=A0001000 L=1A904000 M=8E4000 but never >m6, so
the fault is inside CoreAddMemoryDescriptor(). This adds short markers:
  >p1  entered (past page-align/type checks)
  >p2  after CoreAddRange / CoreFreeMemoryMapStack
  >p3  after ApplyMemoryProtectionPolicy
  >p4  inside the memory-bin loop (per type)
  >p5  after CoreAllocatePages for a bin
  >p6  at function end
Also dumps the bin Type and page count before each allocate.

Run from edk2-msm checkout. Keeps .bak; re-run is a no-op.
"""
import re
import shutil
import sys
from pathlib import Path

TARGET = Path('Common/edk2/MdeModulePkg/Core/Dxe/Mem/Page.c')

MARKERS = [
    ('  CoreAcquireMemoryLock ();', '>p1'),
    ('  CoreReleaseMemoryLock ();', '>p2'),
    ('  ApplyMemoryProtectionPolicy (', '>p3'),
    ('  for (Index = 0; gMemoryTypeInformation[Index].Type != EfiMaxMemoryType; Index++) {', '>p4'),
    ('      Status = CoreAllocatePages (', '>p5'),
]
# Dump bin type/pages right before the CoreAllocatePages call.
DUMP = ('DEBUG ((DEBUG_ERROR, ">T=%d P=%d\\n", '
        '(UINTN)Type, (UINTN)gMemoryTypeInformation[Index].NumberOfPages));')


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


def ins_before(text, anchor, code, func='CoreAddMemoryDescriptor'):
    sp = func_span(text, func)
    if sp is None:
        print(f'{func}: FUNCTION NOT FOUND'); return text, False
    region = text[sp[0]:sp[1]]
    idx = region.find(anchor)
    if idx < 0:
        print(f'{func}/{code[:8]}: NO MATCH'); return text, False
    if region.find(anchor, idx + 1) >= 0:
        print(f'{func}/{code[:8]}: AMBIGUOUS ({region.count(anchor)})'); return text, False
    abs_idx = sp[0] + idx
    ls = text.rfind('\n', 0, abs_idx) + 1
    if text[ls:abs_idx].strip():
        print(f'{func}/{code[:8]}: NOT AT LINE START'); return text, False
    indent = re.match(r'[ \t]*', text[ls:]).group(0)
    text = text[:ls] + f'{indent}{code}\n' + text[ls:]
    print(f'{func}: {code[:16]} ok')
    return text, True


if not TARGET.is_file():
    sys.exit(f'{TARGET} not found; run from edk2-msm checkout')
text = TARGET.read_text().replace('\r\n', '\n').replace('\r', '\n')
if '>p1' in text:
    sys.exit('already patched, nothing to do')

n = 0
for anchor, marker in MARKERS:
    text, ok = ins_before(text, anchor, f'DEBUG ((DEBUG_ERROR, "{marker}\\n"));')
    n += ok
text, ok = ins_before(text, '      Status = CoreAllocatePages (', DUMP)
n += ok

if not n:
    sys.exit('no anchors matched; file left untouched')

backup = TARGET.with_suffix(TARGET.suffix + '.bak')
if not backup.exists():
    shutil.copyfile(TARGET, backup)
    print(f'backup: {backup}')
TARGET.write_text(text)
print(f'patched: {TARGET} ({n} insertions)')
