"""IL text -> GX Works3 LadderBlocks (LDDB) + MIL (MilDB) records.

IL syntax (one rung = list of instruction strings):
  LD/LDI/LDP/LDF/AND/ANDI/ANDP/ANDF/OR/ORI/ORP/ORF <bitdev>
  LD=,AND=,OR=,LD<>,AND<>,OR<> <s1> <s2>        (16-bit compare)
  ORB ANB MPS MRD MPP
  OUT <bit> | OUT <T/C> K<n> | SET | RST | FF | MOV(P) s d | DECO s d n | FMOV s d n
  FOR n | NEXT | INC d | + s1 s2 d | END
Statement rung: '// text'
Devices: X/Y/W hex, W1.A bit-of-word, D500Z0 indexed, K<n> constant.
"""
import re, uuid
from . import instdb

HEXDEV = {'X', 'Y', 'W', 'B', 'SW', 'SB'}  # hex-numbered devices
BITINST = {'OUT', 'SET', 'RST', 'FF'}
SIG = {  # instruction -> (MIL token, LD token, ct, [vt...])
    'SET': ('SET', 'SET', 'a', ['Abl']), 'RST': ('RST', 'RST', 'a', ['Abl']),
    'FF': ('FF', 'FF', 'p', ['Abl']),
    'MOV': ('MOV', 'MOV', 'a', ['A16', 'A16']), 'MOVP': ('MOV', 'MOVP', 'p', ['A16', 'A16']),
    'DECO': ('DECO', 'DECO', 'a', ['Aea', 'Aea', 'A16']),
    'FMOV': ('FMOV', 'FMOV', 'a', ['A16', 'A16', 'A16']),
    'FOR': ('FOR', 'FOR', 'a', ['A16']), 'NEXT': ('NEXT', 'NEXT', 'a', None),
    'INC': ('INC', 'INC', 'a', ['A16s']), '+': ('AddOpe', '+', 'a', ['A16s', 'A16s', 'A16s']),
    'END': ('END', 'END', 'a', None),
}
CMP = {'=': ('EQ', '='), '<>': ('NE', '<>'), '>': ('GT', '>'), '<': ('LT', '<'), '>=': ('GE', '>='), '<=': ('LE', '<=')}
CMPVT = {'': 'A16s', 'D': 'A32s', 'E': 'Ar32'}   # LD= / LDD= / LDE=  (D/E: unverified in GX Works3)


def lookup(op, argc=None):
    s = SIG.get(op) or instdb.sig(op, argc)
    if s is None:
        raise ValueError(f'unknown instruction {op!r} (not in GX Works3 MlibDatabase)')
    return s


class Emitter:
    """Collects '#' tokens in order of appearance."""
    def __init__(self):
        self.toks = []
        self.ist = []

    def t(self, tok):
        self.toks.append(tok)
        return '#'

    def finish(self, body):
        return 'V1:%d:' % len(self.toks) + ''.join('%d:' % len(t) for t in self.toks) + \
            ''.join(t + ':' for t in self.toks) + body


DEVRE = r'(SM|SD|SW|SB|ZR|LST|LT|LC|LZ|ST|CN|TN|RD|[XYMDWTCLBFZRVSNPJ])'


