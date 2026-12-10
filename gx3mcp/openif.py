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


def _body(p):
    lang = (p.get('language') or 'ST').upper()
    if lang == 'ST':
        return f'<body><ST><xhtml xmlns="http://www.w3.org/1999/xhtml">{escape(p.get("body", ""))}</xhtml></ST></body>'
    if lang in ('LD', 'LADDER', 'IL'):
        ins = ''.join(f'<instruction step="0" content={quoteattr(l.strip())} />'
                      for l in p.get('body', '').splitlines() if l.strip() and not l.strip().startswith('#'))
        return (f'<body><LD /><addData><data name="{NS}bodyMLD" handleUnknown="implementation">'
                f'<bodyMLD>{ins}</bodyMLD></data></addData></body>')
    raise ValueError(f'language {lang!r}: use ST or LD')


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
        pous += f'<pou name={quoteattr(p["name"])} pouType="program">{_interface(p)}{_body(p)}</pou>'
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
        ops = [{'op': 'import', 'xml': xml}, {'op': 'rebuild'},
               {'op': 'save_as', 'path': target} if save_as else {'op': 'save'}, {'op': 'export', 'xml': chk}]
        res = run_job(project, ops)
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
