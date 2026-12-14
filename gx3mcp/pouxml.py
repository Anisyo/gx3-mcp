"""Read SFC / FBD / ST POUs from GX Works3's PLCopen XML export into the forms gx3_add_objects takes."""
import re
import xml.etree.ElementTree as ET

NS = '{http://www.plcopen.org/xml/tc6_0201}'
MLD = 'http://www.mitsubishielectric.com/xml/bodyMLD'


def _t(e):
    return e.tag.replace(NS, '')


def _mld(body):
    """IL lines of a body's bodyMLD (ladder) or its ST text"""
    if body is None:
        return []
    for d in body.iter(NS + 'data'):
        if d.get('name') == MLD:
            return [i.get('content') for i in d.iter(NS + 'instruction')]
    st = body.find(f'{NS}ST')
    if st is not None:
        return [''.join(st.itertext()).strip()]
    return []


def _refs(e):
    """(refLocalId, formalParameter) of every incoming connection (convergences have one connectionPointIn each)"""
    return [(c.get('refLocalId'), c.get('formalParameter') or '')
            for cpi in e.findall(f'{NS}connectionPointIn') for c in cpi.findall(f'{NS}connection')]


def pou(xml_text, name):
    root = ET.fromstring(xml_text.encode('utf-8') if isinstance(xml_text, str) else xml_text)
    for p in root.iter(NS + 'pou'):
        if p.get('name') == name:
            return p
    raise KeyError(name)


def read_sfc(p):
    acts = {a.get('name'): _mld(a.find(f'{NS}body')) for a in p.iter(NS + 'action') if a.get('name')}
    trns = {t.get('name'): [l for l in _mld(t.find(f'{NS}body')) if l != 'TRAN']
            for t in p.find(f'{NS}transitions') or [] if t.get('name')}
    sfc = p.find(f'{NS}body/{NS}SFC')
    nodes = {e.get('localId'): e for e in sfc}
    out_of = {}                       # localId -> list of nodes fed by it
    for lid, e in nodes.items():
        for ref, _ in _refs(e):
            out_of.setdefault(ref, []).append(e)

    def preds(e):                     # steps before a transition / convergence
        res = []
        for ref, fp in _refs(e):
            n = nodes.get(ref)
            if n is None:
                continue
            k = _t(n)
            if k == 'step':
                res.append(n.get('name'))
            elif k in ('selectionDivergence', 'simultaneousConvergence', 'selectionConvergence'):
                res += preds(n)
        return res

    def succs(e):                     # steps after a transition
        res = []
        for n in out_of.get(e.get('localId'), []):
            k = _t(n)
            if k == 'step':
                res.append(n.get('name'))
            elif k == 'jumpStep':
                res.append(n.get('targetName') + ' (jump)')
            elif k in ('simultaneousDivergence', 'selectionConvergence'):
                res += succs(n)
        return res

    lines = []
    for e in sfc:
        k = _t(e)
        if k == 'step':
            act = []
            for n in out_of.get(e.get('localId'), []):
                if _t(n) == 'actionBlock':
                    for a in n.iter(NS + 'reference'):
                        act += acts.get(a.get('name'), [])
            lines.append(f"STEP {e.get('name')}{' (initial)' if e.get('initialStep') == 'true' else ''}"
                         + (': ' + ' / '.join(act) if act else ''))
        elif k == 'transition':
            ref = e.find(f'{NS}condition/{NS}reference')
            cond = trns.get(ref.get('name'), []) if ref is not None else []
            inline = e.find(f'{NS}condition/{NS}inline')
            if inline is not None:
                cond = _mld(inline.find(f'{NS}body') or inline)
            pre, suc = preds(e), succs(e)
            par_in = len(pre) > 1
            par_out = any(_t(n) == 'simultaneousDivergence' for n in out_of.get(e.get('localId'), []))
            lines.append(f"  {' + '.join(pre) or '?'} --[{' '.join(cond)}]--> {' + '.join(suc) or '(end)'}"
                         + (' (parallel join)' if par_in else '') + (' (parallel split)' if par_out else ''))
        elif k == 'selectionDivergence':
            lines.append(f"  selection from {' + '.join(preds(e))}")
    return lines


def read_fbd(p):
    """blocks spec as gx3_add_objects takes it: [{id, type, in:{pin: value|'@id.pin'}, out:{pin: device}, instance}]"""
    body = p.find(f'{NS}body')
    g = body[0] if body is not None and len(body) else None
    if g is None:
        return []
    els = {e.get('localId'): e for e in g}
    var = {lid: (e.findtext(f'{NS}expression') or '').strip() for lid, e in els.items() if _t(e) in ('inVariable', 'inOutVariable')}
    bid = {lid: f"b{lid}" for lid, e in els.items() if _t(e) == 'block'}
    blocks = {}
    for lid, e in els.items():
        if _t(e) != 'block':
            continue
        b = {'id': bid[lid], 'type': e.get('typeName')}
        if e.get('instanceName'):
            b['instance'] = e.get('instanceName')
        ins = {}
        for v in e.findall(f'{NS}inputVariables/{NS}variable'):
            for ref, fp in _refs(v):
                if ref in var:
                    ins[v.get('formalParameter')] = var[ref]
                elif ref in bid:
                    ins[v.get('formalParameter')] = '@' + bid[ref] + ('.' + fp if fp and fp != els[ref].get('typeName') else '')
        b['in'] = ins
        b['out'] = {}
        blocks[lid] = b
    for lid, e in els.items():
        if _t(e) != 'outVariable':
            continue
        dev = (e.findtext(f'{NS}expression') or '').strip()
        for ref, fp in _refs(e):
            if ref in blocks:
                blocks[ref]['out'][fp or 'out'] = dev
    order = sorted(blocks, key=lambda l: int(els[l].get('executionOrderId') or 0))
    return [blocks[l] for l in order]


def read(xml_text, name):
    p = pou(xml_text, name)
    body = p.find(f'{NS}body')
    kind = _t(body[0]) if body is not None and len(body) else ''
    if p.find(f'{NS}body/{NS}SFC') is not None:
        return 'SFC', read_sfc(p)
    if kind == 'ST':
        return 'ST', _mld(body)
    if body is not None and any(_t(e) == 'block' for e in body[0]):
        return 'FBD', read_fbd(p)
    return kind or '?', _mld(body)