def dev(em, s, vt='A16'):
    """IL operand text -> ladder operand tree"""
    m = re.fullmatch(r'K(-?\d+)', s)
    if m:
        return 'c{s=%s:v=%s:si=s}' % (em.t('K_2' if vt.startswith('A32') else 'K_1'), m.group(1))
    m = re.fullmatch(r'H([0-9A-Fa-f]+)', s)
    if m:
        return 'c{s=%s:v=%d:si=%s}' % (em.t('H_2' if vt.startswith('A32') else 'H_1'), int(m.group(1), 16),
                                      's' if vt.endswith('s') else 'u')
    m = re.fullmatch(r'E(-?[0-9.]+(?:[eE][-+]?\d+)?)', s)
    if m:
        import struct
        bits = struct.unpack('>I', struct.pack('>f', float(m.group(1))))[0]
        return 'c{s=%s:v=%X}' % (em.t('E_2n'), bits)
    m = re.fullmatch(r'"(.*)"', s)
    if m:
        return 'c{s=%s:v=%s:t=%s}' % (em.t('String'), em.t(m.group(1)), em.t(s))
    m = re.fullmatch(r'K(\d)' + DEVRE + r'([0-9A-F]+)', s)          # digit specified: K2Y40
    if m:
        b = 'd{s=%s:a=%d:vt=nn}' % (em.t(m.group(2)), num(m.group(2), m.group(3)))
        return 'M{b=%s:m=c{s=%s:v=%s}}' % (b, em.t('Ks'), m.group(1))
    m = re.fullmatch(DEVRE + r'([0-9A-F]+)Z(\d+)', s)               # index modification
    if m:
        b = 'd{s=%s:a=%d:vt=nn}' % (em.t(m.group(1)), num(m.group(1), m.group(2)))
        return 'M{b=%s:m=d{s=%s:a=%s:vt=nn}}' % (b, em.t('Zs'), m.group(3))
    m = re.fullmatch(DEVRE + r'([0-9A-F]+)\.([0-9A-F])', s)         # bit of word
    if m:
        b = 'd{s=%s:a=%d:vt=nn}' % (em.t(m.group(1)), num(m.group(1), m.group(2)))
        return 'M{b=%s:m=c{s=%s:v=%d}}' % (b, em.t('Dots'), int(m.group(3), 16))
    m = re.fullmatch(DEVRE + r'([0-9A-F]+)', s)
    if m:
        return 'd{s=%s:a=%d:vt=nn}' % (em.t(m.group(1)), num(m.group(1), m.group(2)))
    lab = getattr(em, 'labels', None)
    if lab is not None:
        return lab.encode(em, s, getattr(em, 'local_tables', ()))
    raise ValueError('bad device ' + s)


def num(t, n):
    return int(n, 16) if t in HEXDEV else int(n)


def asl(vts):
    return ':as=[' + ':'.join('as{vt=%s}' % v for v in vts) + ']'


# ---------------------------------------------------------------- parsing
CONTACT = re.compile(r'^(LD|AND|OR)(I|P|F|[DE]?(?:=|<>|>=|<=|>|<))?$')
SERIES_OP = {'INV', 'MEP', 'MEF'}


def split(ins):
    m = re.fullmatch(r'\s*INLINE_ST\s*\{(.*)\}\s*', ins, re.S)
    if m:        # inline ST box: the ST text is one argument
        t = m.group(1)
        return 'INLINE_ST', [t.strip('\n') if '\n' in t.strip() else t.strip()]
    p = re.findall(r'"[^"]*"|\S+', ins)
    return p[0], p[1:]


def is_contact(op):
    return bool(CONTACT.match(op)) or op in SERIES_OP


class Node:
    pass


class C(Node):  # contact
    def __init__(self, op, args):
        if op in SERIES_OP:
            self.kind, self.args, self.w, self.h = op, [], 1, 1
            return
        m = CONTACT.match(op)
        self.kind = m.group(2) or ''
        self.args = args
        self.w = 3 if self.kind.lstrip('DE') in CMP and self.kind not in ('', 'D', 'E') else 1
        self.h = 1


class S(Node):
    def __init__(self, a, b):
        self.items = (a.items if isinstance(a, S) else [a]) + (b.items if isinstance(b, S) else [b])
        self.w = sum(i.w for i in self.items)
        self.h = max(i.h for i in self.items)


class Par(Node):
    def __init__(self, a, b):
        self.items = (a.items if isinstance(a, Par) else [a]) + (b.items if isinstance(b, Par) else [b])
        self.w = max(i.w for i in self.items)
        self.h = sum(i.h for i in self.items)


