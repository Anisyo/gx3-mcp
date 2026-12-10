"""Ethernet table parameters inside *.w3pa: External Device Configuration and Simple CPU Communication.

Both are "table" records: the usual 20-byte record header + a 4-byte value, then TLV entries
`<u32 1><u32 key><u32 size><value>` and an attribute tail (starts with ffffffff) that is kept as-is.

External Device Configuration (NID_ENET_ConnectionSetting): key = field << 16 | row (row 0-based);
the 4-byte value after the header = number of rows.
Simple CPU Communication (NID_ENET_SimpleCPUCommSettingLink): key = item << 12 | row, items written as
hex digits (0x10 .. 0x42); entry key 0x1 holds the row count, 0x2000 is a flag kept as-is.
Field meanings were decoded from projects saved by GX Works3 1.1xx (R04/R04EN built-in port, RJ71EN71).
"""
import glob
import os
import struct

from . import params

ENET_EXT = 'NID_ENET_ConnectionSetting'
ENET_SCPU = 'NID_ENET_SimpleCPUCommSettingLink'


# ------------------------------------------------------------------ generic table record codec
def _find(root, nid_name, section=None):
    names, _ = params.node_names()
    hits = []
    for f in sorted(glob.glob(os.path.join(root, '*.w3pa'))):
        if section and os.path.basename(f) != section:
            continue
        data = open(f, 'rb').read()
        try:
            recs = params.parse(data)
        except ValueError:
            continue
        for r in recs:
            if names.get(r['nid']) == nid_name:
                hits.append((f, data, r))
    return hits


def tables(root, nid_name):
    """[(section file, row count)] for every port/module that has this table."""
    out = []
    for f, data, r in _find(root, nid_name):
        rec = data[r['off']:r['off'] + r['len']]
        if nid_name == ENET_SCPU:
            n = len(Table(rec, shift=12, rowmask=0xFFF).rows(min_field=0x10))
        else:
            n = len(Table(rec).rows())
        out.append((os.path.basename(f), n))
    return out


def _one(root, nid_name, section):
    hits = _find(root, nid_name, section)
    if not hits:
        raise ValueError(f'{nid_name} not found' + (f' in {section}' if section else '') +
                         ' (the port/module may not support it)')
    if len(hits) > 1:
        raise params.AmbiguousParam([os.path.basename(f) for f, _, _ in hits])
    return hits[0]


class Table:
    def __init__(self, rec, shift=16, rowmask=0xFFFF):
        self.head = bytearray(rec[:24])
        self.shift, self.rowmask = shift, rowmask
        self.entries = []
        i = 24
        while i + 12 <= len(rec):
            t, k, s = struct.unpack_from('<3I', rec, i)
            if t != 1 or i + 12 + s > len(rec):
                break
            self.entries.append([k, bytes(rec[i + 12:i + 12 + s])])
            i += 12 + s
        self.tail = bytes(rec[i:])

    def rows(self, min_field=0):
        rows = {}
        for k, v in self.entries:
            f, r = k >> self.shift, k & self.rowmask
            if f < min_field:
                continue
            rows.setdefault(r, {})[f] = v
        return [rows[r] for r in sorted(rows)]

    def set_rows(self, rows, min_field=0):
        keep = [e for e in self.entries if (e[0] >> self.shift) < min_field]
        new = []
        for r, fields in enumerate(rows):
            for f in sorted(fields):
                new.append([(f << self.shift) | r, fields[f]])
        self.entries = keep + new

    def encode(self):
        body = b''.join(struct.pack('<3I', 1, k, len(v)) + v for k, v in self.entries)
        rec = bytes(self.head) + body + self.tail
        rec = struct.pack('<I', len(rec)) + rec[4:]
        return rec


def _write(f, data, r, table):
    new = table.encode()
    data = data[:r['off']] + new + data[r['off'] + r['len']:]
    open(f, 'wb').write(data)


# ------------------------------------------------------------------ value helpers
def _u(v):
    return int.from_bytes(v, 'little') if v else 0


