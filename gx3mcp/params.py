"""CPU / system / network parameters (*.w3pa) and intelligent-module parameter DBs (<number>.db).

w3pa = sequence of records: u32 len, u32 node_id, u32 1, u32 1, u32 value_size, value, attribute tail.
node_id -> name from GX Works3's ParameterDB.db (NodeIDTbl, e.g. 0x17D7 = NID_ENET_OwnNode_IpAddress).
"""
import functools
import glob
import os
import re
import sqlite3
import struct

from .instdb import GXW3_DIR

PARAMDB = os.path.join(GXW3_DIR, 'Service', 'Native', 'ParameterDB.db')


@functools.lru_cache(maxsize=None)
def node_names():
    if not os.path.exists(PARAMDB):
        return {}, {}
    c = sqlite3.connect(f'file:{PARAMDB}?mode=ro', uri=True)
    names = dict(c.execute('select dwNodeID, szNodeName from NodeIDTbl'))
    c.close()
    return names, {v: k for k, v in names.items()}


def parse(data):
    recs, i = [], 0
    while i < len(data):
        if i + 20 > len(data):
            raise ValueError(f'truncated record at {i}')
        L, nid, a, b, vs = struct.unpack_from('<5I', data, i)
        if L < 20 + vs or i + L > len(data):
            raise ValueError(f'bad record at {i}')
        recs.append(dict(off=i, len=L, nid=nid, size=vs, raw=data[i + 20:i + 20 + vs]))
        i += L
    return recs


def _ip(v):
    return '.'.join(str(b) for b in struct.pack('>I', v))


def decode_value(name, raw):
    n = len(raw)
    if n == 1:
        return raw[0]
    if n == 4:
        v = struct.unpack('<I', raw)[0]
        if re.search(r'IpAddress$|SubnetMask$|DefaultGateway$|_Ip$|IPAddr', name or ''):
            return _ip(v)
        return v
    if n == 8:
        return struct.unpack('<d', raw)[0]
    return '0x' + raw.hex()


def encode_value(name, raw, value):
    n = len(raw)
    if isinstance(value, str) and value.startswith('0x'):
        b = bytes.fromhex(value[2:])
        if len(b) != n:
            raise ValueError(f'{name}: need {n} bytes')
        return b
    if n == 1:
        v = int(value) if not isinstance(value, bool) else int(value)
        return bytes([v])
    if n == 4:
        if isinstance(value, str) and re.fullmatch(r'\d+\.\d+\.\d+\.\d+', value):
            return struct.pack('<I', struct.unpack('>I', bytes(int(x) for x in value.split('.')))[0])
        return struct.pack('<I', int(value) & 0xFFFFFFFF)
    if n == 8:
        return struct.pack('<d', float(value))
    raise ValueError(f'{name}: {n}-byte value; give it as hex 0x...')


def section_label(path):
    data = open(path, 'rb').read()
    strs = [m.decode('utf-16le') for m in re.findall(rb'(?:[A-Za-z0-9_()+ ][\x00]){4,}', data)]
    try:
        recs = parse(data)
    except ValueError:
        return 'unparsed', strs
    names, _ = node_names()
    pre = {}
    for r in recs:
        nm = names.get(r['nid'], '')
        k = '_'.join(nm.split('_')[1:2]) if nm else '?'
        pre[k] = pre.get(k, 0) + 1
    top = max(pre, key=pre.get) if pre else 'empty'
    return top, strs[:6]


def sections(root):
    out = []
    for f in sorted(glob.glob(os.path.join(root, '*.w3pa'))):
        if os.path.getsize(f) == 0:
            continue
        top, strs = section_label(f)
        out.append(dict(file=os.path.basename(f), group=top, hints=[s for s in strs if len(s) < 40][:4],
                        size=os.path.getsize(f)))
    return out