class Out:
    def __init__(self, op, args):
        self.op, self.args = op, args
        if (op == 'OUT' and len(args) == 1) or op == 'INLINE_ST':
            self.w = 1
        else:
            self.w = 1 + len(args)


class Branch:
    def __init__(self, expr, children):
        self.expr, self.children = expr, children


def parse_rung(il):
    toks = [split(i) for i in il]
    pos = [0]

    def peek():
        return toks[pos[0]] if pos[0] < len(toks) else (None, None)

    def expr(top=False):
        cur, stack = None, []
        EMPTY = 'EMPTY'
        while True:
            op, args = peek()
            if op is None:
                break
            if is_contact(op):
                pos[0] += 1
                c = C(op, args)
                if op.startswith('LD'):
                    if cur is not None:
                        stack.append(cur)
                    elif not top:
                        stack.append(EMPTY)
                    cur = c
                elif op.startswith('AND') or op in SERIES_OP:
                    cur = c if cur is None else S(cur, c)
                else:
                    cur = Par(cur, c)
            elif op == 'ORB':
                pos[0] += 1
                pv = stack.pop()
                assert pv is not EMPTY, il
                cur = Par(pv, cur)
            elif op == 'ANB':
                pos[0] += 1
                pv = stack.pop()
                cur = cur if pv is EMPTY else S(pv, cur)
            else:
                break
        while stack and stack[-1] is EMPTY and len(stack) == 1:
            stack.pop()  # LD at branch start without ANB (not expected)
        assert not stack, il
        return cur

    def branch(top=False):
        e = expr(top)
        ch = []
        while True:
            op, args = peek()
            if op is None or op in ('MRD', 'MPP'):
                break
            if op == 'MPS':
                pos[0] += 1
                while True:
                    ch.append(branch())
                    op2, _ = peek()
                    pos[0] += 1
                    if op2 == 'MRD':
                        continue
                    assert op2 == 'MPP', il
                    ch.append(branch())
                    break
                break
            elif is_contact(op):
                ch.append(branch())
            else:
                pos[0] += 1
                ch.append(Out(op, args))
        return Branch(e, ch)

    b = branch(True)
    assert pos[0] == len(toks), il
    return b


# ---------------------------------------------------------------- MIL
class NoMil(Exception):
    """rung is valid ladder but its MIL form is not known -> write LD only"""


def mil_contact(em, op, args):
    if op in SERIES_OP:
        raise NoMil(op)
    m = CONTACT.match(op)
    lt = {'LD': 'l', 'AND': 'a', 'OR': 'o'}[m.group(1)]
    k = m.group(2) or ''
    if k.lstrip('DE') in CMP and k not in ('',):
        pre, cmp = (k[0], k[1:]) if k[0] in 'DE' else ('', k)
        vt = CMPVT[pre]
        tok = em.t(CMP[cmp][0])
        a = ':'.join(dev(em, x, vt) for x in args)
        return 'mc{op=lct{op=%s:lt=%s:ct=a%s}:as=[%s]}' % (tok, lt, asl([vt, vt]), a)
    tok = em.t('B' if k == 'I' else 'A')
    ct = {'P': 'p', 'F': 'f'}.get(k, 'a')
    return 'mc{op=lct{op=%s:lt=%s:ct=%s%s}:as=[%s]}' % (tok, lt, ct, asl(['Abl']), dev(em, args[0]))


def mil_out(em, op, args):
    if op == 'OUT':
        tok = em.t('OUT')
        vts = ['Abl'] if len(args) == 1 else ['Abl', 'A16']
        return 'mc{op=cl{op=%s:ct=a%s}:as=[%s]}' % (tok, asl(vts), ':'.join(dev(em, a) for a in args))
    mt, lt, ct, vts = lookup(op, len(args))
    if op in instdb.NOMIL:
        raise NoMil(op)
    tok = em.t(mt)
    if vts is None:
        return 'mc{op=cl{op=%s:ct=%s}}' % (tok, ct)
    if len(vts) != len(args):
        raise ValueError(f'{op} needs {len(vts)} operands, got {len(args)}')
    return 'mc{op=cl{op=%s:ct=%s%s}:as=[%s]}' % (tok, ct, asl(vts), ':'.join(dev(em, a, v) for a, v in zip(args, vts)))


