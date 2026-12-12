#!/usr/bin/env python3
"""Keep the UEFI firmware device out of the PEI allocator's reach.

The onclite memory map describes the 32 MiB firmware device as

    {"UEFI FD", 0x9C000000, 0x02000000, AddMem, SYS_MEM, SYS_MEM_CAP, BsData, WRITE_BACK},

SYS_MEM expands to EFI_RESOURCE_SYSTEM_MEMORY, so the region is advertised as
ordinary system memory. MemoryPeim additionally builds an EfiBootServicesData
allocation HOB there, but PEI still hands out pages inside it: with the LZMA
fix in place DxeCore is loaded and the image buffer came back as 0x9D8C0000,
which sits in the middle of the running firmware. Copying a 2 MiB image over the
code that is executing stops the boot right there.

Changing the resource type to MEM_RES (EFI_RESOURCE_MEMORY_RESERVED) keeps the
region mapped with the same attributes while removing it from the free memory
pool. The MMU descriptor list is built from the same table, so the WRITE_BACK
attributes and the mapping itself are unchanged.

Run from the edk2-msm checkout. --revert restores the .bak copy.
"""
import re
import shutil
import sys
from pathlib import Path

TARGET = Path('Silicon/Qualcomm/msm8953/Library/PlatformMemoryMapLib/PlatformMemoryMapLib.c')

PATTERN = re.compile(
    r'(\{"UEFI FD",\s*0x9C000000,\s*0x02000000,\s*AddMem,\s*)SYS_MEM(\s*,\s*SYS_MEM_CAP,\s*BsData\s*,\s*WRITE_BACK\})'
)


def patch():
    if not TARGET.is_file():
        sys.exit(f'{TARGET} not found; run this from the edk2-msm checkout')
    text = TARGET.read_text()

    for line in text.splitlines():
        if '"UEFI FD"' in line and 'MEM_RES' in line:
            print('already reserved, nothing to do')
            return

    hits = PATTERN.findall(text)
    if len(hits) != 1:
        sys.exit(f'UEFI FD descriptor matched {len(hits)} times, aborting (file untouched)')

    text = PATTERN.sub(lambda m: m.group(1) + 'MEM_RES' + m.group(2), text, count=1)

    backup = TARGET.with_suffix(TARGET.suffix + '.bak')
    if not backup.exists():
        shutil.copyfile(TARGET, backup)
        print(f'backup: {backup}')
    TARGET.write_text(text)
    print(f'patched: {TARGET}')
    for line in text.splitlines():
        if '"UEFI FD"' in line:
            print(f'  now: {line.strip()}')


def revert():
    backup = TARGET.with_suffix(TARGET.suffix + '.bak')
    if not backup.is_file():
        sys.exit('no .bak copy to restore')
    shutil.copyfile(backup, TARGET)
    print(f'restored: {TARGET} from {backup}')


if __name__ == '__main__':
    if '--revert' in sys.argv:
        revert()
    else:
        patch()
