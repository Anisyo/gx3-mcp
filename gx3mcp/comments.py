"""Device comments (<hash>_DC.db): DEVICE_DATA + COMMENT_DATA, CmtNo 6 = comment text.
Bit-of-word comments: BitNo 0 = whole word, 1..16 = bit .0 .. .F."""
import re

# DevCode values observed in real GX Works3 projects (R/FX5). Extend when a new one is confirmed.
DEVCODE = {'M': 1, 'SM': 2, 'X': 16, 'Y': 17, 'D': 32, 'SD': 33, 'W': 48, 'T': 66}
HEX = {'X', 'Y', 'W', 'B', 'SW', 'SB'}
CMT = 6
RX = re.compile(r'^(SM|SD|SW|SB|X|Y|M|D|W|T|L|B|F|C|R|ZR)([0-9A-Fa-f]+)(?:\.([0-9A-Fa-f]))?$')


def parse(dev):
    m = RX.match(dev.strip().upper())
    if not m:
        raise ValueError(f'bad device {dev!r}')
    t, no, bit = m.groups()
    if t not in DEVCODE:
        raise ValueError(f'comments for {t} devices not supported yet (known: {", ".join(DEVCODE)})')
    n = int(no, 16 if t in HEX else 10)
    return DEVCODE[t], n, (int(bit, 16) + 1 if bit is not None else 0)


def fmt(code, no, bit):
    t = {v: k for k, v in DEVCODE.items()}.get(code, f'?{code}:')
    s = t + (format(no, 'X') if t in HEX else str(no))
    return s + ('.' + format(bit - 1, 'X') if bit else '')


def read(conn, pattern=None, device_prefix=None, limit=500):
    rows = conn.execute('select d.DevCode, d.DevNoHigh, d.DevNoLow, d.BitNo, d.ExtCode, d.ExtNo, c.CmtData '
                        'from DEVICE_DATA d join COMMENT_DATA c on c.DeviceSEQ = d.SEQ '
                        'where c.CmtNo = ? and coalesce(c.DelFlag, 0) = 0 and d.IsLocal = 0 '
                        'order by d.DevCode, d.DevNoLow, d.BitNo', (CMT,)).fetchall()
    rx = re.compile(pattern, re.I) if pattern else None
    out = []
    for code, hi, lo, bit, ext, extno, txt in rows:
        if ext:
            name = f'U{format(extno, "X")}\\G{(hi << 16) | lo}' + (f'.{format(bit - 1, "X")}' if bit else '')
        else:
            name = fmt(code, (hi << 16) | lo, bit or 0)
        if device_prefix and not re.match(re.escape(device_prefix.upper()) + r'[0-9A-F]', name):
            continue
        if rx and not (rx.search(txt or '') or rx.search(name)):
            continue
        out.append((name, txt))
        if len(out) >= limit:
            break
    return out


def write(conn, items):
    """items: {device: text}; empty text deletes"""
    n = 0
    for dev, txt in items.items():
        code, no, bit = parse(dev)
        hi, lo = no >> 16, no & 0xFFFF
        row = conn.execute('select SEQ from DEVICE_DATA where DevCode=? and ExtCode=0 and ExtNo=0 and IsLocal=0 '
                           'and DevNoHigh=? and DevNoLow=? and BitNo=?', (code, hi, lo, bit)).fetchone()
        if not txt:
            if row:
                conn.execute('delete from COMMENT_DATA where DeviceSEQ=? and CmtNo=?', (row[0], CMT))
                n += 1
            continue
        if row:
            seq = row[0]
        else:
            seq = conn.execute('insert into DEVICE_DATA(DevCode,ExtCode,ExtNo,IsLocal,DevNoHigh,DevNoLow,BitNo) '
                               'values(?,0,0,0,?,?,?)', (code, hi, lo, bit)).lastrowid
        if conn.execute('update COMMENT_DATA set CmtData=?, DelFlag=0 where DeviceSEQ=? and CmtNo=?',
                        (txt, seq, CMT)).rowcount == 0:
            conn.execute('insert into COMMENT_DATA(DeviceSEQ,CmtNo,CmtData,DelFlag) values(?,?,?,0)', (seq, CMT, txt))
        n += 1
    conn.commit()
    return n
