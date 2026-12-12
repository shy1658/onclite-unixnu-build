#!/usr/bin/env python3
"""Instrument the PE/COFF section loader so the onclite reboot is explainable.

Observed on the device (edk2-msm, msm8953, RELEASE build):

    DecompressFirstFv Out: Success
    LoadDxeCoreFromFv In
    PREPI-DBG: image info returned Success, size 0x22000
    PREPI-DBG: image buffer at BA905000
    <device reboots in a loop>

The last line comes from PrePiLib.c, right before PeCoffLoaderLoadImage() is
entered, so the fault happens while the PE sections are copied out of the
firmware volume into that buffer.

This adds prints to Common/edk2/MdePkg/Library/BasePeCoffLib/BasePeCoff.c:

  * the source handle (the pointer into the decompressed FV that the image is
    read from) and the destination buffer, so an overlap between the two
    becomes visible,
  * the PE header fields that drive the copy (section count, SizeOfImage,
    SizeOfHeaders, magic),
  * one line per section with the raw values and the computed load address,
  * the status returned by the read callback.

Together they distinguish the two candidate causes:

  * the destination buffer overlaps the source image in the FV -> the copy
    destroys the bytes it is about to read,
  * one section has a bogus VirtualAddress / SizeOfRawData -> the read or the
    write leaves the mapped range and the MMU aborts.

Run from the edk2-msm checkout. --revert restores the .bak copy.
"""
import re
import shutil
import sys
from pathlib import Path