def _pu(v, size):
    return int(v).to_bytes(size, 'little', signed=False) if int(v) >= 0 else int(v).to_bytes(size, 'little', signed=True)


def _ip_rev(v):            # External device: 4 x u16, last octet first
    a = struct.unpack('<4H', v)
    return '.'.join(str(x) for x in reversed(a)) if any(a) else ''


def _ip_rev_enc(s):
    if not s:
        return b'\0' * 8
    o = [int(x) for x in s.split('.')]
    return struct.pack('<4H', *reversed(o))


def _ip_fwd(v):            # Simple CPU comm: 4 x u16 in order
    a = struct.unpack('<4H', v)
    return '.'.join(str(x) for x in a) if any(a) else ''


def _ip_fwd_enc(s):
    if not s:
        return b'\0' * 8
    return struct.pack('<4H', *[int(x) for x in s.split('.')])


def _str(v):
    if len(v) <= 2:
        return ''
    return v.decode('utf-16le', 'replace').rstrip('\0')


def _str_enc(s):
    return (s or '').encode('utf-16le') + b'\0\0' if s else b'\0\0'


# ------------------------------------------------------------------ External Device Configuration
METHODS = {1: 'SLMP', 2: 'Socket', 3: 'FixedBuffer(Procedure)', 4: 'FixedBuffer(NoProcedure)',
           5: 'BroadcastSend', 8: 'MELSOFT', 10: 'PredefinedProtocol', 12: 'MODBUS/TCP'}
METHOD_IDS = {v.lower(): k for k, v in METHODS.items()}
OPEN = {0: 'Active', 1: 'Unpassive', 2: 'Fullpassive', 0xFFFF: '-'}
OPEN_IDS = {'active': 0, 'unpassive': 1, 'fullpassive': 2, '-': 0xFFFF, '': 0xFFFF}
NOPORT = (0x1000, 0xFFFF)

# defaults per (method, open) observed in GX-saved projects
_EXT_DEFAULT = {1: 0, 2: 0, 3: 1, 4: 0, 5: 1, 6: 0xFFFF, 7: 5000, 8: 0x1000, 9: 0, 10: '', 11: 0, 12: 0, 13: 0,
                14: 0, 15: 0}
_EXT_SIZE = {1: 4, 2: 4, 3: 2, 4: 2, 5: 2, 6: 2, 7: 4, 8: 4, 9: 2, 10: 8, 11: 2, 12: 2, 13: 2, 14: 2, 15: 2,
             16: 1, 17: 4, 18: 4}


def ext_read(root, section=None):
    f, data, r = _one(root, ENET_EXT, section)
    t = Table(data[r['off']:r['off'] + r['len']])
    out = []
    for fld in t.rows():
        m = _u(fld.get(3, b''))
        out.append(dict(
            no=_u(fld.get(1, b'')), method=METHODS.get(m, m),
            protocol='UDP' if _u(fld.get(4, b'')) == 1 else 'TCP',
            open=OPEN.get(_u(fld.get(5, b'')), _u(fld.get(5, b''))),
            plc_port=_u(fld.get(7, b'')),
            device_ip=_ip_rev(fld[10]) if 10 in fld else '',
            device_port='' if _u(fld.get(8, b'')) in NOPORT else _u(fld.get(8, b'')),
            raw={k: v.hex() for k, v in fld.items() if k in (2, 6, 9, 11, 12, 13, 14, 15, 16, 17, 18)}))
    return os.path.basename(f), out


