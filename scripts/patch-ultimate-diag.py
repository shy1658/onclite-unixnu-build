#!/usr/bin/env python3
"""One-shot full diagnostic: force WDT off / pet and dump state at key points.

freeze patch (b dead vectors) did not stop the reboot, so the reset is
hardware WDT (APCS re-enabled in DXE, or PMIC WDT). At every key point this:
  1) forces APCS WDT0 off (ctl=0) and pets it (RST=1), and
  2) prints WDT registers + a short location tag.
If the reboot is APCS WDT, output will now run to completion.

Anchors are stable original source lines (work with or without other
instrumentation). Idempotent via the UDIAG tag. Keeps .bak.
Run from the edk2-msm checkout.
"""
import shutil
import sys
from pathlib import Path

TAG = 'UDIAG'

# (relative path, needle on a unique line, location tag, placement)
JOBS = [
    ('Common/edk2/MdeModulePkg/Core/Dxe/DxeMain/DxeMain.c',
     '=== DXE CORE MAIN ENTRY', 'MAIN', 'after'),
    ('Common/edk2/MdeModulePkg/Core/Dxe/DxeMain/DxeMain.c',
     'enter memory-services', 'BEFMEM', 'before'),
    ('Common/edk2/MdeModulePkg/Core/Dxe/Gcd/Gcd.c',
     'CoreInitializeMemoryServices (', 'MEMENTER', 'funcopen'),
    ('Common/edk2/MdeModulePkg/Core/Dxe/Gcd/Gcd.c',
     'CoreDumpGcdMemorySpaceMap (TRUE);', 'GCDDUMP', 'before'),
    ('Common/edk2/MdeModulePkg/Core/Dxe/Gcd/Gcd.c',
     'CoreInitializeGcdServices (', 'GCDENTER', 'funcopen'),
    ('Common/edk2/MdeModulePkg/Core/Dxe/Mem/Page.c',
     'CoreAddMemoryDescriptor (', 'ADDDESC', 'funcopen'),
]


def probe(loc):
    return ('  *(volatile UINT32 *)0x0B017008 = 0; '
            '*(volatile UINT32 *)0x0B017004 = 1; '
            'DEBUG ((DEBUG_ERROR, "%s:%s ctl=0x%x sts=0x%x\\n", '
            '"' + TAG + '", "' + loc + '", '
            '*(volatile UINT32 *)0x0B017008, *(volatile UINT32 *)0x0B01700C));')


def find_func_open(lines, needle):
    for i, ln in enumerate(lines):
        if needle in ln:
            for j in range(i, min(i + 12, len(lines))):
                if lines[j].strip() == '{' or lines[j].strip().startswith('{'):
                    return j
    return None


def patch_file(rel, jobs):
    p = Path(rel)
    if not p.is_file():
        print(f'{rel}: FILE NOT FOUND')
        return 0
    text = p.read_text().replace('\r\n', '\n').replace('\r', '\n')
    if TAG in text:
        print(f'{rel}: already has {TAG}')
        return 0
    lines = text.split('\n')
    inserts = []
    for _rel, needle, loc, placement in jobs:
        hits = [i for i, ln in enumerate(lines) if needle in ln]
        if len(hits) != 1:
            print(f'  {loc}: needle matched {len(hits)}, skipped')
            continue
        i = hits[0]
        if placement == 'funcopen':
            i = find_func_open(lines, needle)
            if i is None:
                print(f'  {loc}: func open not found, skipped')
                continue
        pos = i + 1 if placement == 'after' else i
        inserts.append((pos, '  ' + probe(loc)))
        print(f'  {loc}: ok')
    if not inserts:
        return 0
    for pos, code in sorted(inserts, key=lambda x: -x[0]):
        lines.insert(pos, code)
    bak = p.with_suffix(p.suffix + '.bak')
    if not bak.exists():
        shutil.copyfile(p, bak)
        print(f'  backup: {bak}')
    p.write_text('\n'.join(lines))
    return len(inserts)


if __name__ == '__main__':
    total = 0
    for rel in sorted({j[0] for j in JOBS}):
        print(f'== {rel} ==')
        total += patch_file(rel, [j for j in JOBS if j[0] == rel])
    print(f'total insertions: {total}')
    if not total:
        sys.exit('nothing patched')
