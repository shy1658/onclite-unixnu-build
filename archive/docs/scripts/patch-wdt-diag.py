#!/usr/bin/env python3
"""Print APCS watchdog register state along the DxeMain path.

freeze patch (b dead vectors) did not stop the reboot, so the reset is NOT a
CPU exception. This reads the APCS watchdog registers at two points to see if
the WDT is enabled/firing:
  ctl  @ 0x0B017008  (bit0 = enable)
  sts  @ 0x0B01700C
  bark @ 0x0B017010
  bite @ 0x0B017014
Anchors are matched by a UNIQUE substring within a line. Run from edk2-msm
checkout. Keeps .bak; re-run is a no-op.
"""
import re
import shutil
import sys
from pathlib import Path

DUMP = (
    '  DEBUG ((DEBUG_ERROR, "WDT-DBG: ctl=0x%x sts=0x%x bark=0x%x bite=0x%x\\n", '
    '*(volatile UINT32 *)0x0B017008, *(volatile UINT32 *)0x0B01700C, '
    '*(volatile UINT32 *)0x0B017010, *(volatile UINT32 *)0x0B017014));'
)

JOBS = [
    ('Common/edk2/MdeModulePkg/Core/Dxe/DxeMain/DxeMain.c',
     'DXE CORE MAIN ENTRY', 'dxe-main-entry'),
    ('Common/edk2/MdeModulePkg/Core/Dxe/Gcd/Gcd.c',
     'CoreDumpGcdIoSpaceMap (TRUE);', 'gcd-after-dump'),
]


def patch_one(path, needle, label):
    p = Path(path)
    if not p.is_file():
        print(f'{label}: FILE NOT FOUND ({path})')
        return False
    text = p.read_text().replace('\r\n', '\n').replace('\r', '\n')
    if 'WDT-DBG' in text:
        print(f'{label}: already patched')
        return False
    lines = text.split('\n')
    hits = [i for i, ln in enumerate(lines) if needle in ln]
    if len(hits) != 1:
        print(f'{label}: needle "{needle}" matched {len(hits)} lines, skipped')
        return False
    i = hits[0]
    indent = re.match(r'[ \t]*', lines[i]).group(0)
    lines.insert(i, indent + DUMP)
    bak = p.with_suffix(p.suffix + '.bak')
    if not bak.exists():
        shutil.copyfile(p, bak)
        print(f'{label}: backup {bak}')
    p.write_text('\n'.join(lines))
    print(f'{label}: ok (inserted before line {i+1})')
    return True


n = 0
for path, needle, label in JOBS:
    n += patch_one(path, needle, label)
print(f'done: {n} file(s) patched')