def to_mil(il, labels=None, local_tables=()):
    em = Emitter()
    em.labels, em.local_tables = labels, local_tables
    if il[0].split(None, 1)[0].upper() == 'FBCALL':
        raise NoMil('FB call')      # GX Works3 builds the MIL of an FB box on Rebuild All
    if il[0].startswith('//'):
        txt = ' ' + il[0][2:].strip()
        em.toks = [txt, 'i']
        return em.finish('ms{el=[ma{k=@FE/STATEMENT:ps=[p{k=TEXT:v=#}:p{k=TYPE:v=#}]}]}')
    parts = []
    for ins in il:
        op, args = split(ins)
        if op == 'INLINE_ST':
            raise NoMil('inline ST')     # GX Works3 compiles the box on Rebuild All
        if is_contact(op):
            parts.append(mil_contact(em, op, args))
        elif op in ('ORB', 'ANB', 'MPS', 'MRD', 'MPP'):
            parts.append('mc{op=sct{op=%s:ct=a}}' % em.t(op))
        else:
            parts.append(mil_out(em, op, args))
    return em.finish('ms{el=[' + ':'.join(parts) + ']}')


# ---------------------------------------------------------------- LD grid
def layout(il):
    """returns (cells{(c,r):(kind,data)}, verticals set, width, height)"""
    b = parse_rung(il)
    cells, vs = {}, set()
    maxw = [0]
    maxr = [0]

    def put(c, r, v):
        cells[(c, r)] = v
        maxr[0] = max(maxr[0], r)

    def place(n, c, r, w):
        """place node n in box starting (c,r) width w (fill to w)"""
        if isinstance(n, C):
            put(c, r, ('ct', n))
            for k in range(n.w, w):
                put(c + k, r, ('-', None))
            return
        if isinstance(n, S):
            x = c
            for i, it in enumerate(n.items):
                iw = it.w if i < len(n.items) - 1 else w - (x - c)
                place(it, x, r, iw)
                x += it.w if i < len(n.items) - 1 else iw
            return
        if isinstance(n, Par):
            rr = r
            for i, it in enumerate(n.items):
                place(it, c, rr, w)
                if i > 0:
                    for k in range(prev_r + 1, rr + 1):
                        if c > 0:
                            vs.add((c, k))
                        vs.add((c + w, k))
                prev_r = rr
                rr += it.h
            return
        raise TypeError(n)

    def place_branch(br, c, r):
        """returns rows used"""
        if br.expr is not None:
            place(br.expr, c, r, br.expr.w)
            f = c + br.expr.w
            h0 = br.expr.h
        else:
            f, h0 = c, 1
        rr = r
        first = True
        for ch in br.children:
            if not first:
                for k in range(prev + 1, rr + 1):
                    vs.add((f, k))
            prev = rr
            if isinstance(ch, Out):
                put(f, rr, ('cl', ch))
                maxw[0] = max(maxw[0], f + ch.w)
                used = 1
            else:
                used = place_branch(ch, f, rr)
            rr += used
            first = False
        return max(rr - r, h0)

    h = place_branch(b, 0, 0)
    return cells, vs, maxw[0], h


