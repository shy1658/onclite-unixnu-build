#!/usr/bin/env python3
"""Instrument PrePiLib's DXE core loader for the onclite bring-up.

Two changes to Common/edk2/EmbeddedPkg/Library/PrePiLib/PrePiLib.c:

1. AllocateCodePages currently frees the pages and returns NULL when the
   matching memory-allocation HOB is not found. In a RELEASE build both
   ASSERTs on that path are compiled out, so the caller stores NULL in
   ImageContext.ImageAddress and PeCoffLoaderLoadImage writes to address 0:
   a silent data abort that resets the device. Keep the pages instead.
2. Print progress after each step of LoadPeCoffImage so the on-screen console
   shows exactly which step fails.

Every replacement must match exactly once; otherwise nothing is written.
Run with --revert to restore the .bak copy.
"""
import re
import shutil
import sys
from pathlib import Path

TARGET = Path('Common/edk2/EmbeddedPkg/Library/PrePiLib/PrePiLib.c')
MARKER = 'PREPI-DBG'


def patch():
    if not TARGET.is_file():
        sys.exit(f'{TARGET} not found; run this from the edk2-msm checkout after submodules are initialised')
    source = TARGET.read_text()
    if MARKER in source:
        print('already patched, nothing to do')
        return
    backup = TARGET.with_suffix(TARGET.suffix + '.bak')
    if not backup.exists():
        shutil.copyfile(TARGET, backup)
        print(f'backup: {backup}')

    text = source

    def replace(pattern, build, label):
        nonlocal text
        rx = re.compile(pattern, re.S)
        hits = rx.findall(text)
        if len(hits) != 1:
            sys.exit(f'{label}: pattern matched {len(hits)} times, aborting (file untouched)')
        text = rx.sub(lambda m: build(m), text, count=1)
        print(f'{label}: ok')

    replace(
        r'[ \t]*ASSERT \(FALSE\);[ \t]*\n[ \t]*FreePages \(Alloc, Pages\);[ \t]*\n[ \t]*return NULL;',
        lambda m: (
            '\n  DEBUG ((DEBUG_ERROR, "PREPI-DBG: code-page HOB lookup failed, KEEPING %p\\n", Alloc));\n'
            '  return Alloc;'
        ),
        'AllocateCodePages keeps its pages',
    )

    replace(
        r'(PeCoffLoaderGetImageInfo \(&ImageContext\);)[ \t]*\n([ \t]*)ASSERT_EFI_ERROR \(Status\);',
        lambda m: (
            f'{m.group(1)}\n{m.group(2)}ASSERT_EFI_ERROR (Status);\n'
            f'{m.group(2)}DEBUG ((DEBUG_ERROR, "PREPI-DBG: image info ok, size 0x%lx\\n", '
            '(UINT64)ImageContext.ImageSize));'
        ),
        'print image size',
    )

    replace(
        r'(ImageContext\.ImageAddress = \(EFI_PHYSICAL_ADDRESS\)\(UINTN\)Buffer;)',
        lambda m: m.group(1) + '\n  DEBUG ((DEBUG_ERROR, "PREPI-DBG: image buffer at %p\\n", Buffer));',
        'print image buffer',
    )

    replace(
        r'(PeCoffLoaderLoadImage \(&ImageContext\);)[ \t]*\n([ \t]*)ASSERT_EFI_ERROR \(Status\);',
        lambda m: (
            f'{m.group(1)}\n{m.group(2)}ASSERT_EFI_ERROR (Status);\n'
            f'{m.group(2)}DEBUG ((DEBUG_ERROR, "PREPI-DBG: load image ok\\n"));'
        ),
        'print load ok',
    )

    replace(
        r'(PeCoffLoaderRelocateImage \(&ImageContext\);)[ \t]*\n([ \t]*)ASSERT_EFI_ERROR \(Status\);',
        lambda m: (
            f'{m.group(1)}\n{m.group(2)}ASSERT_EFI_ERROR (Status);\n'
            f'{m.group(2)}DEBUG ((DEBUG_ERROR, "PREPI-DBG: relocate ok, entry 0x%lx\\n", '
            '(UINT64)ImageContext.EntryPoint));'
        ),
        'print relocate ok',
    )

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
