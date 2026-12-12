#!/usr/bin/env python3
"""Register the LZMA guided-section decoder for the PrePi module.

DecompressFirstFv() runs in PrePi (PEI phase) and returned EFI_INVALID_PARAMETER
on onclite, which means no handler was registered for the LZMA guided section
that wraps the compressed main firmware volume. QcomCommonDsc.inc registers
LzmaCustomDecompressLib only for MdeModulePkg/Core/Dxe/DxeMain.inf, so DXE has
the decoder but PrePi does not.

This adds the NULL library instance to the PrePi component so its constructor
registers the LZMA (and CRC32) guided-section handlers before DecompressFirstFv
runs. The edit is anchored on the PrePi component block and is idempotent.

Run from the edk2-msm checkout. --revert restores the .bak copy.
"""
import re
import shutil
import sys
from pathlib import Path

TARGET = Path('Silicon/Qualcomm/QcomPkg/QcomCommonDsc.inc')
MARKER = 'PrePi keeps the LZMA decoder'

NEEDED = [
    # BASE type library: legal for a SEC module. Do not add
    # DxeCrc32GuidedSectionExtractLib here - it pulls in UefiBootServicesTableLib,
    # which edk2 refuses to consume from a SEC module (error 1001).
    'NULL|MdeModulePkg/Library/LzmaCustomDecompressLib/LzmaCustomDecompressLib.inf',
]


def patch():
    if not TARGET.is_file():
        sys.exit(f'{TARGET} not found; run this from the edk2-msm checkout')
    text = TARGET.read_text()

    if 'LzmaCustomDecompressLib' in text and re.search(
            r'PrePi\.inf\s*\{[^}]*LzmaCustomDecompressLib', text, re.S):
        print('PrePi already has the LZMA decoder, nothing to do')
        return

    pattern = re.compile(
        r'(?m)^([ \t]*)Silicon/Qualcomm/QcomPkg/PrePi/PrePi\.inf[ \t]*\{[ \t]*\n'
        r'([ \t]*)<LibraryClasses>[ \t]*\n'
    )
    hits = pattern.findall(text)
    if len(hits) != 1:
        sys.exit(f'PrePi component block matched {len(hits)} times, aborting (file untouched)')

    indent = hits[0][1]

    def build(match):
        head = match.group(0)
        added = ''.join(f'{indent}{line}\n' for line in NEEDED)
        return head + added

    text = pattern.sub(build, text, count=1)

    backup = TARGET.with_suffix(TARGET.suffix + '.bak')
    if not backup.exists():
        shutil.copyfile(TARGET, backup)
        print(f'backup: {backup}')
    TARGET.write_text(text)
    print(f'patched: {TARGET}')
    print('added for PrePi:')
    for line in NEEDED:
        print(f'  {line}')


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