def _ext_row(method, protocol, open_, plc_port, device_ip, device_port, template, nfields):
    m = method if isinstance(method, int) else METHOD_IDS.get(str(method).lower())
    if m is None:
        raise ValueError(f'unknown method {method!r}; use one of {list(METHODS.values())} or a number')
    udp = str(protocol).upper() == 'UDP'
    if m == 8:
        o = 1
    elif udp:
        o = 0xFFFF
    else:
        o = OPEN_IDS.get(str(open_ or ('unpassive' if m in (1, 12, 10) else 'active')).lower())
        if o is None:
            raise ValueError(f'open must be Active/Unpassive/Fullpassive, got {open_!r}')
    fld = {k: (bytes(v) if isinstance(v, (bytes, bytearray)) else None) for k, v in (template or {}).items()}
    vals = dict(_EXT_DEFAULT)
    vals.update({3: m, 4: 1 if udp else 0, 5: o, 6: 0 if udp else 0xFFFF,
                 7: plc_port or (5002 if m == 8 else 502 if m == 12 else 0)})
    passive_wait = (not udp) and o == 1
    if passive_wait or m == 8:
        vals[8] = 0xFFFF if m in (8, 12) else 0x1000
        vals[10] = ''
    else:
        if not device_ip or not device_port:
            raise ValueError('Active/Fullpassive/UDP need device_ip and device_port')
        vals[8] = int(device_port)
        vals[10] = device_ip
    if udp:
        vals[11] = 2 if m == 5 else vals[11]
    out = {}
    for k in range(1, nfields + 1):
        size = _EXT_SIZE.get(k, len(fld.get(k) or b'') or 2)
        if k in vals:
            out[k] = _ip_rev_enc(vals[k]) if k == 10 else _pu(vals[k], size)
        else:
            out[k] = fld.get(k) or b'\0' * size
    return out


def ext_write(root, action, section=None, no=None, method='SLMP', protocol='TCP', open_=None, plc_port=None,
              device_ip='', device_port=None):
    """action: add | set | delete | clear. Returns (section, summary)."""
    f, data, r = _one(root, ENET_EXT, section)
    t = Table(data[r['off']:r['off'] + r['len']])
    rows = t.rows()
    nfields = max([max(x) for x in rows] or [15])
    if section is None and 'RJ71' not in f:
        pass
    if action == 'clear':
        rows = []
    elif action == 'delete':
        if not no or not 1 <= no <= len(rows):
            raise ValueError(f'no must be 1..{len(rows)}')
        del rows[no - 1]
    elif action in ('add', 'set'):
        if plc_port is not None and not (1 <= int(plc_port) <= 4999 or 5010 <= int(plc_port) <= 65534):
            raise ValueError('PLC port must be 1-4999 or 5010-65534 (5000-5009 are reserved)')
        if action == 'set':
            if not no or not 1 <= no <= len(rows):
                raise ValueError(f'no must be 1..{len(rows)}')
            rows[no - 1] = _ext_row(method, protocol, open_, plc_port, device_ip, device_port, rows[no - 1], nfields)
        else:
            if len(rows) >= 16 and nfields <= 15:
                raise ValueError('the CPU built-in port takes at most 16 connections')
            tpl = rows[0] if rows else {}
            rows.append(_ext_row(method, protocol, open_, plc_port, device_ip, device_port, tpl, nfields))
    else:
        raise ValueError('action must be add | set | delete | clear')
    for i, fld in enumerate(rows):
        fld[1] = _pu(i + 1, 4)
    t.set_rows(rows)
    struct.pack_into('<I', t.head, 20, len(rows))
    new = t.encode()
    data = data[:r['off']] + new + data[r['off'] + r['len']:]
    data = _reset_picture(data)
    open(f, 'wb').write(data)
    return os.path.basename(f), f'{len(rows)} connection(s)'


# GX Works3 shows the External Device Configuration from NID_ENET_PictureData (the drawn layout) when it
# holds one, and rebuilds the drawing from NID_ENET_ConnectionSetting when it is this empty stub (as in
# projects converted from GX Works2). After the table is changed the stale drawing is replaced by the stub.
PICTURE_STUB = bytes.fromhex(
    '60000000901a00000100000001000000040000000000000001000000030000000400000000000000ffffffff0100000002'
    '0000000100ffffffff02000000020000000000ffffffff03000000020000000000ffffffff04000000020000000000')


def _reset_picture(data):
    names, _ = params.node_names()
    for r in params.parse(data):
        if names.get(r['nid']) == 'NID_ENET_PictureData':
            return data[:r['off']] + PICTURE_STUB + data[r['off'] + r['len']:]
    return data


