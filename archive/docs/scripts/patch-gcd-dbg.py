#!/usr/bin/env python3
"""Instrument CoreInitializeMemoryServices to pinpoint the DXE reboot.

The device enters DxeMain, prints 'enter memory-services', then reboots, so
the fault is inside CoreInitializeMemoryServices(). RELEASE builds compile
out ASSERT(), so a bad BaseAddress/Length or a failed pool init just faults.

Markers are inserted BEFORE each key step; the last marker printed tells us
the exact failing call. Run from the edk2-msm checkout.
"""
import re
import shutil
import sys
from pathlib import Path

TARGET = Path('Common/edk2/MdeModulePkg/Core/Dxe/Gcd/Gcd.c')
MARK = 'GCD-DBG'

# (unique anchor line inside CoreInitializeMemoryServices, label)
STAGES = [
    ('  Hob.Raw = *HobStart;', 'start'),
    ('  CoreInitializePool ();', 'after-pool-init'),
    ('  MinimalMemorySizeNeeded = MINIMUM_INITIAL_MEMORY_SIZE + CalculateTotalMemoryBinSizeNeeded ();', 'after-min-size'),
    ('  DEBUG ((DEBUG_INFO, "CoreInitializeMemoryServices:\\n"));', 'after-hob-scan'),
    ('  CoreAddMemoryDescriptor (', 'before-add-descriptor'),
]

if not TARGET.is_file():
    sys.exit(f'{TARGET} not found; run from edk2-msm checkout')
text = TARGET.read_text()
if MARK in text:
    sys.exit('already patched, nothing to do')

# Restrict edits to the CoreInitializeMemoryServices body only.
start = text.find('CoreInitializeMemoryServices (')
if start < 0:
    sys.exit('function not found')
body_open = text.find('{', start)
# find matching brace
depth = 0
end = body_open
for i in range(body_open, len(text)):
    if text[i] == '{':
        depth += 1
    elif text[i] == '}':
        depth -= 1
        if depth == 0:
            end = i
            break
body = text[start:end]

out_body = body
matched = 0
for anchor, label in STAGES:
    # Find anchor within the function body; must be unique there.
    idx = out_body.find(anchor)
    if idx < 0:
        print(f'{label}: NO MATCH')
        continue
    # skip if this anchor appears again in body (would be ambiguous)
    if out_body.find(anchor, idx + 1) >= 0:
        print(f'{label}: AMBIGUOUS (>1 in function), skipped')
        continue
    line_start = out_body.rfind('\n', 0, idx) + 1
    indent = out_body[line_start:idx]
    if indent.strip():
        indent = re.match(r'[ \t]*', out_body[line_start:]).group(0)
    dbg = f'{indent}DEBUG ((DEBUG_ERROR, "{MARK}: {label}\\n"));\n'
    out_body = out_body[:line_start] + dbg + out_body[line_start:]
    print(f'{label}: ok')
    matched += 1

# Print BaseAddress/Length right before CoreAddMemoryDescriptor.
anchor = '  CoreAddMemoryDescriptor ('
idx = out_body.find(anchor)
if idx >= 0:
    line_start = out_body.rfind('\n', 0, idx) + 1
    indent = re.match(r'[ \t]*', out_body[line_start:]).group(0)
    dump = (f'{indent}DEBUG ((DEBUG_ERROR, "{MARK}: base=0x%lx len=0x%lx min=0x%lx\\n", '
            f'(UINT64)BaseAddress, (UINT64)Length, (UINT64)MinimalMemorySizeNeeded));\n')
    out_body = out_body[:line_start] + dump + out_body[line_start:]

if not matched:
    sys.exit('no anchors matched; file left untouched')

new_text = text[:start] + out_body + text[end:]
backup = TARGET.with_suffix(TARGET.suffix + '.bak')
if not backup.exists():
    shutil.copyfile(TARGET, backup)
    print(f'backup: {backup}')
TARGET.write_text(new_text)
print(f'patched: {TARGET} (markers: {matched}/{len(STAGES)})')
