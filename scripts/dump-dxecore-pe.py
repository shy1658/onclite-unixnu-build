#!/usr/bin/env python3
"""Dump the PE headers of DxeCore.efi and simulate the PE/COFF loader.

The onclite device reboots in a loop right after the DXE core image buffer
is allocated, so the fault is inside PeCoffLoaderLoadImage while the PE
sections are copied out of the firmware volume. This reads the DxeCore PE
image that the build produced and reproduces, on the host, what the loader
would do with it:

  * the section table, with the address every section is copied to,
  * the range the virtual tail is zero filled over,
  * whether any of that leaves the buffer that AllocateCodePages sized
    from the PE SizeOfImage,
  * whether the image carries a base relocation table, which decides if
    the loader may place it at an address other than its link address.

Run it from the edk2-msm checkout, or pass the PE image as an argument:

    python3 scripts/dump-dxecore-pe.py
    python3 scripts/dump-dxecore-pe.py path/to/DxeCore.efi

The build tree has several copies of DxeCore.efi (RELEASE/DEBUG, per
architecture, in OUTPUT/ and in the module root). By default every
RELEASE_CLANG38 copy is dumped, because that is the one that ends up in
the firmware image.
"""
import struct
import sys
from pathlib import Path

# The buffer address the device printed while it was loading the DXE core.
DEVICE_BUFFER = 0xBA905000

DEFAULT_GLOBS = [
    'workspace/Build/onclite/RELEASE_CLANG38/AARCH64/DxeCore.efi',
    'workspace/Build/onclite/RELEASE_CLANG38/AARCH64/MdeModulePkg/Core/Dxe/DxeMain/OUTPUT/DxeCore.efi',
]

DIR_NAMES = [
    'EXPORT', 'IMPORT', 'RESOURCE', 'EXCEPTION', 'SECURITY', 'BASERELOC',
    'DEBUG', 'ARCH', 'GLOBALPTR', 'TLS', 'LOADCONFIG', 'BOUNDIMPORT',
    'IAT', 'DELAYIMPORT', 'COMDAT', 'RES15',
]


def u16(data, off):
    return struct.unpack('<H', data[off:off + 2])[0]


def u32(data, off):
    return struct.unpack('<I', data[off:off + 4])[0]


def u64(data, off):
    return struct.unpack('<Q', data[off:off + 8])[0]


def find_images():
    """Locate DxeCore.efi in the build tree."""
    found = []
    for pattern in DEFAULT_GLOBS:
        path = Path(pattern)
        if path.is_file():
            found.append(path)
    if found:
        return found
    # Fall back to a walk so the script also works from another directory.
    root = Path('workspace/Build')
    if root.is_dir():
        for path in sorted(root.rglob('DxeCore.efi')):
            if 'RELEASE_CLANG38' in str(path):
                found.append(path)
    return found