# ------------------------------------------------------------------ Simple CPU Communication
TARGETS = {16: 'iQ-R (built-in Ethernet)', 17: 'Q (built-in Ethernet)', 18: 'L (built-in Ethernet)',
           19: 'iQ-F (built-in Ethernet)', 20: 'iQ-L (built-in Ethernet)', 21: 'iQ-R (Ethernet module)',
           22: 'Q (Ethernet module)', 23: 'L (Ethernet module)', 24: 'iQ-F (Ethernet module)',
           25: 'A/AnS (Ethernet module)', 26: 'FX3 (Ethernet adapter)', 30: 'SLMP device (QnA 3E)',
           32: 'OMRON CS/CJ', 33: 'KEYENCE KV', 34: 'Panasonic FP2SH', 35: 'Panasonic FP7',
           36: 'Yaskawa MP3000', 37: 'Yaskawa MP2000', 38: 'Yokogawa FA-M3', 39: 'MODBUS/TCP device',
           40: 'SIEMENS S7', 41: 'Fuji MICREX-SX', 42: 'JTEKT TOYOPUC', 43: 'Panasonic FP0H'}
DEFAULT_PORT = {39: 502, 40: 102, 33: 5000, 32: 9600, 35: 32769, 34: 8500, 43: 8500, 38: 12289, 41: 507, 42: 1025}
MELSEC = {16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 30}

# A setting has two endpoints. Source = items 0x14..0x19, Destination = 0x20..0x26:
#   enabled(u8; 0 = Host Station), target type, u16, IP (4 x u16 forward), port, host station port [, u32].
# Read : remote device -> host  (remote is the Source endpoint)
# Write: host -> remote device  (remote is the Destination endpoint)
# Device strings: 0x29/0x30 = destination bit/word, 0x31/0x32 = source bit/word.
# 0x37/0x38 = MELSEC-target flag (source/destination); 0x41/0x40 = Options (source/destination),
#   for MODBUS/TCP the unit ID (GX saves 1 by default).
SRC = dict(en=0x14, type=0x15, u16=0x16, ip=0x17, port=0x18, hport=0x19, melsec=0x37, opt=0x41)
DST = dict(en=0x20, type=0x21, u16=0x22, ip=0x23, port=0x24, hport=0x25, melsec=0x38, opt=0x40)
DEV = dict(dst_bit=0x29, dst_word=0x30, src_bit=0x31, src_word=0x32)
_SIZE = {0x10: 4, 0x11: 4, 0x12: 4, 0x13: 4, 0x14: 1, 0x15: 4, 0x16: 2, 0x17: 8, 0x18: 4, 0x19: 4, 0x20: 1,
         0x21: 4, 0x22: 2, 0x23: 8, 0x24: 4, 0x25: 4, 0x26: 4, 0x27: 4, 0x28: 4, 0x33: 4, 0x34: 4, 0x35: 4,
         0x37: 4, 0x38: 4, 0x39: 4, 0x40: 4, 0x41: 4, 0x42: 4}
FIELDS = ('pattern', 'fixed', 'interval_ms', 'target', 'ip', 'port', 'host_port', 'bit_points', 'word_points',
          'local_bit', 'local_word', 'remote_bit', 'remote_word', 'timeout_ms', 'retries', 'monitor_s',
          'option', 'comment')


def _scpu_table(data, r):
    return Table(data[r['off']:r['off'] + r['len']], shift=12, rowmask=0xFFF)


def _blank_row():
    row = {k: b'\0' * n for k, n in _SIZE.items()}
    for k in (0x29, 0x30, 0x31, 0x32, 0x36):
        row[k] = b'\0\0'
    return row