def ld_elem(em, kind, n, c, r):
    if kind == '-':
        return 'e{s=-:pos=%d,%d}' % (c, r)
    if kind == 'ct':
        k = n.kind
        if k in SERIES_OP:
            tok = em.t('INV' if k == 'INV' else 'ME')
            ct = {'INV': 'a', 'MEP': 'p', 'MEF': 'f'}[k]
            return 'e{s=ce{op=ct{op=%s:ct=%s}}:pos=%d,%d}' % (tok, ct, c, r)
        if n.w == 3:
            pre, cmp = (k[0], k[1:]) if k[0] in 'DE' else ('', k)
            vt = CMPVT[pre]
            tok = em.t(CMP[cmp][1])
            a = ':'.join(dev(em, x, vt) for x in n.args)
            return 'e{s=ce{op=ct{op=%s:ct=a%s}:args=[%s]}:pos=%d,%d}' % (tok, asl([vt, vt]), a, c, r)
        tok = em.t('b' if k == 'I' else 'a')
        ct = {'P': 'p', 'F': 'f'}.get(k, 'a')
        return 'e{s=ce{op=ct{op=%s:ct=%s%s}:args=[%s]}:pos=%d,%d}' % (tok, ct, asl(['Abl']), dev(em, n.args[0]), c, r)
    # coil
    op, args = n.op, n.args
    if op == 'INLINE_ST':
        g = uuid.uuid4()
        em.ist.append(('_guid/' + str(g), args[0]))
        return 'e{s=ist{st=%s:t=%s:dim=1x1}:pos=%d,%d}' % (em.t('.I+ST' + g.hex), em.t(''), c, r)
    if op == 'OUT':
        tok = em.t('c' if len(args) == 1 else 'OUT__16')
        vts = ['Abl'] if len(args) == 1 else ['Abl', 'A16']
        return 'e{s=ce{op=cl{op=%s:ct=a%s}:args=[%s]}:pos=%d,%d}' % (tok, asl(vts), ':'.join(dev(em, a) for a in args), c, r)
    mt, lt, ct, vts = lookup(op, len(args))
    tok = em.t(lt)
    if vts is None:
        return 'e{s=ce{op=cl{op=%s:ct=%s}}:pos=%d,%d}' % (tok, ct, c, r)
    return 'e{s=ce{op=cl{op=%s:ct=%s%s}:args=[%s]}:pos=%d,%d}' % (tok, ct, asl(vts), ':'.join(dev(em, a, v) for a, v in zip(args, vts)), c, r)


def to_ld(il, labels=None, local_tables=(), ist_out=None):
    """returns (data, blocktype, rowsize); inline ST boxes are appended to ist_out as (block id, ST text)"""
    if il[0].startswith('//'):
        em = Emitter()
        em.toks = [' ' + il[0][2:].strip()]
        return em.finish('st{st=c{t=#:st=i}:dim=0x1}'), 1, 1
    if il == ['END']:
        return 'V1:0:end{type=end:dim=1x1}', 5, 1
    em = Emitter()
    em.labels, em.local_tables = labels, local_tables
    if il[0].split(None, 1)[0].upper() == 'FBCALL':
        if len(il) != 1:
            raise ValueError('FBCALL must be a rung of its own')
        body, h = fbcall(em, il[0], labels, local_tables)
        return em.finish(body), 4, h
    em.ist = []
    fg, h = _fg(em, il)
    if em.ist:
        if ist_out is None:
            raise ValueError('inline ST needs ist_out')
        ist_out.extend(em.ist)
        h = max(h, 2)
    return em.finish('cb{%s}' % fg), 0, h


def _fg(em, il, coils_first=False):
    cells, vs, w, h = layout(il)
    order = sorted(cells, key=lambda p: ((0 if cells[p][0] != 'cl' else 1) ^ coils_first, p[1], p[0]))
    es = [ld_elem(em, cells[p][0], cells[p][1], p[0], p[1]) for p in order]
    body = 'fg=fg{dim=%dx%d:es=[%s]' % (w, h, ':'.join(es))
    if vs:
        body += ':vs=[' + ':'.join('v{pos=%d,%d}' % v for v in sorted(vs, key=lambda v: (v[0], v[1]))) + ']'
    return body + '}', h


PIN_VT = {'DINT': 'A32s', 'DWORD': 'A32', 'REAL': 'Ar32', 'BOOL': 'Abl', 'INT': 'A16s', 'WORD': 'A16'}


