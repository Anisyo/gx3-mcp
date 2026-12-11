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
    return f'<variable name={quoteattr(v["name"])}{addr}><type>{_type(v["type"])}</type>{add}</variable>'


def _vars(tag, vs):
    return f'<{tag}>' + ''.join(_var(v) for v in vs) + f'</{tag}>' if vs else ''


_CI = ('<addData><data name="connectionInformation" handleUnknown="preserve"><connectionInformation useAutoConnector="false" '
       'useUserConnector="false" invisible="false" wasExplicitFeedback="false" /></data></addData>')


def _mld(text):
    lines = [l.strip() for l in (text or '').splitlines() if l.strip() and not l.strip().startswith('#')]
    ins = ''.join(f'<instruction step="{i}" content={quoteattr(l)} />' for i, l in enumerate(lines))
    return f'<LD /><addData><data name="{NS}bodyMLD" handleUnknown="implementation"><bodyMLD>{ins}</bodyMLD></data></addData>'


def _conn(ref, x1, y1, x2, y2, fp=None):
    f = f' formalParameter={quoteattr(fp)}' if fp is not None else ''
    return f'<connection refLocalId="{ref}"{f}><position x="{x1}" y="{y1}" /><position x="{x2}" y="{y2}" />{_CI}</connection>'


def _sfc(p):
    """p['steps'] = [{name (S device, e.g. 'S0'), action: IL (optional), transition: IL condition (without TRAN)}];
    p['jump'] = step name the last transition jumps back to (default: first step); jump: '' = end step."""
    steps = p['steps']
    jump = p.get('jump', steps[0]['name'])
    out, acts, trs = [], [], []
    lid, order, y, prev = 1, 1, 7, None
    ids = {}
    for k, st in enumerate(steps):
        sn = st['name']
        sid = lid; lid += 1; ids[sn] = sid
        cin = (f'<connectionPointIn>{_conn(prev, 10, y, 10, y - 6, "")}@@{sn}@@</connectionPointIn>' if prev
               else f'<connectionPointIn>@@{sn}@@</connectionPointIn>')
        out.append(f'<step localId="{sid}" height="6" width="14" name={quoteattr(sn)}'
                   + (' initialStep="true"' if k == 0 else '') + f' executionOrderId="{order}"><position x="3" y="{y}" />{cin}'
                   '<connectionPointOut formalParameter="1" /><connectionPointOutAction formalParameter="2" />'
                   f'<addData><data name="stepInformation" handleUnknown="preserve"><stepInformation endStep="false" '
                   f'startStep="{"true" if k == 0 else "false"}" stepProperty="" stepPropertyTarget="" stepDevice={quoteattr(sn)} />'
                   '</data></addData></step>'); order += 1
        if st.get('action'):
            an = f'{p["name"]}_Act_{sn}'
            acts.append(f'<action name={quoteattr(an)}><body>{_mld(st["action"])}</body></action>')
            out.append(f'<actionBlock localId="{lid}" width="12" height="4" executionOrderId="{order}"><position x="25" y="{y + 1}" />'
                       f'<connectionPointIn>{_conn(sid, 25, y + 3, 17, y + 3, "2")}</connectionPointIn><action localId="0">'
                       f'<relPosition x="0" y="0" /><reference name={quoteattr(an)} /></action></actionBlock>')
            lid += 1; order += 1
        tn = f'{p["name"]}_Trn_{sn}'
        trs.append(f'<transition name={quoteattr(tn)}><body>{_mld((st.get("transition") or "LD SM400") + chr(10) + "TRAN")}</body></transition>')
        ty = y + 12
        out.append(f'<transition localId="{lid}" height="6" width="12" executionOrderId="{order}"><position x="7" y="{ty}" />'
                   f'<connectionPointIn>{_conn(sid, 10, ty, 10, y + 6, "1")}</connectionPointIn><condition><reference name={quoteattr(tn)} />'
                   f'</condition><addData><data name="transitionInformation" handleUnknown="preserve"><transitionInformation '
                   f'transitionDevice="TR{k}" /></data></addData></transition>')
        prev = lid; lid += 1; order += 1; y = ty + 12
    xml = ''.join(out)
    if jump:
        if jump not in ids:
            raise ValueError(f'jump target {jump!r} is not a step')
        xml = xml.replace(f'@@{jump}@@', _conn(prev, 10, 7, 10, y - 6, ""))
    else:
        xml += (f'<step localId="{lid}" height="6" width="14" name="EndStep" executionOrderId="{order}"><position x="3" y="{y}" />'
                f'<connectionPointIn>{_conn(prev, 10, y, 10, y - 6, "")}</connectionPointIn><connectionPointOut formalParameter="1" />'
                '<connectionPointOutAction formalParameter="2" /><addData><data name="stepInformation" handleUnknown="preserve">'
                '<stepInformation endStep="true" startStep="false" stepProperty="" stepPropertyTarget="" stepDevice="" /></data>'
                '</addData></step>')
    xml = re.sub(r'@@[^@]+@@', '', xml).replace('<connectionPointIn></connectionPointIn>', '')
    return (f'<actions>{"".join(acts)}</actions><transitions>{"".join(trs)}</transitions>'
            f'<body><SFC>{xml}</SFC></body>')


