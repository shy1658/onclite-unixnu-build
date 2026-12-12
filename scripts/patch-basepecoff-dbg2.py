#!/usr/bin/env python3
"""Instrument the PE/COFF section loader (v2: robust section-loop anchor).

Adds seven PREPI-DBG prints to
Common/edk2/MdePkg/Library/BasePeCoffLib/BasePeCoff.c so the onclite reboot
inside PeCoffLoaderLoadImage becomes observable.

v2 differs from v1 only in print #3: the "for (Index = 0; ...)" line appears
twice (PeCoffLoaderGetPeHeader reads headers, PeCoffLoaderLoadImage copies
sections). Instead of guessing from surrounding comments, this version
requires exactly two matches and picks the second one (LoadImage).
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

    def insert_after(anchor, payload, label, needle, nth=1, want=1):
        nonlocal text
        rx = re.compile(anchor, re.M)
        matches = list(rx.finditer(text))
        if len(matches) != want or len(matches) < nth:
            failures.append((label, len(matches)))
            show_context(text, needle)
            return
        m = matches[nth - 1]
        pos = m.end()
        text = text[:pos] + payload(m.group(1)) + text[pos:]
        print(f'{label}: ok (match {nth}/{len(matches)})')

    # 1) source handle vs destination buffer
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

    # 2) PE header fields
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

    # 3) one line per section. Two identical for-loops exist; take the SECOND
    #    (PeCoffLoaderLoadImage). The first is in PeCoffLoaderGetPeHeader.
    insert_after(
        r'(?m)^([ \t]*)for \(Index = 0; Index < NumberOfSections; Index\+\+\) \{$',
        lambda indent: (
            '\n' + indent + 'DEBUG ((DEBUG_ERROR, "PREPI-DBG: sec %d: va=0x%x raw=0x%x virt=0x%x '
            'ptr=0x%x\\n",\n' +
            indent + '  Index, Section->VirtualAddress, Section->SizeOfRawData, '
            'Section->Misc.VirtualSize, Section->PointerToRawData));'),
        'print each section',
        'for (Index = 0; Index < NumberOfSections; Index++) {',
        nth=2, want=2,
    )

    # 4) destination address and copy size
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

    # 5) read-callback result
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

    # 6) section done
    insert_after(
        r'(?m)^([ \t]*)Section \+= 1;$',
        lambda indent: (
            '\n' + indent + 'DEBUG ((DEBUG_ERROR, "PREPI-DBG: sec %d copied\\n", Index));'),
        'print section done',
        'Section += 1;',
    )

    # 7) zero fill of virtual tail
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
