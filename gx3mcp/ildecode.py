"""MIL record (GX Works3 MilDB) -> IL instruction list, the same IL that ilcore.to_mil/to_ld accept."""
import struct

from .mil2il import decode, P, fmt_dev

LT = {'l': 'LD', 'a': 'AND', 'o': 'OR'}
CMP_IL = {'EQ': '=', 'NE': '<>', 'GT': '>', 'LT': '<', 'GE': '>=', 'LE': '<='}
CMP_PRE = {'A16s': '', 'A32s': 'D', 'Ar32': 'E'}


class Unsupported(Exception):
    pass


def operand(a, labels=None):
    if not isinstance(a, dict):
        return str(a)
    k = a['_']
    if k == 'd':
        try:
            return fmt_dev(a['s'], int(a['a']))
        except ValueError:
            raise Unsupported(f'device {a}')
    if k == 'c':
        s, v = a['s'], a['v']
        if s == 'Dots':
            return v
        if s.startswith('K'):
            if 't' in a and str(a['t']).startswith('T#'):
                raise Unsupported('TIME constant')
            return 'K' + v
        if s.startswith('H'):
            return 'H' + format(int(v), 'X')
        if s == 'String':
            return '"' + v + '"'
        if s.startswith('E'):
            if 't' in a:
                return 'E' + a['t']
            f = struct.unpack('>f', bytes.fromhex(v.zfill(8)))[0]
            return 'E' + ('%.7g' % f if '.' in '%.7g' % f or 'e' in '%.7g' % f else '%.7g.0' % f)
        raise Unsupported(f'constant {s}')
    if k == 'M':
        b, m = a['b'], a['m']
        base = operand(b, labels)
        if isinstance(m, dict) and m['_'] == 'd':
            return base + 'Z' + m['a']
        if isinstance(m, dict) and m['_'] == 'c' and m.get('s') == 'Ks':
            return 'K' + m['v'] + base
        return base + '.' + format(int(operand(m, labels)), 'X')
    if k in ('l', 'pl', 'I', 'A') and labels is not None:
        return labels.operand(a, lambda x: operand(x, labels))
    raise Unsupported(f'operand {k}')


def mil_to_il(data, labels=None):
    toks, body = decode(data)
    t = P(body, toks).val()
    out = []
    for mc in t['el']:
        if mc['_'] == 'ma':
            if mc.get('k') == '@FE/STATEMENT':
                return ['// ' + toks[0].strip()]
            raise Unsupported(f"macro {mc.get('k')}")
        op = mc['op']
        nm = op['op']
        args = [operand(x, labels) for x in mc.get('as', [])]
        if op['_'] == 'lct':
            base = LT[op['lt']]
            if nm in ('A', 'B'):
                suf = 'I' if nm == 'B' else {'p': 'P', 'f': 'F'}.get(op.get('ct'), '')
            elif nm in CMP_IL:
                vts = [x['vt'] for x in op.get('as', [])] if isinstance(op.get('as'), list) else []
                pre = CMP_PRE.get(vts[0] if vts else 'A16s')
                if pre is None:
                    raise Unsupported(f'compare type {vts}')
                suf = pre + CMP_IL[nm]
            else:
                raise Unsupported(f'contact {nm}')
            out.append(' '.join([base + suf] + args))
        elif op['_'] == 'sct':
            out.append(nm)
        elif op['_'] == 'cl':
            nm = {'AddOpe': '+'}.get(nm, nm)
            if op.get('ct') == 'p' and nm not in ('FF',) and not nm.endswith('P'):
                nm += 'P'
            out.append(' '.join([nm] + args))
        else:
            raise Unsupported(f"element {op['_']}")
    return out
