#!/usr/bin/env python3
"""Freeze the device on a fault instead of rebooting, so serial output is readable.

Why this works:
  PrePi's ModuleEntryPoint.S fills every AArch64 exception vector with `dead`
  (`b dead`), i.e. any exception hangs the CPU in place. That is exactly the
  behaviour we want while debugging: screen/serial freeze at the fault.

  But DxeMain calls InitializeCpuExceptionHandlersEx(), which REPLACES those
  vectors with the EDK2 handler. In a RELEASE build that path reboots, which is
  why output is cut off mid-line and the device loops.

Fix:
  Disable the InitializeCpuExceptionHandlersEx() call in DxeMain so the `b dead`
  vectors stay installed. Any fault after this point now hangs the CPU; the
  last DEBUG line stays on screen/complete in the serial buffer. Long-pressing
  power still resets via PMIC PS_HOLD (independent of CPU/WDT).

  This is a debug-only change. Run from edk2-msm checkout. Keeps .bak.
"""
import sys
from pathlib import Path

TARGET = Path('Common/edk2/MdeModulePkg/Core/Dxe/DxeMain/DxeMain.c')
if not TARGET.is_file():
    sys.exit(f'{TARGET} not found; run from edk2-msm checkout')

text = TARGET.read_text().replace('\r\n', '\n').replace('\r', '\n')
if 'ONCLITE-FREEZE' in text:
    sys.exit('already patched, nothing to do')

old = '  Status = InitializeCpuExceptionHandlersEx (VectorInfoList, NULL);'
if text.count(old) != 1:
    sys.exit(f'expected one InitializeCpuExceptionHandlersEx call, found {text.count(old)}')

new = (
    '  // ONCLITE-FREEZE: keep PrePi `b dead` vectors so faults hang instead of reboot.\n'
    '  // Status = InitializeCpuExceptionHandlersEx (VectorInfoList, NULL);\n'
    '  Status = EFI_SUCCESS;'
)
text = text.replace(old, new, 1)

backup = TARGET.with_suffix(TARGET.suffix + '.bak')
if not backup.exists():
    import shutil
    shutil.copyfile(TARGET, backup)
    print(f'backup: {backup}')
TARGET.write_text(text)
print(f'patched: {TARGET}')
print('InitializeCpuExceptionHandlersEx disabled -> faults freeze (b dead)')
