"""System Parameter > I/O Assignment: main base / power supply (NID_IO_BaseInfoList) and mounted slots
(NID_IO_SlotInfoList, read-only here).

A project whose base list is empty (e.g. modules added through Module Information only) cannot open the
Module Configuration diagram ("Do not set base name of main base"). base_set() writes the main base.

BaseInfoList value = u32 count, then per base: u32 1, u32 2, u32 640 (entry size) + 640-byte entry:
  +0 u32 base index (0 = main)   +8 u32 base code   +16 wchar[100] base name
  +216 u32 slot count            +224 u32 power code +232 wchar power name
Codes come from GX Works3's own unit code DB (GXSimulator3\\Common\\UnitCodeDB.dat).
"""
import glob
import os
import re
import struct

from . import params

# name: (code, slots)   - main bases (CPU slot not counted) and extension bases
BASES = {'R33B': (0x4206, 3), 'R35B': (0x4200, 5), 'R38B': (0x4201, 8), 'R312B': (0x4202, 12),
         'R310RB': (0x4260, 10)}
EXT_BASES = {'R65B': (0x4220, 5), 'R68B': (0x4221, 8), 'R612B': (0x4222, 12), 'R610RB': (0x4261, 10),
             'R68WRB': (0x4280, 8)}
POWERS = {'R61P': 0x4000, 'R62P': 0x4001, 'R63P': 0x4002, 'R64P': 0x4003, 'R63RP': 0x4022, 'R64RP': 0x4023}
ENTRY = 640


def _io_file(root):
    names, _ = params.node_names()
    for f in sorted(glob.glob(os.path.join(root, '*.w3pa'))):
        data = open(f, 'rb').read()
        try:
            recs = params.parse(data)
        except ValueError:
            continue
        hit = {names.get(r['nid']): r for r in recs}
        if 'NID_IO_BaseInfoList' in hit:
            return f, data, hit
    raise ValueError('no System Parameter I/O file (NID_IO_BaseInfoList) in this project')


def _wstr(b):
    return b.decode('utf-16le', 'ignore').split('\0')[0]


def _tail(rec):
    i = rec.find(b'\xff\xff\xff\xff', 20)
    return rec[i:] if i >= 0 else b''


def read(root):
    f, data, hit = _io_file(root)
    r = hit['NID_IO_BaseInfoList']
    rec = data[r['off']:r['off'] + r['len']]
    n = struct.unpack_from('<I', rec, 20)[0]
    bases, o = [], 24
    for _ in range(n):
        size = struct.unpack_from('<I', rec, o + 8)[0]
        e = rec[o + 12:o + 12 + size]
        bases.append(dict(index=struct.unpack_from('<I', e, 0)[0], base=_wstr(e[16:216]),
                          slots=struct.unpack_from('<I', e, 216)[0], power=_wstr(e[232:ENTRY])))
        o += 12 + size
    s = hit['NID_IO_SlotInfoList']
    srec = data[s['off']:s['off'] + s['len']]
    mods = [m.decode('utf-16le') for m in re.findall(rb'(?:[\x20-\x7e]\x00){4,}', srec)]
    return os.path.basename(f), bases, mods


def base_set(root, base='R35B', power='R61P'):
    """Write the main base (replaces the base list with one main base)."""
    base, power = base.upper(), power.upper()
    if base not in BASES:
        raise ValueError(f'main base must be one of {sorted(BASES)}')
    if power not in POWERS:
        raise ValueError(f'power supply must be one of {sorted(POWERS)}')
    f, data, hit = _io_file(root)
    r = hit['NID_IO_BaseInfoList']
    rec = data[r['off']:r['off'] + r['len']]
    code, slots = BASES[base]
    e = bytearray(ENTRY)
    struct.pack_into('<II', e, 0, 0, 0)
    struct.pack_into('<I', e, 8, code)
    e[16:16 + 2 * len(base)] = base.encode('utf-16le')
    struct.pack_into('<II', e, 216, slots, 0)
    struct.pack_into('<I', e, 224, POWERS[power])
    e[232:232 + 2 * len(power)] = power.encode('utf-16le')
    value = struct.pack('<I', 1) + struct.pack('<III', 1, 2, ENTRY) + bytes(e)
    tail = _tail(rec)
    hdr = bytearray(rec[:20])
    new = bytes(hdr[4:]) + value + tail
    new = struct.pack('<I', 4 + len(new)) + new
    data = data[:r['off']] + new + data[r['off'] + r['len']:]
    open(f, 'wb').write(data)
    return os.path.basename(f), f'main base {base} ({slots} slots), power supply {power}'
