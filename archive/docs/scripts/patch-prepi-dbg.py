#!/usr/bin/env python3
"""Instrument PrePiLib's DXE core loader for the onclite bring-up.

Two changes to Common/edk2/EmbeddedPkg/Library/PrePiLib/PrePiLib.c:

1. AllocateCodePages frees the pages and returns NULL when the matching memory
   allocation HOB is not found. In a RELEASE build both ASSERTs on that path are
   compiled out, so the caller stores NULL in ImageContext.ImageAddress and
   PeCoffLoaderLoadImage writes to address 0: a silent data abort that resets
   the device. Keep the pages instead.
2. Print the result of every step in LoadPeCoffImage, right after the call that
   performs it, so the on-screen console shows which step fails.

Insertions anchor on the call/statement line only, never on neighbouring lines,
so blank lines or comments in between cannot break the match. When a pattern is
missing the script prints the surrounding source and leaves the file untouched.
Run with --revert to restore the .bak copy.
"""
import re
import shutil
import sys
from pathlib import Path

TARGET = Path('Common/edk2/EmbeddedPkg/Library/PrePiLib/PrePiLib.c')
MARKER = 'PREPI-DBG'


def show_context(text, needle, radius=6):
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if needle in line:
            low = max(0, index - radius)
            high = min(len(lines), index + radius + 1)
            print(f'--- context around "{needle}" (line {index + 1}) ---')
            for number in range(low, high):
                print(f'{number + 1:5}: {lines[number]}')
            return
    print(f'--- "{needle}" not present at all ---')


def patch():
    if not TARGET.is_file():
        sys.exit(f'{TARGET} not found; run this from the edk2-msm checkout after its submodules are initialised')

    source = TARGET.read_text()
    if MARKER in source:
        print('already patched, nothing to do')
        return

    text = source
    failures = []

    def insert_after(anchor_pattern, payload, label, needle):
        nonlocal text
        rx = re.compile(anchor_pattern)
        hits = rx.findall(text)
        if len(hits) != 1:
            failures.append((label, len(hits)))
            show_context(text, needle)
            return
        text = rx.sub(lambda m: m.group(0) + payload(m.group(1)), text, count=1)
        print(f'{label}: ok')

    # 1) keep the code pages when the memory allocation HOB cannot be located
    loose = re.compile(r'ASSERT \(FALSE\);.*?FreePages \(Alloc, Pages\);.*?return NULL;', re.S)
    hits = loose.findall(text)
    if len(hits) == 1:
        text = loose.sub(
            lambda m: ('DEBUG ((DEBUG_ERROR, "PREPI-DBG: code-page HOB lookup failed, KEEPING %p\\n", Alloc));\n'
                       '  return Alloc;'),
            text, count=1)
        print('AllocateCodePages keeps its pages: ok')
    else:
        failures.append(('AllocateCodePages keeps its pages', len(hits)))
        show_context(text, 'FreePages (Alloc')

    # 2) result of PeCoffLoaderGetImageInfo
    insert_after(
        r'(?m)^([ \t]*)Status = PeCoffLoaderGetImageInfo \(&ImageContext\);$',
        lambda indent: ('\n' + indent + 'DEBUG ((DEBUG_ERROR, "PREPI-DBG: image info returned %r, size 0x%lx\\n", '
                        'Status, (UINT64)ImageContext.ImageSize));'),
        'print image info result',
        'PeCoffLoaderGetImageInfo',
    )

    # 3) where the image buffer landed
    insert_after(
        r'(?m)^([ \t]*)ImageContext\.ImageAddress = \(EFI_PHYSICAL_ADDRESS\)\(UINTN\)Buffer;$',
        lambda indent: ('\n' + indent + 'DEBUG ((DEBUG_ERROR, "PREPI-DBG: image buffer at %p\\n", Buffer));'),
        'print image buffer',
        'ImageContext.ImageAddress =',
    )

    # 4) result of PeCoffLoaderLoadImage
    insert_after(
        r'(?m)^([ \t]*)Status = PeCoffLoaderLoadImage \(&ImageContext\);$',
        lambda indent: ('\n' + indent + 'DEBUG ((DEBUG_ERROR, "PREPI-DBG: load image returned %r\\n", Status));'),
        'print load result',
        'PeCoffLoaderLoadImage',
    )

    # 5) result of PeCoffLoaderRelocateImage
    insert_after(
        r'(?m)^([ \t]*)Status = PeCoffLoaderRelocateImage \(&ImageContext\);$',
        lambda indent: ('\n' + indent + 'DEBUG ((DEBUG_ERROR, "PREPI-DBG: relocate returned %r, entry 0x%lx\\n", '
                        'Status, (UINT64)ImageContext.EntryPoint));'),
        'print relocate result',
        'PeCoffLoaderRelocateImage',
    )

    if failures:
        print('\nsome patterns did not match, file left untouched:')
        for label, count in failures:
            print(f'  - {label}: matched {count}')
        sys.exit(1)

    backup = TARGET.with_suffix(TARGET.suffix + '.bak')
    if not backup.exists():
        shutil.copyfile(TARGET, backup)
        print(f'backup: {backup}')
    TARGET.write_text(text)
    print(f'patched: {TARGET}')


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