def _fbd(p):
    """p['blocks'] = [{type: 'MOV', in: {'EN': 'SM400', 's': 'D0'}, out: {'d': 'D1'}}] - each block in its own row;
    inputs/outputs are devices, labels or constants. Pins left out stay unconnected."""
    out, lid, order, y = [], 1, 1, 4
    for b in p['blocks']:
        ins, outs = list((b.get('in') or {}).items()), list((b.get('out') or {}).items())
        if 'EN' not in dict(ins):
            ins.insert(0, ('EN', 'SM400'))
        in_pins = [n for n, _ in ins]
        out_pins = ['ENO'] + [n for n, _ in outs if n != 'ENO']
        h = 6 + 4 * max(len(in_pins), len(out_pins))
        bid = lid; lid += 1
        var_ids = {}
        for i, (pin, expr) in enumerate(ins):
            var_ids[pin] = lid
            out.append(f'<inVariable localId="{lid}" height="4" width="13" executionOrderId="{order}"><position x="6" y="{y + 4 + 4 * i}" />'
                       f'<expression>{escape(str(expr))}</expression></inVariable>'); lid += 1; order += 1
        iv = ''.join(f'<variable formalParameter={quoteattr(pin)}><connectionPointIn><relPosition x="0" y="{6 + 4 * i}" />'
                     f'{_conn(var_ids[pin], 21, y + 6 + 4 * i, 19, y + 6 + 4 * i)}</connectionPointIn></variable>'
                     for i, pin in enumerate(in_pins))
        ov = ''.join(f'<variable formalParameter={quoteattr(pin)}><connectionPointOut><relPosition x="13" y="{6 + 4 * j}" />'
                     '</connectionPointOut></variable>' for j, pin in enumerate(out_pins))
        border = order; order += 1
        pinfo = ''.join(f'<parameterInformation formalParameter={quoteattr(pin)} localId="{1000 + bid * 20 + k}" executionOrder="{border}" />'
                        for k, pin in enumerate(in_pins + out_pins))
        out.append(f'<block localId="{bid}" width="13" height="{h}" typeName={quoteattr(b["type"])} executionOrderId="{border}">'
                   f'<position x="21" y="{y}" /><inputVariables>{iv}</inputVariables><inOutVariables /><outputVariables>{ov}</outputVariables>'
                   '<addData><data name="blockInformation" handleUnknown="preserve"><blockInformation canEditLabel="false" extensible="false" />'
                   f'</data><data name="parameterInformations" handleUnknown="preserve"><parameterInformations>{pinfo}'
                   '</parameterInformations></data></addData></block>')
        for pin, expr in outs:
            j = out_pins.index(pin)
            out.append(f'<outVariable localId="{lid}" height="4" width="13" executionOrderId="{order}"><position x="38" y="{y + 4 + 4 * j}" />'
                       f'<connectionPointIn><relPosition x="0" y="2" />{_conn(bid, 38, y + 6 + 4 * j, 34, y + 6 + 4 * j, pin)}'
                       f'</connectionPointIn><expression>{escape(str(expr))}</expression></outVariable>'); lid += 1; order += 1
        y += h + 4
    return f'<body WorksheetName="ProgramBody"><LD>{"".join(out)}</LD></body>'


def _body(p):
    lang = (p.get('language') or 'ST').upper()
    if lang == 'ST':
        return f'<body><ST><xhtml xmlns="http://www.w3.org/1999/xhtml">{escape(p.get("body", ""))}</xhtml></ST></body>'
    if lang in ('LD', 'LADDER', 'IL'):
        return f'<body>{_mld(p.get("body", ""))}</body>'
    if lang == 'SFC':
        return _sfc(p)
    if lang in ('FBD', 'FBD/LD'):
        return _fbd(p)
    raise ValueError(f'language {lang!r}: use ST, LD, SFC or FBD')


def _interface(p):
    return ('<interface>' + _vars('inputVars', p.get('inputs')) + _vars('outputVars', p.get('outputs'))
            + _vars('inOutVars', p.get('inouts')) + _vars('localVars', p.get('locals')) + '</interface>')


