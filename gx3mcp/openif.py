"""Create structures, FBs, programs and global labels through GX Works3's own interface (OpenIF).

The project tree (_Project.txc) is encrypted, so new POUs/structs/labels are not written into the files
directly: a PLCopen TC6 XML is built here and handed to GX Works3 (ImportProjectXml), which then rebuilds
and saves the project. GX Works3 must be installed; a GX Works3 window opens while it works (~10-20 s).

Spec (all lists optional):
  structs : [{name, members:[{name, type, comment}]}]
  fbs     : [{name, language: ST|LD, file: FB file name (default FBFILE), inputs/outputs/inouts/locals:[var],
              body: ST text | IL (Mitsubishi instruction list, one instruction per line)}]
  programs: [{name, language: ST|LD, file: program file name (default = name), execution: scan|initial|fixed|event|standby,
              locals:[var], body}]
  labels  : [{name, type, comment, address (e.g. D100, optional)}]   -> global label list "Global"
  var     : {name, type, comment}
Types: BOOL INT DINT WORD DWORD REAL(=FLOAT single) LREAL TIME STRING(n) TIMER COUNTER RETENTIVETIMER,
arrays 'INT[0..9]', or any struct/FB name.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
from xml.sax.saxutils import escape, quoteattr

NS = 'http://www.mitsubishielectric.com/xml/'
ELEM = {'BOOL': 'BOOL', 'BIT': 'BOOL', 'INT': 'INT', 'WORD': 'WORD', 'DINT': 'DINT', 'DWORD': 'DWORD',
        'REAL': 'REAL', 'FLOAT': 'REAL', 'LREAL': 'LREAL', 'TIME': 'TIME', 'UINT': 'UINT', 'UDINT': 'UDINT'}
DERIVED_STD = {'TIMER', 'COUNTER', 'RETENTIVETIMER', 'LONGTIMER', 'LONGCOUNTER', 'LONGRETENTIVETIMER'}


def _type(t):
    t = t.strip()
    m = re.fullmatch(r'(.+?)\s*\[\s*(-?\d+)\s*\.\.\s*(-?\d+)\s*\]', t)
    if m:
        return (f'<array><dimension lower="{m.group(2)}" upper="{m.group(3)}" />'
                f'<baseType>{_type(m.group(1))}</baseType></array>')
    m = re.fullmatch(r'STRING\s*\(\s*(\d+)\s*\)', t, re.I)
    if m:
        return f'<string length="{m.group(1)}" />'
    if t.upper() == 'STRING':
        return '<string length="32" />'
    if t.upper() in ELEM:
        return f'<{ELEM[t.upper()]} />'
    name = t.upper() if t.upper() in DERIVED_STD else t
    return f'<derived name={quoteattr(name)} />'


def _comment(c):
    if not c:
        return ''
    return (f'<data name="{NS}variableComments" handleUnknown="implementation"><variableComments>'
            f'<comment number="7"><html xml:space="preserve" xmlns="http://www.w3.org/1999/xhtml">{escape(c)}</html>'
            f'</comment></variableComments></data>')


def _var(v):
    addr = f' address={quoteattr(v["address"])}' if v.get('address') else ''
    c = _comment(v.get('comment'))
    add = f'<addData>{c}</addData>' if c else ''
    init = (f'<initialValue><simpleValue value={quoteattr(str(v["init"]))} /></initialValue>'
            if v.get('init') not in (None, '') else '')
    return f'<variable name={quoteattr(v["name"])}{addr}><type>{_type(v["type"])}</type>{init}{add}</variable>'


def _vars(tag, vs):
    return f'<{tag}>' + ''.join(_var(v) for v in vs) + f'</{tag}>' if vs else ''


_CI = ('<addData><data name="connectionInformation" handleUnknown="preserve"><connectionInformation useAutoConnector="false" '
       'useUserConnector="false" invisible="false" wasExplicitFeedback="false" /></data></addData>')


def _ist_blocks(text, end=True):
    """'INLINE_ST { st }' in IL -> STBn instruction + the <STBn> text </STBn> blocks GX Works3 keeps after END"""
    out, blocks, src = [], [], (text or '').replace('\r', '').split('\n')
    i = 0
    while i < len(src):
        line = src[i]
        if line.strip().startswith('INLINE_ST'):
            buf, depth = [line], line.count('{') - line.count('}')
            while depth > 0 and i + 1 < len(src):
                i += 1
                buf.append(src[i])
                depth += src[i].count('{') - src[i].count('}')
            body = '\n'.join(buf).strip()
            body = body[body.index('{') + 1:body.rindex('}')]
            n = len(blocks) + 1
            out.append(f'STB{n}')
            blocks.append([f'<STB{n}>'] + [l.rstrip() for l in body.strip('\n').split('\n') if l.strip()] + [f'</STB{n}>'])
        else:
            out.append(line)
        i += 1
    if not blocks:
        return text, []
    lines = [l.strip() for l in out]
    if end and 'END' not in lines:
        lines.append('END')
    return '\n'.join(lines), [l for b in blocks for l in b]


def _mld(text, end=True):
    text, ist = _ist_blocks(text, end)
    lines = [l.strip() for l in (text or '').splitlines() if l.strip() and not l.strip().startswith('#')]
    lines += [l.strip() for l in ist]
    ins = ''.join(f'<instruction step="{i}" content={quoteattr(l)} />' for i, l in enumerate(lines))
    return f'<LD /><addData><data name="{NS}bodyMLD" handleUnknown="implementation"><bodyMLD>{ins}</bodyMLD></data></addData>'


def _conn(ref, x1, y1, x2, y2, fp=None):
    f = f' formalParameter={quoteattr(fp)}' if fp is not None else ''
    return f'<connection refLocalId="{ref}"{f}><position x="{x1}" y="{y1}" /><position x="{x2}" y="{y2}" />{_CI}</connection>'


_CI_FB = ('<addData><data name="connectionInformation" handleUnknown="preserve"><connectionInformation useAutoConnector="true" '
          'useUserConnector="true" invisible="false" wasExplicitFeedback="true" /></data></addData>')


class _Chart:
    """SFC chart builder. Chart items (list, alternating step / transition):
      {'step': 'S1', 'action': IL}            step (S device name) with optional action
      {'when': IL}                            transition condition (TRAN is appended)
      {'select': [branch, ...]}               selection branch after a step; each branch starts with {'when'};
                                              a branch ending without jump/end continues at the step after the block
      {'parallel': [branch, ...]}             simultaneous branch after a transition; each branch starts and ends
                                              with a step; a transition must follow the block
      {'jump': 'S0'}                          jump (after a transition)
      {'end': True}                           end step (after a transition)"""
    def __init__(self, pou):
        self.pou, self.el, self.lid, self.order = pou, {}, 1, 1
        self.acts, self.trs, self.steps, self.jumps, self.nt = [], [], {}, [], 0

    def _new(self):
        i = self.lid; self.lid += 1; return i

    def _in(self, eid, src, x, y):
        if src:
            ref, fp, sx, sy = src
            self.el[eid]['conns'].append(_conn(ref, x, y, sx, sy, fp))

    def step(self, name, action, x, y, src, first):
        i = self._new()
        self.el[i] = dict(kind='step', conns=[], head=(
            f'<step localId="{i}" height="6" width="14" name={quoteattr(name)}' + (' initialStep="true"' if first else '')
            + f' executionOrderId="{self.order}"><position x="{x - 7}" y="{y}" />'),
            tail=('<connectionPointOut formalParameter="1" /><connectionPointOutAction formalParameter="2" /><addData>'
                  '<data name="stepInformation" handleUnknown="preserve"><stepInformation endStep="false" '
                  f'startStep="{"true" if first else "false"}" stepProperty="" stepPropertyTarget="" stepDevice={quoteattr(name)} />'
                  '</data></addData></step>'))
        self.order += 1
        self._in(i, src, x, y)
        self.steps[name] = (i, x, y)
        if action:
            an = f'{self.pou}_Act_{name}'
            self.acts.append(f'<action name={quoteattr(an)}><body>{_mld(action)}</body></action>')
            a = self._new()
            self.el[a] = dict(kind='raw', conns=[], head=(
                f'<actionBlock localId="{a}" width="12" height="4" executionOrderId="{self.order}"><position x="{x + 15}" y="{y + 1}" />'
                f'<connectionPointIn>{_conn(i, x + 15, y + 3, x + 7, y + 3, "2")}</connectionPointIn><action localId="0">'
                f'<relPosition x="0" y="0" /><reference name={quoteattr(an)} /></action></actionBlock>'), tail='')
            self.order += 1
        return (i, '1', x, y + 6), y + 12

    def trans(self, cond, x, y, src):
        i = self._new()
        tn = f'{self.pou}_Trn{self.nt}'
        self.trs.append(f'<transition name={quoteattr(tn)}><body>{_mld((cond or "LD SM400") + chr(10) + "TRAN")}</body></transition>')
        self.el[i] = dict(kind='trans', conns=[], head=(
            f'<transition localId="{i}" height="6" width="12" executionOrderId="{self.order}"><position x="{x - 3}" y="{y}" />'),
            tail=(f'<condition><reference name={quoteattr(tn)} /></condition><addData><data name="transitionInformation" '
                  f'handleUnknown="preserve"><transitionInformation transitionDevice="TR{self.nt}" /></data></addData></transition>'))
        self.nt += 1; self.order += 1
        self._in(i, src, x, y)
        return (i, '', x, y + 6), y + 12

    @staticmethod
    def width(seq):
        w = 0
        for it in seq:
            for key in ('select', 'parallel'):
                if key in it:
                    w = max(w, sum(max(40, _Chart.width(b)) for b in it[key][:-1]) + _Chart.width(it[key][-1]))
        return w

    def seq(self, items, x, y, src, first=False):
        """returns (src or None if the sequence ended in jump/end, y)"""
        k = 0
        while k < len(items):
            it = items[k]
            if 'step' in it:
                src, y = self.step(it['step'], it.get('action'), x, y, src, first and k == 0)
            elif 'when' in it:
                src, y = self.trans(it['when'], x, y, src)
            elif 'jump' in it:
                self.jumps.append((it['jump'], src)); return None, y
            elif it.get('end'):
                i = self._new()
                self.el[i] = dict(kind='step', conns=[], head=(
                    f'<step localId="{i}" height="6" width="14" name="EndStep{i}" executionOrderId="{self.order}">'
                    f'<position x="{x - 7}" y="{y}" />'), tail=(
                    '<connectionPointOut formalParameter="1" /><connectionPointOutAction formalParameter="2" /><addData>'
                    '<data name="stepInformation" handleUnknown="preserve"><stepInformation endStep="true" startStep="false" '
                    'stepProperty="" stepPropertyTarget="" stepDevice="" /></data></addData></step>'))
                self.order += 1; self._in(i, src, x, y)
                return None, y + 12
            elif 'select' in it or 'parallel' in it:
                par = 'parallel' in it
                branches = it['parallel' if par else 'select']
                xs, cx = [], x
                for b in branches:
                    xs.append(cx); cx += max(40, self.width(b))
                d = self._new()
                tag = 'simultaneousDivergence' if par else 'selectionDivergence'
                outs = ''.join(f'<connectionPointOut formalParameter="{n + 1}"><relPosition x="{bx - x}" y="1" /></connectionPointOut>'
                               for n, bx in enumerate(xs))
                self.el[d] = dict(kind='div', conns=[], head=(
                    f'<{tag} localId="{d}" height="1" width="{xs[-1] - x}"><position x="{x}" y="{y}" />'),
                    tail=f'{outs}</{tag}>', relin=True)
                self._in(d, src, x, y)
                ends, ymax = [], y
                for n, (b, bx) in enumerate(zip(branches, xs)):
                    e, by = self.seq(b, bx, y + 5, (d, str(n + 1), bx, y + 1))
                    ends.append(e); ymax = max(ymax, by)
                y = ymax
                if par:
                    c = self._new()
                    ins = ''.join(f'<connectionPointIn><relPosition x="{bx - x}" y="0" />'
                                  + (_conn(e[0], bx, y, e[2], e[3], e[1]) if e else '') + '</connectionPointIn>'
                                  for e, bx in zip(ends, xs))
                    self.el[c] = dict(kind='raw', conns=[], head=(
                        f'<simultaneousConvergence localId="{c}" height="1" width="{xs[-1] - x}"><position x="{x}" y="{y}" />{ins}'
                        f'<connectionPointOut><relPosition x="0" y="1" /></connectionPointOut></simultaneousConvergence>'), tail='')
                    src, y = (c, '', x, y + 1), y + 5
                else:
                    open_ = [e for e in ends if e]
                    if not open_:
                        src = None
                    else:
                        nxt = items[k + 1] if k + 1 < len(items) else None
                        if not nxt or 'step' not in nxt:
                            raise ValueError('a selection branch without jump/end must be followed by a step')
                        src = open_[0]
                        for e in open_[1:]:
                            self.jumps.append((nxt['step'], e))
            else:
                raise ValueError(f'unknown SFC item {it}')
            k += 1
        return src, y

    def xml(self):
        for name, src in self.jumps:
            if name not in self.steps:
                raise ValueError(f'jump target {name!r} is not a step')
            sid, sx, sy = self.steps[name]
            ref, fp, ox, oy = src
            self.el[sid]['conns'].append(f'<connection refLocalId="{ref}" formalParameter="{fp}"><position x="{sx}" y="{sy}" />'
                                         f'<position x="{ox}" y="{oy}" />{_CI_FB}</connection>')
        out = []
        for i in sorted(self.el):
            e = self.el[i]
            cin = ''
            if e['conns']:
                rel = '<relPosition x="0" y="0" />' if e.get('relin') else ''
                cin = f'<connectionPointIn>{rel}{"".join(e["conns"])}</connectionPointIn>'
            out.append(e['head'] + cin + e['tail'])
        return (f'<actions>{"".join(self.acts)}</actions><transitions>{"".join(self.trs)}</transitions>'
                f'<body><SFC>{"".join(out)}</SFC></body>')


def _sfc(p):
    """p['chart'] (see _Chart) or the simple form p['steps'] = [{name, action, transition}] + p['jump']."""
    chart = p.get('chart')
    if not chart:
        chart = []
        for st in p['steps']:
            chart += [{'step': st['name'], 'action': st.get('action')}, {'when': st.get('transition')}]
        jump = p.get('jump', p['steps'][0]['name'])
        chart.append({'jump': jump} if jump else {'end': True})
    c = _Chart(p['name'])
    c.seq(chart, 10, 7, None, first=True)
    return c.xml()


GXW3_DIR = os.environ.get('GXW3_DIR', r'C:\Program Files (x86)\MELSOFT\GPPW3')


def _lib(name):
    import sqlite3
    return sqlite3.connect(f'file:{os.path.join(GXW3_DIR, name)}?mode=ro', uri=True)


def block_pins(typ):
    """Pin layout of an FBD block from GX Works3's own libraries:
    IEC functions/FBs (SlibDataBase) or MELSEC instructions (MlibDatabase).
    -> dict(kind 'func'|'fb'|'instr', eneno, ins [names], outs [names], extensible)"""
    for dbn in ('SlibDataBase.db', 'MlibDatabase.db'):
        c = _lib(dbn)
        r = c.execute('select Id, PouKindId, IsENENO, ReturnValueTypeId from InstructionTable where InstructionName=? '
                      'order by Id limit 1', (typ,)).fetchone()
        if not r:
            continue
        iid, pk, en, ret = r
        args = c.execute('select LabelName, ClassId from ArgumentTable where InstructionId=? order by ArgumentNo', (iid,)).fetchall()
        ins = [n for n, k in args if k in (7, 8, 21)]
        outs = [n for n, k in args if k in (9, 10)]
        inouts = [n for n, k in args if k == 11]
        if dbn.startswith('Mlib'):
            return dict(kind='instr', eneno=True, ins=['EN'] + ins + inouts, outs=['ENO'] + outs + inouts, extensible=False)
        ext = len(ins) > 3 and all(re.fullmatch(r'IN\d+', n) for n in ins)
        kind = 'fb' if pk == 1 else 'func'
        outs = outs + ([''] if kind == 'func' and ret != 290 else [])
        return dict(kind=kind, eneno=bool(en), ins=(['EN'] if en else []) + ins + inouts,
                    outs=(['ENO'] if en else []) + outs + inouts, extensible=ext)
    raise ValueError(f'unknown FBD block type {typ!r} (not an instruction, function or FB of GX Works3)')


def _fbd(p):
    """p['blocks'] = [{id: 'b1', type: 'MOV' | 'ADD' | 'GT_E' | 'TON' | any GX Works3 instruction/function/FB,
                       in: {pin: value}, out: {pin: device}, instance: 'T1' (FB only, default <id>)}].
    Pins come from GX Works3's libraries (MOV: EN s / ENO d; ADD: IN1 IN2.. / return value; TON: IN PT / Q ET).
    A value '@b1.Q' wires the input to output pin Q of block b1; '@b1' = return value of function b1.
    'out' key '' (or 'OUT') = return value of a function. EN defaults to SM400 where the block has EN."""
    blocks = p['blocks']
    ids = {b.get('id') or f'b{n + 1}': n for n, b in enumerate(blocks)}
    info = [block_pins(b['type']) for b in blocks]
    depth = {}

    def src_of(v):
        sb, pin = (v[1:].split('.', 1) + [None])[:2]
        if sb not in ids:
            raise ValueError(f'unknown block {sb!r} in {v}')
        if pin is None:
            if '' not in info[ids[sb]]['outs']:
                raise ValueError(f'{v}: block {sb} has no return value; name the pin ({info[ids[sb]]["outs"]})')
            pin = ''
        if pin not in info[ids[sb]]['outs']:
            raise ValueError(f'{v}: {blocks[ids[sb]]["type"]} outputs are {info[ids[sb]]["outs"]}')
        return ids[sb], pin

    def dep(n):
        if n not in depth:
            depth[n] = 0
            for v in (blocks[n].get('in') or {}).values():
                if isinstance(v, str) and v.startswith('@'):
                    depth[n] = max(depth[n], dep(src_of(v)[0]) + 1)
        return depth[n]
    for n in range(len(blocks)):
        dep(n)
    out, lid, order, rows, geo = [], 1, 1, {}, {}
    p.setdefault('_locals', [])
    order_idx = sorted(range(len(blocks)), key=lambda n: (depth[n], n))
    for n in order_idx:
        b, inf = blocks[n], info[n]
        given = dict(b.get('in') or {})
        if inf['eneno'] and 'EN' not in given:
            given['EN'] = 'SM400'
        for k in given:
            if k not in inf['ins']:
                raise ValueError(f'{b["type"]}: no input {k!r} (inputs: {inf["ins"]})')
        in_pins = [k for k in inf['ins'] if k in given] if inf['extensible'] else list(inf['ins'])
        if inf['extensible'] and len([k for k in in_pins if k != 'EN']) < 2:
            raise ValueError(f'{b["type"]} needs at least IN1 and IN2')
        outv = {('' if k == 'OUT' else k): v for k, v in (b.get('out') or {}).items()}
        for k in outv:
            if k not in inf['outs']:
                raise ValueError(f'{b["type"]}: no output {k!r} (outputs: {inf["outs"]})')
        bx, by = 21 + depth[n] * 34, rows.get(depth[n], 4)
        h = 6 + 4 * max(len(in_pins), len(inf['outs']), 1)
        geo[n] = dict(bx=bx, by=by, h=h, ins=in_pins, given=given, outv=outv)
        rows[depth[n]] = by + h + 4
    bid_of = {}
    for n in order_idx:
        bid_of[n] = lid; lid += 1
    for n in order_idx:
        b, inf, g = blocks[n], info[n], geo[n]
        bx, by, bid = g['bx'], g['by'], bid_of[n]
        iv = []
        for i, pin in enumerate(g['ins']):
            py = by + 6 + 4 * i
            c = ''
            if pin in g['given']:
                v = g['given'][pin]
                if isinstance(v, str) and v.startswith('@'):
                    sn, spin = src_of(v)
                    sg = geo[sn]
                    # a function's return value is addressed by the function name on wires (as GX Works3 saves it)
                    c = _conn(bid_of[sn], bx, py, sg['bx'] + 13, sg['by'] + 6 + 4 * info[sn]['outs'].index(spin),
                              spin or blocks[sn]['type'])
                else:
                    out.append(f'<inVariable localId="{lid}" height="4" width="13" executionOrderId="{order}"><position x="{bx - 15}" '
                               f'y="{py - 2}" /><expression>{escape(str(v))}</expression></inVariable>')
                    c = _conn(lid, bx, py, bx - 2, py); lid += 1; order += 1
            iv.append(f'<variable formalParameter={quoteattr(pin)}><connectionPointIn><relPosition x="0" y="{6 + 4 * i}" />{c}'
                      '</connectionPointIn></variable>')
        # a function's return value is the output named after the function, hidden (as GX Works3 stores it);
        # wires from it use that name too, otherwise GX Works3 drops the whole body on import
        rv = lambda pin: pin or b['type']
        ov = ''.join(f'<variable formalParameter={quoteattr(rv(pin))}{"" if pin else " hidden=\"true\""}><connectionPointOut>'
                     f'<relPosition x="13" y="{6 + 4 * j}" /></connectionPointOut></variable>' for j, pin in enumerate(inf['outs']))
        border = order; order += 1
        pinfo = ''.join(f'<parameterInformation formalParameter={quoteattr(pin)} localId="{5000 + bid * 40 + k}" executionOrder="{border}" />'
                        for k, pin in enumerate(g['ins'] + [rv(x) for x in inf['outs']]))
        inst = ''
        if inf['kind'] == 'fb':
            iname = b.get('instance') or (b.get('id') or f'b{n + 1}')
            inst = f' instanceName={quoteattr(iname)}'
            p['_locals'].append({'name': iname, 'type': b['type']})
        out.append(f'<block localId="{bid}" width="13" height="{g["h"]}" typeName={quoteattr(b["type"])}{inst} executionOrderId="{border}">'
                   f'<position x="{bx}" y="{by}" /><inputVariables>{"".join(iv)}</inputVariables><inOutVariables /><outputVariables>{ov}'
                   '</outputVariables><addData><data name="blockInformation" handleUnknown="preserve"><blockInformation canEditLabel="false" '
                   f'extensible="{"true" if inf["extensible"] else "false"}" /></data><data name="parameterInformations" handleUnknown="preserve">'
                   f'<parameterInformations>{pinfo}</parameterInformations></data></addData></block>')
        for pin, expr in g['outv'].items():
            j = inf['outs'].index(pin)
            py = by + 6 + 4 * j
            out.append(f'<outVariable localId="{lid}" height="4" width="13" executionOrderId="{order}"><position x="{bx + 17}" y="{py - 2}" />'
                       f'<connectionPointIn><relPosition x="0" y="2" />{_conn(bid, bx + 17, py, bx + 13, py, rv(pin))}'
                       f'</connectionPointIn><expression>{escape(str(expr))}</expression></outVariable>'); lid += 1; order += 1
    return f'<body WorksheetName="ProgramBody"><LD>{"".join(out)}</LD></body>'


def _body(p, end=True):
    lang = (p.get('language') or 'ST').upper()
    if lang == 'ST':
        return f'<body><ST><xhtml xmlns="http://www.w3.org/1999/xhtml">{escape(p.get("body", ""))}</xhtml></ST></body>'
    if lang in ('LD', 'LADDER', 'IL'):
        return f'<body>{_mld(p.get("body", ""), end)}</body>'
    if lang == 'SFC':
        return _sfc(p)
    if lang in ('FBD', 'FBD/LD'):
        return _fbd(p)
    raise ValueError(f'language {lang!r}: use ST, LD, SFC or FBD')


def _interface(p):
    return ('<interface>' + _vars('inputVars', p.get('inputs')) + _vars('outputVars', p.get('outputs'))
            + _vars('inOutVars', p.get('inouts')) + _vars('localVars', p.get('locals')) + '</interface>')


_EXEC = {'fixed': 'fixedScan', 'fixed_scan': 'fixedScan', 'none': 'noExecution'}


def build_xml(spec, plc_type='R04'):
    structs, fbs, prgs, labels = (spec.get(k) or [] for k in ('structs', 'fbs', 'programs', 'labels'))
    dts = ''.join(f'<dataType name={quoteattr(s["name"])}><baseType><struct>'
                  + ''.join(_var(m) for m in s['members']) + '</struct></baseType></dataType>' for s in structs)
    pous = ''
    folders = []
    for f in fbs:
        folder = f.get('file') or 'FBFILE'
        folders.append(folder) if folder not in folders else None
        pous += (f'<pou name={quoteattr(f["name"])} pouType="functionBlock">{_interface(f)}{_body(f, False)}<addData>'
                 f'<data name="{NS}pouProperties" handleUnknown="implementation"><pouProperties isEnEno="false" isMcMcr="false" /></data>'
                 f'<data name="{NS}pouFolder" handleUnknown="implementation"><pouFolder name={quoteattr(folder)} /></data>'
                 f'</addData></pou>')
    fun_folders = []
    for f in spec.get('functions') or []:
        folder = f.get('file') or 'FUNFILE'
        fun_folders.append(folder) if folder not in fun_folders else None
        rt = f'<returnType>{_type(f.get("return_type") or "INT")}</returnType>'
        itf = _interface(f).replace('<interface>', '<interface>' + rt, 1)
        pous += (f'<pou name={quoteattr(f["name"])} pouType="function">{itf}{_body(f, False)}<addData>'
                 f'<data name="{NS}pouProperties" handleUnknown="implementation"><pouProperties isEnEno="{"true" if f.get("en_eno") else "false"}" isMcMcr="false" /></data>'
                 f'<data name="{NS}pouFolder" handleUnknown="implementation"><pouFolder name={quoteattr(folder)} /></data>'
                 f'</addData></pou>')
    res = ''
    for i, p in enumerate(prgs):
        extra = ''
        if (p.get('language') or '').upper() == 'SFC':
            extra = (f'<addData><data name="{NS}pouProperties" handleUnknown="implementation"><pouProperties '
                     f'title={quoteattr(p.get("title") or p["name"])} sfcBlockNo="{int(p.get("block", 0))}" /></data></addData>')
        body = _body(p)
        q = dict(p, locals=(p.get('locals') or []) + p.get('_locals', []))
        pous += f'<pou name={quoteattr(p["name"])} pouType="program">{_interface(q)}{body}{extra}</pou>'
        res += (f'<resource name={quoteattr(p.get("file") or p["name"])}><pouInstance name={quoteattr(p["name"])} typeName="">'
                f'<addData><data name="{NS}pouInstancePosition" handleUnknown="implementation"><pouInstancePosition order="0" /></data>'
                f'<data name="{NS}pouInstanceExecuteOrder" handleUnknown="implementation"><pouInstanceExecuteOrder order="1" /></data>'
                f'</addData></pouInstance><addData><data name="{NS}resourceExecutionType" handleUnknown="implementation">'
                f'<resourceExecutionType type={quoteattr(_EXEC.get(p.get("execution") or "scan", p.get("execution") or "scan"))}'
                + (f' interval={quoteattr(str(p["interval"]))}' if p.get('interval') else '') + ' /></data></addData></resource>')
    # one globalVars block per class: plain, retain="true" (latch), constant="true"
    raw = spec.get('_global_raw') or {}
    if isinstance(raw, str):
        raw = {'': raw}
    attr = lambda v: ' retain="true"' if v.get('retain') else ' constant="true"' if v.get('constant') else ''
    blocks = dict(raw)
    for v in labels:
        blocks[attr(v)] = blocks.get(attr(v), '') + _var(v)
    gv = ''.join(f'<globalVars name="Global"{a}>{x}</globalVars>' for a, x in sorted(blocks.items()) if x.strip() or a == '')
    if not labels and not any(x.strip() for x in raw.values()) and '' not in raw:
        gv = ''
    fold = ''.join(f'<folder name={quoteattr(n)} type="functionBlock" functionBlockType="subroutine" />' for n in folders)
    fold += ''.join(f'<folder name={quoteattr(n)} type="function" functionType="subroutine" />' for n in fun_folders)
    return ('<?xml version="1.0" encoding="utf-8"?>\n'
            '<project xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
            'xmlns="http://www.plcopen.org/xml/tc6_0201">'
            '<fileHeader companyName="MITSUBISHI ELECTRIC CORPORATION" productName="GX Works3" productVersion="1.080J" '
            'creationDateTime="2026-01-01T00:00:00+00:00" />'
            '<contentHeader name="gx3mcp" modificationDateTime="2026-01-01T00:00:00+00:00"><coordinateInfo>'
            '<fbd><scaling x="1" y="1" /></fbd><ld><scaling x="1" y="1" /></ld><sfc><scaling x="1" y="1" /></sfc>'
            '</coordinateInfo></contentHeader>'
            f'<types><dataTypes>{dts}</dataTypes><pous>{pous}</pous></types>'
            f'<instances><configurations><configuration name="">{res}{gv}</configuration></configurations></instances>'
            f'<addData><data name="{NS}projectPlcType" handleUnknown="implementation"><projectPlcType name={quoteattr(plc_type)} /></data>'
            + (f'<data name="{NS}projectFolders" handleUnknown="implementation"><projectFolders>{fold}</projectFolders></data>' if fold else '')
            + '</addData></project>')


# ------------------------------------------------------------------ 32-bit worker
def python32():
    """A 32-bit Python: env GX3MCP_PY32, the repo's .venv32, or uv's cpython x86."""
    cands = [os.environ.get('GX3MCP_PY32'),
             os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.venv32', 'Scripts', 'python.exe')]
    for c in cands:
        if c and os.path.exists(c):
            return c
    uv = shutil.which('uv')
    if uv:
        for args in (['python', 'find', 'cpython-3.12-windows-x86-none'], ['python', 'find', 'cpython-windows-x86']):
            r = subprocess.run([uv, *args], capture_output=True, text=True)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
    raise RuntimeError('32-bit Python not found: run  uv python install cpython-3.12-windows-x86  or set GX3MCP_PY32')


def _gx_pids():
    """GX Works3 and GX Simulator3 processes"""
    out = set()
    for img in ('GXW3.exe', 'FSimRun3.exe', 'FSim3Dlg.exe'):
        r = subprocess.run(['tasklist', '/FI', f'IMAGENAME eq {img}', '/FO', 'CSV', '/NH'], capture_output=True, text=True)
        out |= {int(l.split('","')[1]) for l in r.stdout.splitlines() if l.lower().startswith('"' + img[:-4].lower())}
    return out


_PLC_NAMES = {}


def plc_name(project):
    """CPU model name of a project as GX Works3 reports it (e.g. R08SF)"""
    if not _PLC_NAMES:
        for sid, _ in run_job('', [], product=True).get('series', []):
            for tid, tn in run_job('', [], product=True, series=sid).get('types', []):
                _PLC_NAMES[tid] = tn
    st = (run_job(project, [{'op': 'plc_type'}]).get('steps') or [{}, {}])
    t = st[1].get('type') if len(st) > 1 else None
    return _PLC_NAMES.get(t, 'R04')


CREDS = {}    # project path -> (user, password) for projects with user authentication (safety CPU)


SHOW = os.environ.get('GX3MCP_SHOW', '') not in ('', '0')     # watch GX Works3 work (window visible)
SHOW_HOLD = float(os.environ.get('GX3MCP_SHOW_HOLD', '3'))      # seconds the window stays up at the end of a job
SHOW_POUS = []                                                   # POU editors to open at the end (set per call)


def run_job(project, ops, timeout=600, **extra):
    """Runs the 32-bit worker; GX Works3 runs hidden and any GX process it started is ended afterwards.
    extra job keys: create={series,type,language} (new project at `project`), product=True (+series, units)"""
    tail = 0
    if SHOW and project and ops is not None and not extra.get('product'):
        # watch mode: show the GX Works3 window, open the POU editors that the job touches, pause at the end
        add = [{'op': 'show_pou', 'name': n} for n in SHOW_POUS] + [{'op': 'sleep', 'sec': SHOW_HOLD}]
        ops, tail = [{'op': 'show', 'show': 1}] + list(ops) + add, len(add)
    before = _gx_pids()
    cred = CREDS.get(os.path.normcase(os.path.abspath(project))) if project else None
    if cred and 'user' not in extra:
        extra = dict(extra, user=cred[0], password=cred[1])
    try:
        res = _run_job(project, ops, timeout, extra, before)
    finally:
        _kill_new(before)
    if tail and isinstance(res.get('steps'), list):
        # hide the watch-mode steps: callers read the steps of their own ops by position
        st = res['steps']
        k = next((i for i, x in enumerate(st) if x.get('op') == 'show'), None)
        if k is not None:
            del st[k]
            close = st[-1:] if st and st[-1].get('op') == 'close' else []
            body = st[:len(st) - len(close)]
            res['steps'] = body[:max(k, len(body) - tail)] + close
    return res


def _kill_new(before):
    for pid in _gx_pids() - before:
        subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True)


def _run_job(project, ops, timeout, extra=None, before=None):
    with tempfile.TemporaryDirectory(prefix='gx3oif_') as d:
        job = os.path.join(d, 'job.json')
        json.dump(dict({'project': project, 'ops': ops}, **(extra or {})), open(job, 'w', encoding='utf-8'))
        worker = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'openif_worker.py')
        out = os.path.join(d, 'out.json')
        # no pipes and no inherited handles: a visible GX Works3 outlives the worker and would hold them open
        try:
            r = subprocess.run([python32(), '-I', worker, job, out], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, timeout=timeout,
                               close_fds=True)
        finally:
            if before is not None:
                _kill_new(before)
        try:
            return json.loads(open(out, encoding='utf-8').read())
        except (OSError, ValueError):
            return {'ok': False, 'error': f'worker ended with code {r.returncode} and no result'}


def export_names(xml_path):
    d = open(xml_path, 'rb').read().decode('utf-16', 'ignore')
    return dict(pous=re.findall(r'<pou name="([^"]+)" pouType="(\w+)"', d),
                structs=re.findall(r'<dataType name="([^"]+)"', d),
                files=re.findall(r'<resource name="([^"]+)"', d) + re.findall(r'<folder name="([^"]+)"', d),
                labels=re.findall(r'<globalVars name="[^"]*"[^>]*>(.*?)</globalVars>', d, re.S),
                content={m.group(1): len(re.findall(r'<instruction |<block |<inVariable |<step ', m.group(2)))
                         + sum(len(t.strip()) for t in re.findall(r'<xhtml[^>]*>(.*?)</xhtml>', m.group(2), re.S))
                         for m in re.finditer(r'<pou name="([^"]+)"(.*?)</pou>', d, re.S)})


def _ensure_step_relay(project, workdir):
    """SFC needs step relay (S) points; new R projects have 0. Returns the project to import into."""
    from . import params
    from .project import Project
    pr = Project(project)
    try:
        cur = [r for r in params.listing(pr.dir, '^NID_DevRangeS$')]
        if not cur or cur[0]['value'] != '0x0800000000000000000000000100000000':
            return project, ''
        params.set_value(pr.dir, 'NID_DevRangeS', '0x0800000000000000080000000004000000')
        tmp = os.path.join(workdir, 'with_S.gx3')
        pr.save(tmp)
        return tmp, 'step relay S set to 8K points (was 0)'
    finally:
        pr.close()


def _empty_bodies(path, names):
    import sqlite3
    from .project import Project
    out = []
    try:
        pj = Project(path)
    except Exception:
        return []
    try:
        pous = {x['name']: x for x in pj.pous()}
        for n in names:
            x = pous.get(n)
            if not x:
                continue
            if x['lang'] == 'Ladder':
                ok = any(r['il'] and r['il'] != ['END'] for r in pj.ld_rungs(n))
            else:
                c = sqlite3.connect(pj.f(x['db']))
                tabs = [r[0] for r in c.execute("select name from sqlite_master where type='table'")]
                t = 'worksheet' if 'worksheet' in tabs else ('StBlocks' if 'StBlocks' in tabs else None)
                d = ''.join((v.decode('utf-16le', 'ignore') if isinstance(v, bytes) else str(v))
                            for (v,) in c.execute(f'select data from "{t}"')) if t else 'x'
                c.close()
                ok = bool(re.search(r'<block |<inVariable |<step |<contact |<coil ', d)) if t == 'worksheet' else bool(d.strip())
            if not ok:
                out.append(n)
    finally:
        pj.close()
    return out


def add(project, spec, save_as=''):
    """Import spec into project (in place, or into save_as), rebuild, verify by export."""
    project = os.path.abspath(project)
    target = os.path.abspath(save_as) if save_as else project
    spec = dict(spec)
    # GX Works3 compiles a label named like a device (xA = XA, d10) or an instruction/standard FB (tOn = TON)
    # into errors that only its GUI shows: refuse those names up front
    from . import instdb
    bad = []
    for k in ('fbs', 'functions', 'programs'):
        for q in spec.get(k) or []:
            for g in ('inputs', 'outputs', 'inouts', 'locals'):
                bad += [f"{q['name']}.{v['name']} {instdb.bad_label(v['name'])}" for v in q.get(g) or []
                        if instdb.bad_label(v['name'])]
    bad += [f"{v['name']} {instdb.bad_label(v['name'])}" for v in spec.get('labels') or [] if instdb.bad_label(v['name'])]
    bad += [f"{q['name']} {instdb.bad_label(q['name'])}" for k in ('fbs', 'functions', 'programs', 'structs')
            for q in spec.get(k) or [] if instdb.bad_label(q['name'])]
    if bad:
        return {'ok': False, 'target': target, 'error': 'invalid names (rename them): ' + '; '.join(bad), 'steps': []}
    from .project import Project as _P
    try:
        pj = _P(project)
    except RuntimeError:     # encrypted archive (project with user authentication): ask GX Works3 for the CPU
        pj = None
    if pj is None:
        cpu = plc_name(project)
        have = {}
    try:
        if pj is None:
            raise StopIteration
        cpu = pj.cpu()
        have = {x['name']: x for x in pj.pous()}
        # re-importing an existing ladder program empties it: keep its rungs unless a new body is given
        progs = []
        for q in spec.get('programs') or []:
            x = have.get(q['name'])
            if (x and x['lang'] == 'Ladder' and not (q.get('body') or '').strip()
                    and (q.get('language') or 'LD').upper() in ('LD', 'LADDER')):
                rungs = [r['il'] for r in pj.ld_rungs(q['name']) if r['il'] and r['il'] != ['END']]
                if rungs and not any(l.startswith('#') for r in rungs for l in r):
                    q = dict(q, body='\n\n'.join('\n'.join(r) for r in rungs))
            progs.append(q)
        spec['programs'] = progs
    except StopIteration:
        pass
    finally:
        if pj is not None:
            pj.close()
    plc = cpu if cpu and cpu != '?' else 'R04'
    cred = CREDS.get(os.path.normcase(project))
    if cred:
        CREDS[os.path.normcase(target)] = cred
    with tempfile.TemporaryDirectory(prefix='gx3oif_') as d:
        if cred:   # the staged copies keep the project's user authentication
            for n in ['final.gx3'] + [f'stage{k}.gx3' for k in range(64)]:
                CREDS[os.path.normcase(os.path.join(d, n))] = cred
        # importing globalVars REPLACES the whole "Global" list: merge the existing labels in first
        if spec.get('labels') or spec.get('remove_labels'):
            pre = os.path.join(d, 'pre.xml')
            run_job(project, [{'op': 'export', 'xml': pre}])
            if os.path.exists(pre):
                dx = open(pre, 'rb').read().decode('utf-16', 'ignore')
                drop = {l['name'] for l in spec.get('labels') or []} | set(spec.get('remove_labels') or [])
                raw = {'': ''}
                for m in re.finditer(r'<globalVars name="Global"([^>]*)>(.*?)</globalVars>', dx, re.S):
                    at = ' retain="true"' if 'retain="true"' in m.group(1) else ' constant="true"' if 'constant="true"' in m.group(1) else ''
                    # an exported variable's variableLineNumber addData makes GX skip it on import: strip it
                    keep = [re.sub(r'<addData>\s*<data name="[^"]*variableLineNumber".*?</addData>', '', v.group(0), flags=re.S)
                            for v in re.finditer(r'<variable name="([^"]+)".*?</variable>', m.group(2), re.S)
                            if v.group(1) not in drop]
                    raw[at] = raw.get(at, '') + ''.join(keep)
                spec['_global_raw'] = raw
        # GX Works3 imports FBD bodies only with import flags -1, and LD/SFC/FB bodies only with flags 1:
        # FBD programs go in a second import in the same session
        is_fbd = lambda q: (q.get('language') or '').upper() == 'FBD'
        # a ladder program with an inline ST box is imported whole: GX Works3 compiles the box on import, and
        # an inline ST box cannot be written into the project files (its state lives in the encrypted _Project.txc)
        has_ist = lambda q: re.search(r'^\s*INLINE_ST\b', q.get('body') or '', re.M)
        is_ld = lambda q: ((q.get('language') or 'LD').upper() in ('LD', 'LADDER') and (q.get('body') or '').strip()
                           and not has_ist(q))
        prgs = spec.get('programs') or []
        for q in prgs:
            if has_ist(q) and re.search(r'^\s*FBCALL\b', q.get('body') or '', re.M | re.I):
                raise ValueError(f"{q['name']}: a program cannot have both FBCALL and INLINE_ST rungs; "
                                 "call the FB inside the inline ST instead (inst(pin := x);)")
        fbd = [q for q in prgs if is_fbd(q)]
        # GX Works3 leaves a ladder PROGRAM body empty on import (FB bodies and SFC actions do arrive), so
        # each ladder program is imported on its own and saved: the body file that appears is that program's,
        # and its rungs are then written with the project editor (no compile needed to find it)
        ld = [q for q in prgs if is_ld(q)]
        # a ladder FB body with FBCALL has no MIL form: import it with a marker rung, then write the real rungs
        has_call = lambda q: (q.get('language') or 'ST').upper() in ('LD', 'LADDER') and re.search(
            r'^\s*FBCALL\b', q.get('body') or '', re.M | re.I)
        mfb = {}
        fbs = []
        for q in spec.get('fbs') or []:
            if has_call(q) and has_ist(q):
                raise ValueError(f"{q['name']}: an FB body cannot have both FBCALL and INLINE_ST")
            if has_call(q):
                mfb[q['name']] = (31000 + len(mfb), q)
                q = dict(q, body=f'LD SM400\nMOV K{mfb[q["name"]][0]} D0')
            fbs.append(q)
        spec['fbs'] = fbs
        main = dict(spec, programs=[q for q in prgs if not is_fbd(q) and not is_ld(q)])
        ops = []
        if any(main.get(k) for k in ('structs', 'fbs', 'functions', 'programs', 'labels', '_global_raw')):
            xml = os.path.join(d, 'import.xml')
            open(xml, 'w', encoding='utf-8').write(build_xml(main, plc))
            ops.append({'op': 'import', 'xml': xml, 'flags': 1})
        if fbd:    # FBD bodies arrive only with import flags -1
            xml = os.path.join(d, 'import_fbd.xml')
            open(xml, 'w', encoding='utf-8').write(build_xml({'programs': fbd}, plc))
            ops.append({'op': 'import', 'xml': xml, 'flags': -1})
        stages = []
        if ld:
            stages.append(os.path.join(d, 'stage0.gx3'))
            ops.append({'op': 'save_as', 'path': stages[-1]})
            for k, q in enumerate(ld):
                xml = os.path.join(d, f'import_ld{k}.xml')
                # the body is written afterwards: import the program empty (FBCALL / label rungs have no MIL form)
                open(xml, 'w', encoding='utf-8').write(build_xml({'programs': [dict(q, body='')]}, plc))
                stages.append(os.path.join(d, f'stage{k + 1}.gx3'))
                ops += [{'op': 'import', 'xml': xml, 'flags': 1}, {'op': 'save_as', 'path': stages[-1]}]
        final = os.path.join(d, 'final.gx3')
        ops.append({'op': 'save_as', 'path': final})
        chk = os.path.join(d, 'check.xml')
        if not save_as:
            bak = project[:-4] + '.bak.gx3' if project.lower().endswith('.gx3') else project + '.bak'
            shutil.copy2(project, bak)
        note = ''
        src = project
        if any((q.get('language') or '').upper() == 'SFC' for q in prgs):
            src, note = _ensure_step_relay(project, d)
        res = run_job(src, ops)
        if os.path.exists(final):
            if ld or mfb:
                from .project import Project
                from .server import _rungs
                seen = []
                for f in stages:
                    pj = Project(f)
                    seen.append({h for h, (lang, _) in pj.bodies().items() if lang == 'Ladder'})
                    pj.close()
                bodies = {}
                for k, q in enumerate(ld):
                    new = seen[k + 1] - seen[k]
                    if len(new) == 1:
                        bodies[q['name']] = '?' + new.pop()
                    else:
                        res.setdefault('steps', []).append({'op': 'ladder_write', 'pou': q['name'],
                                                            'error': f'{len(new)} new bodies'})

                def write(path, with_calls):
                    pj = Project(path)
                    try:
                        if mfb:
                            marks = {}
                            for h, (lang, _) in pj.bodies().items():
                                if lang == 'Ladder':
                                    for r in pj.ld_rungs('?' + h):
                                        m = re.fullmatch(r'MOV K(\d+) D0', ' '.join(r['il'][1:2]))
                                        if r['il'][:1] == ['LD SM400'] and m:
                                            marks[int(m.group(1))] = '?' + h
                            for name, (mk, q) in mfb.items():
                                if mk not in marks:
                                    res['steps'].append({'op': 'ladder_write', 'pou': name, 'error': 'FB body not found'})
                                    continue
                                names = [v['name'] for k in ('inputs', 'outputs', 'inouts', 'locals') for v in q.get(k) or []]
                                try:
                                    n, _ = pj.ld_write(marks[mk], _rungs(q['body']), 'replace', local_names=names,
                                                       local_kind=5126)
                                    res['steps'].append({'op': 'ladder_write', 'pou': name, 'rungs': n})
                                except Exception as ex:
                                    res['steps'].append({'op': 'ladder_write', 'pou': name, 'error': str(ex)})
                        for q in ld:
                            if q['name'] not in bodies:
                                continue
                            rungs = _rungs(q['body'])
                            loc = [v['name'] for v in (q.get('locals') or []) + q.get('_locals', [])]
                            try:
                                n, _ = pj.ld_write(bodies[q['name']], rungs, 'replace', local_names=loc or None)
                                res['steps'].append({'op': 'ladder_write', 'pou': q['name'], 'rungs': n})
                            except Exception as ex:
                                res['steps'].append({'op': 'ladder_write', 'pou': q['name'], 'error': str(ex)})
                        pj.save()
                    finally:
                        pj.close()

                # rungs written into a program that refer to its local labels / FB instances compile only after
                # those labels have been assigned memory by one Rebuild: rebuild once with the bodies still
                # empty when a program has locals, then write the bodies
                if mfb or any((q.get('locals') or q.get('_locals')) and q['name'] in bodies for q in ld):
                    pre = run_job(final, [{'op': 'rebuild'}, {'op': 'save'}])
                    res['steps'] += [dict(st, op='pre_' + st['op']) for st in pre.get('steps', [])]
                write(final, True)
            shutil.copy2(final, target)
            # Rebuild in a fresh session: in the import session OpenIF reports false errors for SFC
            # watch mode: the final session opens the editors of what was added
            SHOW_POUS[:] = [q['name'] for k in ('programs', 'fbs', 'functions') for q in spec.get(k) or []][:6]
            try:
                res2 = run_job(target, [{'op': 'rebuild'}, {'op': 'save'}, {'op': 'export', 'xml': chk}])
            finally:
                SHOW_POUS[:] = []
            res = dict(ok=res.get('ok', True) and res2.get('ok'), steps=res.get('steps', []) + res2.get('steps', []))
        if note:
            res['note'] = note
        names = export_names(chk) if os.path.exists(chk) else {}
    want = ([s['name'] for s in spec.get('structs') or []],
            [f['name'] for f in (spec.get('fbs') or []) + (spec.get('functions') or [])],
            [p['name'] for p in spec.get('programs') or []], [l['name'] for l in spec.get('labels') or []])
    have_pou = {n for n, _ in names.get('pous', [])}
    lab = ''.join(names.get('labels', []))
    missing = ([s for s in want[0] if s not in names.get('structs', [])] + [n for n in want[1] + want[2] if n not in have_pou]
               + [l for l in want[3] if f'name="{l}"' not in lab])
    # an empty body compiles with 0 errors, so check in the saved project that every program body arrived
    empty = _empty_bodies(target, [q['name'] for q in spec.get('programs') or []
                                   if q.get('body') or q.get('chart') or q.get('steps') or q.get('blocks')])
    werr = [st for st in res.get('steps', []) if st.get('op') == 'ladder_write' and st.get('error')]
    res.update(target=target, missing=missing, empty_bodies=empty, write_errors=werr)
    if missing or empty or werr:
        res['ok'] = False
    return res
