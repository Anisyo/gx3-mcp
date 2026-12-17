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
    msg = f'main base {base} ({slots} slots), power supply {power}'
    try:
        msg += '; ' + diagram_sync(root, base, power)
    except ValueError as e:
        msg += f'; diagram not updated: {e}'
    return os.path.basename(f), msg


# ---------------------------------------------------------------- Module Configuration diagram (UnitConfig.dat)
# GX Works3 draws the Module Configuration diagram from UnitConfig.dat (SQLite). Modules added through
# Module Information get rows without a base, slot or position, and the diagram then refuses to open.
# diagram_sync() rebuilds the base, power supply, slots and positions the way the diagram itself saves them.
OBJ_POWER, OBJ_BASE, OBJ_CPU, OBJ_MODULE = 1, 2, 4, 5
SLOT_W, POWER_W, MARGIN, LEFT = 3200, 6400, 1600, 7200
BASE_Y, BASE_H, UNIT_Y, UNIT_H = 14400, 14400, 16000, 11200
VIEW_BUS = bytes.fromhex('0e000000420075007300200043006f006e006e0065006300740069006f006e00')   # "Bus Connection"
CURRENT = {'R33B': 590, 'R35B': 580, 'R38B': 710, 'R312B': 850, 'R310RB': 900}   # display only (power budget)


