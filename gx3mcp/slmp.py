"""SLMP (MC protocol) 3E binary client over TCP for MELSEC iQ-R built-in Ethernet / RJ71EN71.
CPU side: Module Parameter > Ethernet Port > External Device Configuration must have an
'SLMP Connection Module' (TCP, port e.g. 5000), or use the built-in default SLMP port if enabled."""
import re
import socket
import struct

CODE = {'X': 0x9C, 'Y': 0x9D, 'M': 0x90, 'L': 0x92, 'F': 0x93, 'V': 0x94, 'B': 0xA0, 'D': 0xA8, 'W': 0xB4,
        'SM': 0x91, 'SD': 0xA9, 'SB': 0xA1, 'SW': 0xB5, 'R': 0xAF, 'ZR': 0xB0, 'Z': 0xCC,
        'TS': 0xC1, 'TC': 0xC0, 'TN': 0xC2, 'STS': 0xC7, 'STC': 0xC6, 'STN': 0xC8,
        'CS': 0xC4, 'CC': 0xC3, 'CN': 0xC5}
HEX = {'X', 'Y', 'B', 'W', 'SB', 'SW'}
BITDEV = {'X', 'Y', 'M', 'L', 'F', 'V', 'B', 'SM', 'SB', 'TS', 'TC', 'STS', 'STC', 'CS', 'CC'}
RX = re.compile(r'^(STS|STC|STN|SM|SD|SB|SW|ZR|TS|TC|TN|CS|CC|CN|X|Y|M|L|F|V|B|D|W|R|Z)([0-9A-F]+)$')


class SlmpError(Exception):
    pass


def parse(dev):
    d = dev.strip().upper()
    d = re.sub(r'^([TC])(?=\d)', r'\1N', d)
    m = RX.match(d)
    if not m:
        raise SlmpError(f'bad device {dev!r} (examples: D100, M0, X1F, W10, ZR0, TN0)')
    t, no = m.groups()
    return t, int(no, 16 if t in HEX else 10)


class Slmp:
    def __init__(self, host, port=5000, timeout=3.0):
        self.host, self.port, self.timeout = host, int(port), timeout

    def _req(self, cmd, sub, payload=b''):
        body = struct.pack('<HHH', 0x0010, cmd, sub) + payload
        frame = b'\x50\x00\x00\xFF\xFF\x03\x00' + struct.pack('<H', len(body)) + body
        with socket.create_connection((self.host, self.port), self.timeout) as s:
            s.settimeout(self.timeout)
            s.sendall(frame)
            head = self._recv(s, 9)
            if head[:2] != b'\xD0\x00':
                raise SlmpError('bad response header ' + head.hex())
            n = struct.unpack('<H', head[7:9])[0]
            rest = self._recv(s, n)
        end = struct.unpack('<H', rest[:2])[0]
        if end:
            raise SlmpError(f'PLC end code 0x{end:04X}' + (f' (info {rest[2:].hex()})' if len(rest) > 2 else ''))
        return rest[2:]

    @staticmethod
    def _recv(s, n):
        b = b''
        while len(b) < n:
            c = s.recv(n - len(b))
            if not c:
                raise SlmpError('connection closed')
            b += c
        return b

    def cpu_model(self):
        r = self._req(0x0101, 0)
        return r[:16].decode('ascii', 'ignore').strip(), struct.unpack('<H', r[16:18])[0]

    def read_words(self, dev, count):
        t, no = parse(dev)
        r = self._req(0x0401, 0, struct.pack('<I', no)[:3] + bytes([CODE[t]]) + struct.pack('<H', count))
        return list(struct.unpack('<%dH' % count, r[:2 * count]))

    def read_bits(self, dev, count):
        t, no = parse(dev)
        r = self._req(0x0401, 1, struct.pack('<I', no)[:3] + bytes([CODE[t]]) + struct.pack('<H', count))
        out = []
        for b in r:
            out += [b >> 4 & 1, b & 1]
        return out[:count]

    def write_words(self, dev, values):
        t, no = parse(dev)
        p = struct.pack('<I', no)[:3] + bytes([CODE[t]]) + struct.pack('<H', len(values))
        p += b''.join(struct.pack('<H', v & 0xFFFF) for v in values)
        self._req(0x1401, 0, p)

    def write_bits(self, dev, values):
        t, no = parse(dev)
        v = list(values) + ([0] if len(values) % 2 else [])
        p = struct.pack('<I', no)[:3] + bytes([CODE[t]]) + struct.pack('<H', len(values))
        p += bytes(((v[i] & 1) << 4) | (v[i + 1] & 1) for i in range(0, len(v), 2))
        self._req(0x1401, 1, p)

    def run(self, force=False, clear=0):
        self._req(0x1001, 0, struct.pack('<HBB', 3 if force else 1, clear, 0))

    def stop(self):
        self._req(0x1002, 0, struct.pack('<H', 1))


def is_bit(dev):
    return parse(dev)[0] in BITDEV