def _decode_row(fld):
    write = _u(fld.get(0x11, b'')) == 1
    rem, loc = (DST, SRC) if write else (SRC, DST)
    tid = _u(fld.get(rem['type'], b''))
    lb, lw = (0x31, 0x32) if write else (0x29, 0x30)
    rb, rw = (0x29, 0x30) if write else (0x31, 0x32)
    return dict(
        no=_u(fld.get(0x10, b'')), pattern='write' if write else 'read', fixed=_u(fld.get(0x12, b'')),
        interval_ms=_u(fld.get(0x13, b'')), target=TARGETS.get(tid, tid),
        ip=_ip_fwd(fld[rem['ip']]) if rem['ip'] in fld else '', port=_u(fld.get(rem['port'], b'')),
        host_port=_u(fld.get(rem['hport'], b'')), bit_points=_u(fld.get(0x27, b'')),
        word_points=_u(fld.get(0x28, b'')), local_bit=_str(fld.get(lb, b'')), local_word=_str(fld.get(lw, b'')),
        remote_bit=_str(fld.get(rb, b'')), remote_word=_str(fld.get(rw, b'')),
        option=_u(fld.get(rem['opt'], b'')), timeout_ms=_u(fld.get(0x33, b'')), retries=_u(fld.get(0x34, b'')), monitor_s=_u(fld.get(0x35, b'')),
        comment=_str(fld.get(0x36, b'')), conn=_u(fld.get(0x39, b'')))


def scpu_read(root, section=None):
    f, data, r = _one(root, ENET_SCPU, section)
    return os.path.basename(f), [_decode_row(x) for x in _scpu_table(data, r).rows(min_field=0x10)]


def _target_id(x):
    if isinstance(x, int) or str(x).isdigit():
        return int(x)
    s = str(x).lower().replace(' ', '')
    for k, v in TARGETS.items():
        if s in v.lower().replace(' ', ''):
            return k
    raise ValueError(f'unknown target {x!r}; known: {sorted(set(TARGETS.values()))}')


def _build_row(cur, values, rows):
    """cur = decoded current values (or defaults); values = changes. Returns raw fields."""
    v = dict(cur)
    for k, x in values.items():
        if x is None:
            continue
        if k not in FIELDS:
            raise ValueError(f'unknown field {k!r}; fields: {list(FIELDS)}')
        v[k] = x
    write = str(v['pattern']).lower() in ('1', 'write', 'w')
    tid = _target_id(v['target'])
    if not v.get('ip'):
        raise ValueError('ip of the target device is required')
    if not v.get('port'):
        v['port'] = DEFAULT_PORT.get(tid, 0)
    bp, wp = int(v.get('bit_points') or 0), int(v.get('word_points') or 0)
    if bp == 0 and wp == 0:
        raise ValueError('set bit_points and/or word_points (with local_*/remote_* devices)')
    if bp and not (v.get('local_bit') and v.get('remote_bit')):
        raise ValueError('bit_points needs local_bit and remote_bit')
    if wp and not (v.get('local_word') and v.get('remote_word')):
        raise ValueError('word_points needs local_word and remote_word')
    fixed = 1 if str(v.get('fixed')).lower() in ('1', 'true', 'fixed', 'yes') else 0
    row = _blank_row()
    rem = DST if write else SRC
    row[0x11] = _pu(1 if write else 0, 4)
    row[0x12] = _pu(fixed, 4)
    row[0x13] = _pu(int(v.get('interval_ms') or (100 if fixed else 0)), 4) if fixed else _pu(0, 4)
    row[rem['en']] = b'\x01'
    row[rem['type']] = _pu(tid, 4)
    row[rem['ip']] = _ip_fwd_enc(v['ip'])
    row[rem['port']] = _pu(int(v['port']), 4)
    hp = int(v.get('host_port') or 0)
    if not hp and tid not in MELSEC:          # non-MELSEC targets need a host station port
        same = [x for x in rows if _decode_row(x)['ip'] == v['ip'] and _decode_row(x)['host_port']]
        used = [_decode_row(x)['host_port'] for x in rows if _decode_row(x)['host_port']]
        hp = _decode_row(same[0])['host_port'] if same else (max(used) + 1 if used else 1500)
    row[rem['hport']] = _pu(hp, 4)
    row[rem['melsec']] = _pu(1 if tid in MELSEC else 0, 4)
    opt = v.get('option')
    row[rem['opt']] = _pu(int(opt) if opt not in (None, '') else (1 if tid == 39 else 0), 4)
    row[0x27], row[0x28] = _pu(bp, 4), _pu(wp, 4)
    lb, lw, rb, rw = (0x31, 0x32, 0x29, 0x30) if write else (0x29, 0x30, 0x31, 0x32)
    row[lb] = _str_enc(v.get('local_bit') if bp else '')
    row[lw] = _str_enc(v.get('local_word') if wp else '')
    row[rb] = _str_enc(v.get('remote_bit') if bp else '')
    row[rw] = _str_enc(v.get('remote_word') if wp else '')
    # GX Check: "set the value after Communication Time-out Period for the execution interval" -> timeout >= interval
    iv = _u(row[0x13])
    to = int(v.get('timeout_ms') or 1000)
    if fixed and to < iv:
        if values.get('timeout_ms') not in (None, ''):
            raise ValueError(f'timeout_ms {to} must be >= interval_ms {iv} (GX Works3 rule)')
        to = iv
    row[0x33] = _pu(to, 4)
    row[0x34] = _pu(int(v['retries'] if v.get('retries') is not None else 3), 4)
    row[0x35] = _pu(int(v.get('monitor_s') or (30 if fixed else 0)), 4) if fixed else _pu(0, 4)
    row[0x36] = _str_enc(v.get('comment') or '')
    return row