def diagram_sync(root, base='R35B', power='R61P'):
    import sqlite3
    base, power = base.upper(), power.upper()
    db = os.path.join(root, 'UnitConfig.dat')
    if not os.path.exists(db):
        raise ValueError('no UnitConfig.dat in this project')
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    objs = {r['ObjectID']: r for r in c.execute('select * from Object')}
    slot = {r['ObjectID']: r['SlotNumber'] for r in c.execute('select ObjectID, SlotNumber from Unit')}
    # ObjectType 1 is NOT only the power supply: plain I/O modules (RX42C4, RY42NT2P ...) are type 1 too.
    # The power supply is the type-1 object in Unit slot 1 (bug 15-Dec-26: I/O modules were deleted as "power").
    power_ids = [i for i, r in objs.items() if r['ObjectType'] == OBJ_POWER and slot.get(i) == 1]
    old = [i for i, r in objs.items() if r['ObjectType'] == OBJ_BASE] + power_ids
    for t in ('Object', 'Unit', 'BaseUnit', 'ParameterUnit', 'PropertyConnectionPoint', 'PropertyProfile'):
        c.executemany(f'delete from "{t}" where ObjectID=?', [(i,) for i in old])
    cpu = [i for i, r in objs.items() if r['ObjectType'] == OBJ_CPU]
    if not cpu:
        raise ValueError('no CPU in UnitConfig.dat')
    cpu = cpu[0]
    start = {r['ObjectID']: r['StartIO'] for r in c.execute('select ObjectID, StartIO from ParameterUnit where Identificationkey=0')}
    mods = [i for i, r in objs.items() if i not in old and i != cpu and r['ObjectType'] in (OBJ_MODULE, OBJ_POWER)]
    # keep the slot order the diagram already had (slot 3.. = I/O slots); modules without a slot go last by start I/O
    mods.sort(key=lambda i: (slot.get(i) or 999, start.get(i, 0), i))
    code, slots = BASES[base]
    if len(mods) > slots:
        raise ValueError(f'{len(mods)} modules do not fit {base} ({slots} slots)')
    nid = max(objs) + 1
    bid, pid = nid, nid + 1
    width = 2 * MARGIN + POWER_W + SLOT_W * (slots + 1)
    x0 = LEFT + MARGIN
    tmpl = dict(c.execute('select * from Object where ObjectID=?', (cpu,)).fetchone())

    def obj(oid, typ, cx, cy, w, h, order, name, lab=0):
        r = dict(tmpl, ObjectID=oid, ObjectType=typ, ObjectPointX=cx, ObjectPointY=cy, ObjectSizeX=w, ObjectSizeY=h,
                 DrawOrder=order, ObjectName=name, LabelOffsetX=lab, LabelOffsetY=lab)
        c.execute(f'insert into Object ({",".join(r)}) values ({",".join("?" * len(r))})', list(r.values()))

    obj(bid, OBJ_BASE, LEFT + width // 2, BASE_Y, width, BASE_H, 0, base)
    obj(pid, OBJ_POWER, x0 + POWER_W // 2, UNIT_Y, POWER_W, UNIT_H, 1, power, -2147483648)
    cx_cpu = x0 + POWER_W + SLOT_W // 2
    c.execute('update Object set ObjectPointX=?, ObjectPointY=?, ObjectSizeX=?, ObjectSizeY=?, DrawOrder=? where ObjectID=?',
              (cx_cpu, UNIT_Y, SLOT_W, UNIT_H, 2, cpu))
    for i, m in enumerate(mods):
        c.execute('update Object set ObjectPointX=?, ObjectPointY=?, ObjectSizeX=?, ObjectSizeY=?, DrawOrder=? where ObjectID=?',
                  (cx_cpu + SLOT_W * (i + 1), UNIT_Y, SLOT_W, UNIT_H, 3 + i, m))
    # Unit rows: slot index 0 = extension connector, 1 = power, 2 = CPU, 3.. = I/O slots
    ucols = [r[1] for r in c.execute('pragma table_info(Unit)')]

    def unit(oid, **kw):
        r = {k: 0 for k in ucols}
        r.update(ObjectID=oid, **kw)
        c.execute(f'insert into Unit ({",".join(r)}) values ({",".join("?" * len(r))})', list(r.values()))

    unit(bid)
    unit(pid, ObjectIDOfBaseUnit=bid, SlotNumber=1)
    c.execute('update Unit set ObjectIDOfBaseUnit=?, SlotNumber=2, IONumber=15872 where ObjectID=?', (bid, cpu))
    for i, m in enumerate(mods):
        io = {r['ObjectID']: (r['StartIO'], r['IOPoint']) for r in
              c.execute('select ObjectID, StartIO, IOPoint from ParameterUnit where Identificationkey=0')}.get(m, (0, 0))
        c.execute('update Unit set ObjectIDOfBaseUnit=?, SlotNumber=?, IONumber=?, IOOccupation=? where ObjectID=?',
                  (bid, 3 + i, io[0], max(io[1], 0), m))
    arr = [0, pid, cpu] + mods + [0] * (slots - len(mods))
    c.execute('insert into BaseUnit (ObjectID, ObjectIDArrayOfUnit, ExSlotSize, PowerSlotSize, SlotSize) values (?,?,?,?,?)',
              (bid, struct.pack(f'<{len(arr)}i', *arr), 1, 1, slots + 1))
    # parameter rows: base = one row per slot (CPU slot included), CPU start I/O 3E00
    pcols = [r[1] for r in c.execute('pragma table_info(ParameterUnit)')]
    for k in range(slots + 1):
        r = {x: 0 for x in pcols}
        r.update(ObjectID=bid, Identificationkey=k, StartIO=65535, IOPoint=-1, ManagementCPUNo=-1, LinkDirectDevice=1,
                 IPAddressArray=None, SubnetMaskArray=None, DefaultGatewayArray=None,
                 RelationUnitConfigID='0:0:0:0:0:0:0:0:0:0:0', RelationUnitConfigID2='0:0:0:0:0:0:0:0:0:0:0')
        c.execute(f'insert into ParameterUnit ({",".join(r)}) values ({",".join("?" * len(r))})', list(r.values()))
    c.execute('update ParameterUnit set StartIO=15872 where ObjectID=? and Identificationkey=0', (cpu,))
    c.executemany('update ParameterUnit set NumOfPort=1 where ObjectID=? and Identificationkey=0', [(i,) for i in [cpu] + mods])
    c.execute('insert into PropertyConnectionPoint (ObjectID, Identificationkey, ConnectionTypeDataArray, ConnectionTypeViewArray, '
              'ConnectionTypeData2ndArray) values (?,?,?,?,?)', (bid, 0, struct.pack('<i', 4), VIEW_BUS, struct.pack('<i', 16)))
    for r in list(c.execute('select ObjectID, ConnectionTypeDataArray from PropertyConnectionPoint where ObjectID in (%s)'
                            % ','.join('?' * (len(mods) + 1)), [cpu] + mods)):
        n = max(1, len(r['ConnectionTypeDataArray'] or b'') // 4)
        c.execute('update PropertyConnectionPoint set ConnectionTypeData2ndArray=? where ObjectID=? and ConnectionTypeData2ndArray is null',
                  (struct.pack(f'<{n}i', *[16] * n), r['ObjectID']))
    prow = dict(c.execute('select * from PropertyProfile where ObjectID=?', (cpu,)).fetchone())
    for oid, key, name, cur, cat, catname in ((bid, 1, base, CURRENT.get(base, 700), 4096, 'Main Base'),
                                               (pid, 0, power, 0, 16384, 'Power Supply')):
        r = dict(prow, ObjectID=oid, Identificationkey=key, FormName=name, FileVersion='1.0', StationEigenmode='',
                 CurrentConsumption=cur, NumOfIO=0, DeviceCategoryID=cat, CategoryName=catname, ConnectorType=0)
        c.execute(f'insert into PropertyProfile ({",".join(r)}) values ({",".join("?" * len(r))})', list(r.values()))
    c.commit()
    c.close()
    return f'diagram: {base} + {power}, CPU + {len(mods)} module(s) in slots 0..{len(mods) - 1}'