def fbcall(em, line, labels, local_tables=()):
    """'FBCALL inst pin:=x pin=>y pin=>{LD inst.pin; OUT M0}' -> ladder FB box (blocktype 4)"""
    toks = re.findall(r'\S+?(?::=|=>)\{[^}]*\}|\S+', line)
    if len(toks) < 2:
        raise ValueError('FBCALL <instance> pin:=value ... pin=>device')
    if labels is None:
        raise ValueError('FBCALL needs the project labels')
    inst = toks[1]
    lid = labels._find(inst, list(local_tables) + labels.tables('global'))
    if lid is None:
        raise ValueError(f'FB instance {inst!r} not found (declare it as a label of the FB type first)')
    _, tab, row = lid.split('/')
    deft = labels.rel.get((tab, int(row)))
    if deft is None:
        raise ValueError(f'{inst!r} is not an FB instance')
    rn = getattr(labels, 'rowno', {})
    pins = sorted(((rid, r) for (t, rid), r in labels.rows.items() if t == deft), key=lambda x: (rn.get((deft, x[0]), x[0]), x[0]))
    ins = [(rid, r) for rid, r in pins if r['cls'] in ('VAR_INPUT', 'VAR_IN_OUT') and r['name'] != 'EN']
    outs = [(rid, r) for rid, r in pins if r['cls'] == 'VAR_OUTPUT' and r['name'] != 'ENO']
    given_in, given_out = {}, {}
    for t in toks[2:]:
        m = re.fullmatch(r'(\w+):=(.+)', t) or re.fullmatch(r'(\w+)=>(.+)', t)
        if not m:
            raise ValueError(f'FBCALL argument {t!r}: use pin:=value or pin=>device')
        (given_in if ':=' in t[:len(m.group(1)) + 2] else given_out)[m.group(1)] = m.group(2)
    for d, lst, what in ((given_in, ins, 'input'), (given_out, outs, 'output')):
        bad = [k for k in d if k not in {r['name'] for _, r in lst}]
        if bad:
            raise ValueError(f'{inst}: no {what} {bad}; {what}s: {[r["name"] for _, r in lst]}')

    def pin(rid, r, val, out):
        pid = 'l{id=%s}' % em.t(f'_lid/{deft}/{rid}')
        if val is None:
            return 'vag{l=%s}' % pid
        if r['type'] == 'BOOL' and not val.startswith('{'):
            # GX Works3 wires a BOOL pin through ladder: contact -> input pin, output pin -> coil
            val = '{LD %s; OUT %s}' % (f'{inst}.{r["name"]}', val) if out else '{LD %s}' % val
        if val.startswith('{'):
            # a ladder network on the pin: input = contacts driving the pin, output = network fed by the pin
            il = [x.strip() for x in val[1:-1].split(';') if x.strip()]
            if not out:
                il.append(f'OUT {inst}.{r["name"]}')
            fg, _ = _fg(em, il, coils_first=not out)
            fg = re.sub(r'dim=(\d+)x', lambda m: 'dim=%dx' % (int(m.group(1)) + 4), fg, count=1)   # as GX Works3 sizes it
            return 'cbag{l=%s:%s}' % (pid, fg)
        return 'vag{l=%s:v=%s}' % (pid, dev(em, val, PIN_VT.get(r['type'], 'A16')))

    dn, inn, bd = em.t(labels.by_id[lid]['type']), em.t(lid), em.t('1')
    ig = [pin(rid, r, given_in.get(r['name']), False) for rid, r in ins]
    og = [pin(rid, r, given_out.get(r['name']), True) for rid, r in outs]
    h = max(len(ins), len(outs)) + 1
    return 'fbcs{fb=fb{dn=%s:in=%s:bd=%s}:dim=13x%d:ig=[%s]:og=[%s]}' % (dn, inn, bd, h, ':'.join(ig), ':'.join(og)), h


def new_id():
    return '_guid/' + str(uuid.uuid4())