def listing(root, pattern=None, section=None):
    names, _ = node_names()
    out = []
    rx = re.compile(pattern, re.I) if pattern else None
    for f in sorted(glob.glob(os.path.join(root, '*.w3pa'))):
        if section and os.path.basename(f) != section:
            continue
        data = open(f, 'rb').read()
        try:
            recs = parse(data)
        except ValueError:
            continue
        for r in recs:
            nm = names.get(r['nid'], hex(r['nid']))
            if rx and not rx.search(nm):
                continue
            out.append(dict(section=os.path.basename(f), name=nm, nid=r['nid'], size=r['size'],
                            value=decode_value(nm, r['raw'])))
    return out


def set_value(root, name, value, section=None):
    """returns list of (section, old, new) changed"""
    names, rev = node_names()
    nid = rev.get(name)
    if nid is None:
        try:
            nid = int(name, 0)
        except ValueError:
            raise ValueError(f'unknown parameter {name!r}')
    plan = []
    for f in sorted(glob.glob(os.path.join(root, '*.w3pa'))):
        if section and os.path.basename(f) != section:
            continue
        data = open(f, 'rb').read()
        try:
            recs = parse(data)
        except ValueError:
            continue
        hit = [r for r in recs if r['nid'] == nid]
        if hit:
            plan.append((f, data, hit))
    if not plan:
        raise ValueError(f'{name} not present' + (f' in {section}' if section else ''))
    if len(plan) > 1:
        raise AmbiguousParam([os.path.basename(f) for f, _, _ in plan])
    done = []
    for f, data, hit in plan:
        data = bytearray(data)
        for r in hit:
            new = encode_value(name, r['raw'], value)
            data[r['off'] + 20:r['off'] + 20 + r['size']] = new
            done.append((os.path.basename(f), decode_value(name, r['raw']), decode_value(name, new)))
        open(f, 'wb').write(bytes(data))
    return done


class AmbiguousParam(Exception):
    pass


# -------------------------------------------------------------- intelligent / IO module parameter DBs
def module_dbs(root):
    out = []
    for f in sorted(glob.glob(os.path.join(root, '*.db'))):
        if not re.fullmatch(r'\d+\.db', os.path.basename(f)):
            continue
        c = sqlite3.connect(f)
        try:
            info = dict(c.execute("select Label, Data from DeviceInfo"))
            tabs = [r[0] for r in c.execute("select Label from ProfileTableInfo where Data<>'DEVICEINFO'")]
        except sqlite3.Error:
            c.close()
            continue
        c.close()
        out.append(dict(file=os.path.basename(f), model=info.get('DeviceModel', '?'),
                        head_io=info.get('_HeadIO', ''), slot=info.get('_SlotNo', ''), tables=tabs))
    return out


def module_rows(root, file, table=None, pattern=None):
    c = sqlite3.connect(os.path.join(root, file))
    tabs = [r[0] for r in c.execute("select Label from ProfileTableInfo where Data<>'DEVICEINFO'")]
    out = []
    rx = re.compile(pattern, re.I) if pattern else None
    for t in tabs:
        if table and t != table:
            continue
        try:
            rows = c.execute(f'select Label, DataArrayIndexX, DataArrayIndexY, Data, DataSize from "{t}"').fetchall()
        except sqlite3.Error:
            continue
        for lab, x, y, d, sz in rows:
            if rx and not rx.search(lab):
                continue
            out.append(dict(table=t, label=lab, x=x, y=y, value=d, size=sz))
    c.close()
    return out


def module_set(root, file, table, label, value, x=1, y=1):
    c = sqlite3.connect(os.path.join(root, file))
    cur = c.execute(f'update "{table}" set Data=? where Label=? and DataArrayIndexX=? and DataArrayIndexY=?',
                    (str(value), label, x, y))
    n = cur.rowcount
    c.commit()
    c.close()
    if n != 1:
        raise ValueError(f'{table}.{label}[{x},{y}] matched {n} rows')