def dump(path):
    data = path.read_bytes()
    print('=' * 72)
    print('FILE:', path, ' size:', len(data))
    print('=' * 72)

    dos = data.find(b'MZ')
    if dos < 0:
        print('  no MZ signature, not a PE image')
        return
    pe = dos + u32(data, dos + 0x3c)
    if data[pe:pe + 4] != b'PE\0\0':
        print('  no PE signature')
        return

    machine = u16(data, pe + 4)
    num_sections = u16(data, pe + 6)
    opt_size = u16(data, pe + 20)
    print('machine=0x%x numSections=%d optHdrSize=0x%x' % (machine, num_sections, opt_size))

    opt = pe + 24
    magic = u16(data, opt)
    print('optionalMagic=0x%x %s' % (magic, '(PE32+)' if magic == 0x20b else '(PE32)'))
    entry = u32(data, opt + 16)
    print('AddressOfEntryPoint=0x%x' % entry)

    if magic == 0x20b:
        image_base = u64(data, opt + 24)
        nrva = u32(data, opt + 108)
        dir_off = opt + 112
    else:
        image_base = u32(data, opt + 28)
        nrva = u32(data, opt + 92)
        dir_off = opt + 96

    sec_align = u32(data, opt + 32)
    file_align = u32(data, opt + 36)
    size_of_image = u32(data, opt + 56)
    size_of_headers = u32(data, opt + 60)

    print('ImageBase=0x%x' % image_base)
    print('SectionAlignment=0x%x FileAlignment=0x%x' % (sec_align, file_align))
    print('SizeOfImage=0x%x SizeOfHeaders=0x%x' % (size_of_image, size_of_headers))
    print('NumberOfRvaAndSizes=%d' % nrva)

    has_reloc = False
    print('--- data directories ---')
    for i in range(min(nrva, 16)):
        rva = u32(data, dir_off + i * 8)
        size = u32(data, dir_off + i * 8 + 4)
        if not rva and not size:
            continue
        name = DIR_NAMES[i] if i < len(DIR_NAMES) else 'DIR%d' % i
        print('  [%d] %-14s rva=0x%x size=0x%x' % (i, name, rva, size))
        if i == 5:
            has_reloc = size != 0
    print('  BASERELOC table: %s' % ('PRESENT' if has_reloc else 'ABSENT'))
    if not has_reloc:
        print('  >>> no relocations: the loader must place this image at its link address')
        print('  >>> (ImageBase=0x%x), not at an arbitrary address' % image_base)

    sections = []
    sec = pe + 24 + opt_size
    print('--- sections ---')
    for i in range(num_sections):
        base = sec + i * 40
        name = data[base:base + 8].rstrip(b'\0').decode(errors='replace')
        vsize = u32(data, base + 8)
        vaddr = u32(data, base + 12)
        rawsize = u32(data, base + 16)
        rawptr = u32(data, base + 20)
        chars = u32(data, base + 36)
        sections.append((name, vaddr, vsize, rawsize, rawptr))
        print('[%d] %-8s VirtualAddress=0x%-8x VirtualSize=0x%-8x SizeOfRawData=0x%-8x '
              'PointerToRawData=0x%-8x chars=0x%x' % (i, name, vaddr, vsize, rawsize, rawptr, chars))
        if vaddr + max(vsize, rawsize) > size_of_image:
            print('    !!! section extends past SizeOfImage (0x%x)' % size_of_image)

    print('--- loader simulation, buffer at 0x%x ---' % DEVICE_BUFFER)
    pages = (size_of_image + 0xFFF) & ~0xFFF
    buf_end = DEVICE_BUFFER + pages
    print('buffer 0x%x .. 0x%x  (SizeOfImage=0x%x -> %d pages)'
          % (DEVICE_BUFFER, buf_end, size_of_image, pages // 0x1000))
    problems = 0
    for i, (name, vaddr, vsize, rawsize, rawptr) in enumerate(sections):
        # This mirrors the size selection in PeCoffLoaderLoadImage.
        size = vsize if (vsize and vsize <= rawsize) else rawsize
        base = DEVICE_BUFFER + vaddr
        end = base + max(vsize, rawsize)
        fill_end = base + size + (vsize - size if size < vsize else 0)
        flags = []
        if base >= buf_end:
            flags.append('BASE PAST END')
        if end > buf_end:
            flags.append('SECTION PAST END')
        if fill_end > buf_end:
            flags.append('ZEROFILL PAST END (to 0x%x)' % fill_end)
        if flags:
            problems += 1
        print('[%d] %-8s dst 0x%x..0x%x  srcptr=0x%x copy=%d  %s'
              % (i, name, base, end, rawptr, size, ' '.join(flags) if flags else 'ok'))
    if not problems:
        print('  all sections stay inside the buffer')
    else:
        print('  >>> %d section(s) leave the buffer' % problems)
    print()


def main(argv):
    if len(argv) > 1:
        paths = [Path(a) for a in argv[1:]]
    else:
        paths = find_images()
    if not paths:
        print('no DxeCore.efi found; pass the path as an argument')
        return 1
    for path in paths:
        try:
            dump(path)
        except Exception as exc:  # noqa: BLE001 - report and continue
            print('ERROR reading %s: %s' % (path, exc))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
