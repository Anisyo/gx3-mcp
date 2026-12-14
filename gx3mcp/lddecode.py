"""LadderBlocks grid (cb{fg{...}}) -> IL instruction list (same IL as ilcore accepts).

The grid is turned into a graph: node = (column boundary x, row). A contact at (c,r) of width w joins
(c,r)->(c+w,r); '-' fillers join (c,r)->(c+1,r); v{pos=c,r} merges (c,r-1) with (c,r); column 0 is the
left rail. Expressions are rebuilt by series/parallel reduction with dominators, output forks become
MPS/MRD/MPP exactly like GX Works3's own conversion.
"""
import re
from .mil2il import decode, P
from .ildecode import operand, Unsupported

CMP_LD = {'=', '<>', '>', '<', '>=', '<='}
CMP_PRE = {'A16s': '', 'A32s': 'D', 'Ar32': 'E', 'A16': '', 'A32': 'D'}


class UF:
    def __init__(self):
        self.p = {}

    def f(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def u(self, a, b):
        a, b = self.f(a), self.f(b)
        if a != b:
            if b < a:
                a, b = b, a
            self.p[b] = a


def _pos(s):
    c, r = s.split(',')
    return int(c), int(r)


def _vts(op):
    a = op.get('as')
    return [x['vt'] for x in a] if isinstance(a, list) else []


def contact_text(op, args, labels):
    nm, ct = op['op'], op.get('ct', 'a')
    a = [operand(x, labels) for x in args]
    if nm in ('a', 'b'):
        if nm == 'b':
            return 'I', a, 1
        return {'p': 'P', 'f': 'F'}.get(ct, ''), a, 1
    if nm == 'INV':
        return ('*INV',), [], 1
    if nm == 'ME':
        return ('*MEP' if ct == 'p' else '*MEF',), [], 1
    if nm in CMP_LD:
        v = _vts(op)
        pre = CMP_PRE.get(v[0] if v else 'A16s')
        if pre is None:
            raise Unsupported(f'compare {v}')
        return pre + nm, a, 3
    raise Unsupported(f'contact op {nm}')


def coil_text(op, args, labels):
    nm = op['op']
    a = [operand(x, labels) for x in args]
    if nm == 'c':
        return 'OUT', a
    if nm.startswith('OUT__'):
        return 'OUT', a
    if nm == '+':
        return '+', a
    return nm, a


def ld_to_il(data, labels=None, ist=None):
    toks, body = decode(data)
    t = P(body, toks).val()
    kind = t['_']
    if kind == 'st':
        return ['// ' + toks[0].strip()] if toks else ['//']
    if kind == 'end':
        return ['END']
    if kind == 'fbcs':
        return [fbcall_text(t, labels)]
    if kind != 'cb':
        raise Unsupported(f'block {kind}')
    return fg_to_il(t['fg'], labels, ist)


def fbcall_text(t, labels):
    """ladder FB box -> 'FBCALL inst pin:=x ... pin=>y' (an output feeding a ladder network: pin=>{IL; IL})"""
    from .ildecode import operand as opnd
    nm = (lambda i: labels.name(i)) if labels else (lambda i: i)
    parts = ['FBCALL', nm(t['fb']['in'])]
    for g in t.get('ig') or []:
        pin = nm(g['l']['id']).split('.')[-1]
        if g['_'] == 'cbag':       # input driven by a contact network: its coil is OUT inst.pin
            il = [x for x in fg_to_il(g['fg'], labels) if not (x.startswith('OUT ') and x.endswith('.' + pin))]
            one = len(il) == 1 and re.fullmatch(r'LD (\S+)', il[0])
            parts.append(f"{pin}:={one.group(1)}" if one else f"{pin}:={{{'; '.join(il)}}}")
        elif 'v' in g:
            parts.append(f"{pin}:={opnd(g['v'], labels)}")
    for g in t.get('og') or []:
        pin = nm(g['l']['id']).split('.')[-1]
        if g['_'] == 'cbag':
            il = fg_to_il(g['fg'], labels)
            inst = nm(t['fb']['in'])
            one = len(il) == 2 and il[0] == f'LD {inst}.{pin}' and re.fullmatch(r'OUT (\S+)', il[1])
            parts.append(f"{pin}=>{one.group(1)}" if one else f"{pin}=>{{{'; '.join(il)}}}")
        elif 'v' in g:
            parts.append(f"{pin}=>{opnd(g['v'], labels)}")
    return ' '.join(parts)


def ist_id(tok):
    """'.I+ST<32 hex>' (inline ST box reference) -> IstBlocks id"""
    h = tok[5:]
    return '_guid/%s-%s-%s-%s-%s' % (h[:8], h[8:12], h[12:16], h[16:20], h[20:32])


def fg_to_il(fg, labels, ist=None):
    uf = UF()
    edges, outs = [], []
    maxr = 0
    for e in fg.get('es', []):
        s = e['s']
        c, r = _pos(e['pos'])
        maxr = max(maxr, r)
        if s == '-':
            edges.append(((c, r), (c + 1, r), None))
            continue
        if isinstance(s, dict) and s['_'] == 'ist':
            txt = (ist or {}).get(ist_id(s.get('st', '')))
            if txt is None:
                raise Unsupported('inline ST box (text not found)')
            outs.append(((c, r), ('INLINE_ST', ['{\n%s\n}' % txt])))
            continue
        if not isinstance(s, dict) or s['_'] != 'ce':
            raise Unsupported(f'element {s if isinstance(s, str) else s.get("_")}')
        op = s['op']
        args = s.get('args', [])
        if op['_'] == 'ct':
            suf, a, w = contact_text(op, args, labels)
            edges.append(((c, r), (c + w, r), (suf, a)))
        elif op['_'] == 'cl':
            outs.append(((c, r), coil_text(op, args, labels)))
        else:
            raise Unsupported(f'op {op["_"]}')
    for v in fg.get('vs', []):
        c, r = _pos(v['pos'])
        uf.u((c, r - 1), (c, r))
    for r in range(maxr + 1):
        uf.u((0, 0), (0, r))
    N = uf.f
    E = [(N(a), N(b), lab, a[1]) for a, b, lab in edges]
    O = [(N(n), ins, n[1]) for n, ins in outs]
    rail = N((0, 0))
    return emit_rung(rail, E, O)


# ------------------------------------------------------------------ graph -> expression tree
def emit_rung(rail, E, O):
    preds = {}
    for a, b, lab, _r in E:
        preds.setdefault(b, []).append((a, lab))
    order = sorted({rail} | {e[0] for e in E} | {e[1] for e in E} | {o[0] for o in O})

    def reach_from(start):
        R = {start}
        for n in order:
            if n in R:
                continue
            if any(a in R for a, _ in preds.get(n, [])):
                R.add(n)
        return R

    def doms(start, R):
        D = {start: {start}}
        for n in order:
            if n == start or n not in R:
                continue
            ps = [a for a, _ in preds.get(n, []) if a in R]
            if not ps:
                continue
            s = set.intersection(*(D[a] for a in ps if a in D)) if all(a in D for a in ps) else set()
            D[n] = s | {n}
        return D

    succ = {}
    for a, b, lab, _r in E:
        succ.setdefault(a, []).append(b)

    def coreach(end):
        C = {end}
        for n in reversed(order):
            if n in C:
                continue
            if any(b in C for b in succ.get(n, [])):
                C.add(n)
        return C

    def seg(start, end, R, D):
        """series/parallel reduction of the subgraph start->end; returns tree or None (=TRUE)"""
        if end == start:
            return None
        C = coreach(end)
        keep = (R & C) | {start, end}
        es = [[a, b, (('c', lab, rw) if lab is not None else None)] for a, b, lab, rw in E if a in keep and b in keep
              and a in R and b in C]
        changed = True
        while changed and not (len(es) == 1 and es[0][0] == start and es[0][1] == end):
            changed = False
            # parallel merge
            by = {}
            for e in es:
                by.setdefault((e[0], e[1]), []).append(e)
            for k, grp in by.items():
                if len(grp) > 1:
                    if any(g[2] is None for g in grp):
                        raise Unsupported('wire bypass in parallel')
                    rows = sorted(grp, key=lambda g: _minrow(g[2]))
                    es = [e for e in es if (e[0], e[1]) != k] + [[k[0], k[1], ('par', [g[2] for g in rows])]]
                    changed = True
                    break
            if changed:
                continue
            # series merge
            ins, outs_ = {}, {}
            for e in es:
                outs_.setdefault(e[0], []).append(e)
                ins.setdefault(e[1], []).append(e)
            for n in sorted(set(ins) & set(outs_), key=order.index):
                if n in (start, end) or len(ins[n]) != 1 or len(outs_[n]) != 1:
                    continue
                a, b = ins[n][0], outs_[n][0]
                es = [e for e in es if e is not a and e is not b] + [[a[0], b[1], _ser(a[2], b[2])]]
                changed = True
                break
        if len(es) != 1:
            raise Unsupported('non series-parallel network')
        return es[0][2]

    def build(start, outs):
        R = reach_from(start)
        D = doms(start, R)
        ins = [o[0] for o in outs]
        common = set.intersection(*(D[n] for n in ins)) if ins else {start}
        F = sorted(common, key=order.index)[-1]
        expr = seg(start, F, R, D)
        leaves = [o for o in outs if o[0] == F]
        rest = [o for o in outs if o[0] != F]
        for o in outs:
            rowof[id(o)] = o[2]
        groups = []
        if rest:
            RF = reach_from(F)
            # outputs that share any node after F belong to the same child branch
            anc = {}
            for o in rest:
                anc[id(o)] = {n for n in RF if n != F and o[0] in reach_from(n)}
            g = []
            for o in rest:
                for grp in g:
                    if any(anc[id(o)] & anc[id(x)] for x in grp):
                        grp.append(o)
                        break
                else:
                    g.append([o])
            groups = [build(F, grp) for grp in g]
        kids = [(rowof.get(id(o), 0), ('out', o[1])) for o in leaves] + \
               [(g[4], g) for g in groups]
        kids.sort(key=lambda k: k[0])
        minrow = min(k[0] for k in kids) if kids else 0
        return ('br', expr, [k[1] for k in kids], minrow, minrow)

    rowof = {id(o): o[2] for o in O}
    tree = build(rail, O)
    il = []
    emit_branch(tree, il, top=True)
    return il


def _minrow(x):
    if x is None:
        return 10 ** 6
    if x[0] == 'c':
        return x[2]
    return min(_minrow(i) for i in x[1])


def _ser(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return ('ser', (a[1] if a[0] == 'ser' else [a]) + (b[1] if b[0] == 'ser' else [b]))


def _ctext(lab, base):
    suf, a = lab
    if isinstance(suf, tuple):          # operand-less series op: INV / MEP / MEF
        return suf[0][1:]
    return ' '.join([base + suf] + a)


def emit_expr(x, il, ctx):
    """ctx: 'LD' (start block), 'AND' (series after something), 'OR' (parallel alt)"""
    if x is None:
        return
    if x[0] == 'c':
        il.append(_ctext(x[1], ctx))
        return
    if x[0] == 'ser':
        items = x[1]
        if ctx == 'OR':
            emit_expr(x, il, 'LD')
            il.append('ORB')
            return
        first = True
        for it in items:
            if first:
                emit_expr(it, il, ctx)
                first = False
            elif it[0] == 'c':
                emit_expr(it, il, 'AND')
            else:  # parallel block in series
                emit_expr(it, il, 'LD')
                il.append('ANB')
        return
    if x[0] == 'par':
        alts = x[1]
        if ctx == 'AND':
            emit_expr(x, il, 'LD')
            il.append('ANB')
            return
        if ctx == 'OR':
            emit_expr(x, il, 'LD')
            il.append('ORB')
            return
        first = True
        for a in alts:
            if first:
                emit_expr(a, il, 'LD')
                first = False
            elif a is not None and a[0] == 'c':
                emit_expr(a, il, 'OR')
            else:
                emit_expr(a, il, 'LD')
                il.append('ORB')
        return
    raise ValueError(x)


def emit_branch(br, il, top=False):
    _, expr, kids, _, _ = br
    emit_expr(expr, il, 'LD' if top else 'AND')
    # leading outputs need no stack; from the first sub-branch that is not last, use MPS/MRD/MPP
    i = 0
    while i < len(kids) and kids[i][0] == 'out':
        nm, a = kids[i][1]
        il.append(' '.join([nm] + a))
        i += 1
    rest = kids[i:]
    if len(rest) == 1:
        emit_branch(rest[0], il)
        return
    for j, k in enumerate(rest):
        il.append('MPS' if j == 0 else ('MPP' if j == len(rest) - 1 else 'MRD'))
        if k[0] == 'out':
            nm, a = k[1]
            il.append(' '.join([nm] + a))
        else:
            emit_branch(k, il)