def build_xml(spec, plc_type='R04'):
    structs, fbs, prgs, labels = (spec.get(k) or [] for k in ('structs', 'fbs', 'programs', 'labels'))
    dts = ''.join(f'<dataType name={quoteattr(s["name"])}><baseType><struct>'
                  + ''.join(_var(m) for m in s['members']) + '</struct></baseType></dataType>' for s in structs)
    pous = ''
    folders = []
    for f in fbs:
        folder = f.get('file') or 'FBFILE'
        folders.append(folder) if folder not in folders else None
        pous += (f'<pou name={quoteattr(f["name"])} pouType="functionBlock">{_interface(f)}{_body(f)}<addData>'
                 f'<data name="{NS}pouProperties" handleUnknown="implementation"><pouProperties isEnEno="false" isMcMcr="false" /></data>'
                 f'<data name="{NS}pouFolder" handleUnknown="implementation"><pouFolder name={quoteattr(folder)} /></data>'
                 f'</addData></pou>')
    res = ''
    for i, p in enumerate(prgs):
        extra = ''
        if (p.get('language') or '').upper() == 'SFC':
            extra = (f'<addData><data name="{NS}pouProperties" handleUnknown="implementation"><pouProperties '
                     f'title={quoteattr(p.get("title") or p["name"])} sfcBlockNo="{int(p.get("block", 0))}" /></data></addData>')
        pous += f'<pou name={quoteattr(p["name"])} pouType="program">{_interface(p)}{_body(p)}{extra}</pou>'
        res += (f'<resource name={quoteattr(p.get("file") or p["name"])}><pouInstance name={quoteattr(p["name"])} typeName="">'
                f'<addData><data name="{NS}pouInstancePosition" handleUnknown="implementation"><pouInstancePosition order="0" /></data>'
                f'<data name="{NS}pouInstanceExecuteOrder" handleUnknown="implementation"><pouInstanceExecuteOrder order="1" /></data>'
                f'</addData></pouInstance><addData><data name="{NS}resourceExecutionType" handleUnknown="implementation">'
                f'<resourceExecutionType type={quoteattr(p.get("execution") or "scan")} /></data></addData></resource>')
    gv = f'<globalVars name="Global">' + ''.join(_var(v) for v in labels) + '</globalVars>' if labels else ''
    fold = ''.join(f'<folder name={quoteattr(n)} type="functionBlock" functionBlockType="subroutine" />' for n in folders)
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
    r = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq GXW3.exe', '/FO', 'CSV', '/NH'], capture_output=True, text=True)
    return {int(l.split('","')[1]) for l in r.stdout.splitlines() if l.startswith('"GXW3')}


def run_job(project, ops, timeout=600):
    """Runs the 32-bit worker; GX Works3 runs hidden and any GX process it started is ended afterwards."""
    before = _gx_pids()
    try:
        return _run_job(project, ops, timeout)
    finally:
        for pid in _gx_pids() - before:
            subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True)


def _run_job(project, ops, timeout):
    with tempfile.TemporaryDirectory(prefix='gx3oif_') as d:
        job = os.path.join(d, 'job.json')
        json.dump({'project': project, 'ops': ops}, open(job, 'w', encoding='utf-8'))
        worker = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'openif_worker.py')
        r = subprocess.run([python32(), '-I', worker, job], capture_output=True, text=True, timeout=timeout)
        line = (r.stdout.strip().splitlines() or [''])[-1]
        try:
            return json.loads(line)
        except ValueError:
            return {'ok': False, 'error': (r.stdout + r.stderr)[-2000:]}


def export_names(xml_path):
    d = open(xml_path, 'rb').read().decode('utf-16', 'ignore')
    return dict(pous=re.findall(r'<pou name="([^"]+)" pouType="(\w+)"', d),
                structs=re.findall(r'<dataType name="([^"]+)"', d),
                files=re.findall(r'<resource name="([^"]+)"', d) + re.findall(r'<folder name="([^"]+)"', d),
                labels=re.findall(r'<globalVars name="[^"]*">(.*?)</globalVars>', d, re.S))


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


def add(project, spec, save_as=''):
    """Import spec into project (in place, or into save_as), rebuild, verify by export."""
    project = os.path.abspath(project)
    target = os.path.abspath(save_as) if save_as else project
    with tempfile.TemporaryDirectory(prefix='gx3oif_') as d:
        xml = os.path.join(d, 'import.xml')
        open(xml, 'w', encoding='utf-8').write(build_xml(spec))
        chk = os.path.join(d, 'check.xml')
        if not save_as:
            bak = project[:-4] + '.bak.gx3' if project.lower().endswith('.gx3') else project + '.bak'
            shutil.copy2(project, bak)
        note = ''
        src = project
        if any((p.get('language') or '').upper() == 'SFC' for p in spec.get('programs') or []):
            src, note = _ensure_step_relay(project, d)
        ops = [{'op': 'import', 'xml': xml}, {'op': 'rebuild'},
               {'op': 'save_as', 'path': target} if (save_as or src != project) else {'op': 'save'},
               {'op': 'export', 'xml': chk}]
        res = run_job(src, ops)
        if note:
            res['note'] = note
        names = export_names(chk) if os.path.exists(chk) else {}
    want = ([s['name'] for s in spec.get('structs') or []], [f['name'] for f in spec.get('fbs') or []],
            [p['name'] for p in spec.get('programs') or []], [l['name'] for l in spec.get('labels') or []])
    have_pou = {n for n, _ in names.get('pous', [])}
    lab = ''.join(names.get('labels', []))
    missing = ([s for s in want[0] if s not in names.get('structs', [])] + [n for n in want[1] + want[2] if n not in have_pou]
               + [l for l in want[3] if f'name="{l}"' not in lab])
    res.update(target=target, missing=missing)
    if missing:
        res['ok'] = False
    return res