# --- Program setting (execution type / fixed-scan interval per program) ------------------------------------
# inside NID_ProgramSetting_List: fields  u16 1 | u16 0 | u16 program index | u16 field id | u32 length | value
# field 1 = program name (UTF-16), 2 = execution type, 8 = fixed-scan interval (double, ms)
EXEC_CODE = {'standby': 0, 'scan': 1, 'initial': 2, 'event': 3, 'fixed': 4}
EXEC_NAME = {v: k for k, v in EXEC_CODE.items()}


UNIT_MS, UNIT_S = 5, 9      # Program Setting field 9: unit of the fixed-scan interval (field 8)


def _prog_fields(data):
    """{program index: {field id: (offset of value, length)}} from a ProgramSetting file"""
    out = {}
    i = 0
    while i + 12 <= len(data):
        a, b, idx, fid, ln = struct.unpack_from('<HHHHI', data, i)
        if a == 1 and b == 0 and 0 < fid < 0x2000 and ln <= 600 and i + 12 + ln <= len(data):
            if fid == 1 and ln >= 4 and ln % 2 == 0 and data[i + 10 + ln:i + 12 + ln] == b'\0\0':
                out.setdefault(idx, {})[1] = (i + 12, ln)
                i += 12 + ln
                continue
            if idx in out:
                out[idx].setdefault(fid, (i + 12, ln))
                i += 12 + ln
                continue
        i += 2
    return out


def _progset_file(root):
    names, rev = node_names()
    for f in sorted(glob.glob(os.path.join(root, '*.w3pa'))):
        try:
            recs = parse(open(f, 'rb').read())
        except ValueError:
            continue
        if any(r['nid'] == rev.get('NID_ProgramSetting_List') for r in recs):
            return f
    raise ValueError('no Program Setting parameter in this project')


def program_settings(root):
    f = _progset_file(root)
    data = open(f, 'rb').read()
    out = []
    for idx, fl in sorted(_prog_fields(data).items()):
        o, ln = fl[1]
        name = data[o:o + ln].decode('utf-16le').rstrip('\0')
        typ = struct.unpack_from('<H', data, fl[2][0])[0] if 2 in fl else None
        iv = struct.unpack_from('<d', data, fl[8][0])[0] if 8 in fl and fl[8][1] == 8 else None
        unit = struct.unpack_from('<H', data, fl[9][0])[0] if 9 in fl and fl[9][1] == 2 else None
        if iv is not None and unit == UNIT_S:
            iv *= 1000.0
        out.append(dict(name=name, execution=EXEC_NAME.get(typ, typ), interval_ms=iv, file=os.path.basename(f)))
    return out


def program_setting_set(root, program, execution=None, interval_ms=None):
    f = _progset_file(root)
    data = bytearray(open(f, 'rb').read())
    for idx, fl in _prog_fields(bytes(data)).items():
        o, ln = fl[1]
        if data[o:o + ln].decode('utf-16le').rstrip('\0') != program:
            continue
        if execution is not None:
            if execution not in EXEC_CODE:
                raise ValueError(f'execution one of {list(EXEC_CODE)}')
            struct.pack_into('<H', data, fl[2][0], EXEC_CODE[execution])
        if interval_ms is not None:
            iv = float(interval_ms)
            if not 0.5 <= iv <= 60000 or (iv * 2) % 1:
                raise ValueError('fixed-scan interval: 0.5 to 60000 ms in 0.5 ms steps')
            struct.pack_into('<d', data, fl[8][0], iv)
            if 9 in fl:      # unit field: always ms (GX's default unit is s)
                struct.pack_into('<H', data, fl[9][0], UNIT_MS)
        open(f, 'wb').write(bytes(data))
        return os.path.basename(f)
    raise ValueError(f'program {program!r} not in Program Setting (known: {[p["name"] for p in program_settings(root)]})')