_DEFAULT = dict(pattern='read', fixed=0, interval_ms=0, target=39, ip='', port=0, host_port=0, bit_points=0,
                word_points=0, local_bit='', local_word='', remote_bit='', remote_word='', timeout_ms=1000,
                retries=3, monitor_s=0, option=None, comment='')


def _renumber_conn(rows):
    """One connection number per remote endpoint (type, IP, port), in order of first use."""
    keys = {}
    for fld in rows:
        rem = DST if _u(fld.get(0x11, b'')) == 1 else SRC
        k = (fld.get(rem['type']), fld.get(rem['ip']), fld.get(rem['port']))
        keys.setdefault(k, len(keys) + 1)
        fld[0x39] = _pu(keys[k], 4)


def scpu_write(root, action, section=None, no=None, values=None):
    """action: add | set | delete | clear. values: dict with FIELDS names (set keeps unspecified fields)."""
    f, data, r = _one(root, ENET_SCPU, section)
    t = _scpu_table(data, r)
    rows = t.rows(min_field=0x10)
    values = dict(values or {})
    if action == 'clear':
        rows = []
    elif action == 'delete':
        if not no or not 1 <= no <= len(rows):
            raise ValueError(f'no must be 1..{len(rows)}')
        del rows[no - 1]
    elif action == 'set':
        if not no or not 1 <= no <= len(rows):
            raise ValueError(f'no must be 1..{len(rows)}')
        cur = _decode_row(rows[no - 1])
        if 'pattern' in values and values['pattern'] is not None and str(values['pattern']).lower()[:1] != cur['pattern'][:1]:
            if 'timeout_ms' not in values:
                cur['timeout_ms'] = 1000
        others = rows[:no - 1] + rows[no:]
        rows[no - 1] = _build_row(cur, values, others)
    elif action == 'add':
        rows.append(_build_row(_DEFAULT, values, rows))
    else:
        raise ValueError('action must be add | set | delete | clear')
    for i, fld in enumerate(rows):
        fld[0x10] = _pu(i + 1, 4)
    _renumber_conn(rows)
    t.set_rows(rows, min_field=0x10)
    for e in t.entries:
        if e[0] == 0x1:
            e[1] = _pu(len(rows), len(e[1]) or 4)
    _write(f, data, r, t)
    # "To Use or Not to Use Simple CPU Communication": on while any row exists (GX ignores the table otherwise)
    try:
        params.set_value(root, 'NID_ENET_SimpleCPUCommAvailability', '1' if rows else '0', os.path.basename(f))
    except ValueError:
        pass
    return os.path.basename(f), f'{len(rows)} setting(s), Simple CPU Communication {"enabled" if rows else "disabled"}'