TARGET = Path('Common/edk2/MdePkg/Library/BasePeCoffLib/BasePeCoff.c')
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
        sys.exit(f'{TARGET} not found; run this from the edk2-msm checkout '
                 'after its submodules are initialised')

    text = TARGET.read_text()
    if MARKER in text:
        print('already patched, nothing to do')
        return

    failures = []

    def insert_after(anchor, payload, label, needle):
        nonlocal text
        rx = re.compile(anchor, re.M)
        hits = rx.findall(text)
        if len(hits) != 1:
            failures.append((label, len(hits)))
            show_context(text, needle)
            return
        text = rx.sub(lambda m: m.group(0) + payload(m.group(1)), text, count=1)
        print(f'{label}: ok')

    # 1) source handle vs destination buffer, plus the PE header fields that
    #    the copy loop relies on.
    insert_after(
        r'(?m)^([ \t]*)CopyMem \(&CheckContext, ImageContext, sizeof \(PE_COFF_LOADER_IMAGE_CONTEXT\)\);$',
        lambda indent: (
            '\n' + indent + 'DEBUG ((DEBUG_ERROR, "PREPI-DBG: src handle=0x%lx -> dst buffer=0x%lx, '
            'image size=0x%lx, hdr size=0x%x\\n",\n' +
            indent + '  (UINT64)(UINTN)ImageContext->Handle, (UINT64)ImageContext->ImageAddress, '
            '(UINT64)ImageContext->ImageSize, ImageContext->SizeOfHeaders));'),
        'print source and destination',
        'CopyMem (&CheckContext, ImageContext',
    )

    # 2) section count, as claimed by the PE header
    insert_after(
        r'(?m)^([ \t]*)NumberOfSections = \(UINTN\)\(Hdr\.Pe32->FileHeader\.NumberOfSections\);$',
        lambda indent: (
            '\n' + indent + 'DEBUG ((DEBUG_ERROR, "PREPI-DBG: PE hdr ok, sections=%d, image size=0x%lx, '
            'hdr size=0x%x, magic=0x%x\\n",\n' +
            indent + '  NumberOfSections, (UINT64)ImageContext->ImageSize, ImageContext->SizeOfHeaders, '
            'Hdr.Pe32->OptionalHeader.Magic));'),
        'print PE header info',
        'NumberOfSections = (UINTN)(Hdr.Pe32->FileHeader.NumberOfSections);',
    )

    # 3) one line per section, before anything is copied. The file has two
    #    identical for-loops: PeCoffLoaderGetPeHeader reads section headers,
    #    PeCoffLoaderLoadImage copies them. A lookahead on the comment that
    #    only follows the LoadImage loop keeps this anchor unique.
    insert_after(
        r'(?m)^([ \t]*)for \(Index = 0; Index < NumberOfSections; Index\+\+\) \{$'
        r'(?=\n[ \t]*//\n[ \t]*// Read the section)',
        lambda indent: (
            '\n' + indent + 'DEBUG ((DEBUG_ERROR, "PREPI-DBG: sec %d: va=0x%x raw=0x%x virt=0x%x '
            'ptr=0x%x\\n",\n' +
            indent + '  Index, Section->VirtualAddress, Section->SizeOfRawData, '
            'Section->Misc.VirtualSize, Section->PointerToRawData));'),
        'print each section',
        '// Read the section',
    )

    # 4) the address the section is copied to, and how many bytes are read
    insert_after(
        r'(?m)^([ \t]*)End  = PeCoffLoaderImageAddress \(ImageContext, Section->VirtualAddress \+ Section->Misc\.VirtualSize - 1, TeStrippedOffset\);$',
        lambda indent: (
            '\n' + indent + 'DEBUG ((DEBUG_ERROR, "PREPI-DBG: sec %d: base=0x%lx end=0x%lx, copy %lu bytes '
            'from src+0x%x\\n",\n' +
            indent + '  Index, (UINT64)(UINTN)Base, (UINT64)(UINTN)End, (UINT64)Size, '
            'Section->PointerToRawData));'),
        'print section target address',
        'End  = PeCoffLoaderImageAddress (ImageContext',
    )

    # 5) the result of the read callback: anchored on the ImageRead call that
    #    precedes it, because "if (RETURN_ERROR (Status)) {" occurs twice in
    #    this function.
    insert_after(
        r'(?m)^([ \t]*)Status = ImageContext->ImageRead \(\n'
        r'[ \t]*ImageContext->Handle,\n'
        r'[ \t]*Section->PointerToRawData - TeStrippedOffset,\n'
        r'[ \t]*&Size,\n'
        r'[ \t]*Base\n'
        r'[ \t]*\);$',
        lambda indent: (
            '\n' + indent + 'DEBUG ((DEBUG_ERROR, "PREPI-DBG: sec %d read returned %r, copied %lu bytes\\n", '
            'Index, Status, (UINT64)Size));'),
        'print read status',
        'Section->PointerToRawData - TeStrippedOffset,',
    )

    # 6) all sections copied
    insert_after(
        r'(?m)^([ \t]*)Section \+= 1;$',
        lambda indent: (
            '\n' + indent + 'DEBUG ((DEBUG_ERROR, "PREPI-DBG: sec %d copied\\n", Index));'),
        'print section done',
        'Section += 1;',
    )

    # 7) the zero fill of the virtual tail. The buffer was allocated with
    #    EFI_SIZE_TO_PAGES(ImageSize) pages, so anything written past
    #    ImageAddress + ALIGN(ImageSize, 0x1000) leaves the allocation and
    #    the MMU aborts. Print both ends so an overflow is visible.
    insert_after(
        r'(?m)^([ \t]*)ZeroMem \(Base \+ Size, Section->Misc\.VirtualSize - Size\);$',
        lambda indent: (
            '\n' + indent + 'DEBUG ((DEBUG_ERROR, "PREPI-DBG: sec %d zero fill: 0x%lx..0x%lx, '
            'buffer ends at 0x%lx\\n",\n' +
            indent + '  Index, (UINT64)(UINTN)(Base + Size),\n' +
            indent + '  (UINT64)(UINTN)(Base + Size + Section->Misc.VirtualSize - Size),\n' +
            indent + '  (UINT64)(ImageContext->ImageAddress + '
            '((ImageContext->ImageSize + 0xFFF) & ~(UINT64)0xFFF))));'),
        'print zero fill range',
        'ZeroMem (Base + Size, Section->Misc.VirtualSize - Size);',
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
