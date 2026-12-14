"""gx3-mcp: GX Works3 project (.gx3) editor + SLMP online access, no GUI automation.

Edits are made in a working copy of the project; nothing touches the .gx3 until gx3_save
(which writes a timestamped .bak.gx3 first and refuses if GX Works3 has the file locked).
After saving, open the project in GX Works3 and run Convert > Rebuild All before writing to the PLC.
"""
import json
import os
import shutil
import re
import struct

from mcp.server.mcpserver import MCPServer

from . import comments as cmt
from . import ethcfg, instdb, openif, params, unitcfg
from .project import Project, ProjectError
from .slmp import Slmp, is_bit

mcp = MCPServer('gx3')
OPEN = {}
ALLOW_PLC_WRITE = os.environ.get('GX3MCP_ALLOW_PLC_WRITE') == '1'


def P(path):
    key = os.path.normcase(os.path.abspath(path))
    if key not in OPEN:
        OPEN[key] = Project(os.path.abspath(path))
    return OPEN[key]


def _rungs(text):
    """IL text -> list of rungs. Rungs are separated by blank lines.
    A line starting with '//' is a statement (rung comment) rung of its own; '//' after an instruction is
    a plain comment and is dropped."""
    out, cur = [], []
    lines = iter(text.replace('\r', '').split('\n'))
    for line in lines:
        if line.strip().startswith('INLINE_ST'):      # inline ST box: keep the ST text verbatim up to its '}'
            buf, depth = [line], line.count('{') - line.count('}')
            while depth > 0:
                nxt = next(lines, None)
                if nxt is None:
                    raise ValueError("INLINE_ST { ... } is not closed with '}'")
                buf.append(nxt)
                depth += nxt.count('{') - nxt.count('}')
            cur.append('\n'.join(buf).strip())
            continue
        if line.strip().startswith('//'):
            if cur:
                out.append(cur)
                cur = []
            out.append([line.strip()])
            continue
        line = re.sub(r'\s*//.*$', '', line).strip()
        if not line:
            if cur:
                out.append(cur)
                cur = []
            continue
        cur.append(line)
    if cur:
        out.append(cur)
    return out


# ------------------------------------------------------------------ project
@mcp.tool()
def gx3_open(path: str) -> str:
    """Open a GX Works3 .gx3 project (works on a temp copy) and summarise CPU, POUs, modules, unsaved edits."""
    p = P(path)
    lines = [f'project: {p.path}', f'CPU: {p.cpu()}', f'unsaved edits: {sorted(p.changed) or "none"}', 'POUs:']
    for x in p.pous():
        lines.append(f"  {x['name']:<24} {x['lang']:<8} {x['kind']}")
    mods = params.module_dbs(p.dir)
    if mods:
        lines.append('module parameter DBs:')
        lines += [f"  {m['file']}: {m['model']} head {m['head_io']} slot {m['slot']}" for m in mods]
    if any(x['kind'].startswith('unknown') for x in p.pous()):
        lines.append('note: POU names come from converted data; for "?hash" POUs run Rebuild All once in GX Works3.')
    return '\n'.join(lines)


@mcp.tool()
def gx3_save(path: str, save_as: str = '') -> str:
    """Write the edited project. Default overwrites `path` after a timestamped .bak.gx3 backup;
    give save_as to write a new file instead (recommended for revisions, e.g. ..._R3.gx3)."""
    p = P(path)
    if save_as and os.path.exists(save_as):
        raise ProjectError(f'{save_as} exists; choose a new name')
    out, bak = p.save(save_as or None)
    return f'saved {out}' + (f' (backup {bak})' if bak else '') + \
        '\nNext: open in GX Works3 > Convert > Rebuild All, check 0 errors, then Online > Write to PLC.'


@mcp.tool()
def gx3_close(path: str) -> str:
    """Drop the working copy (unsaved edits are lost)."""
    key = os.path.normcase(os.path.abspath(path))
    p = OPEN.pop(key, None)
    if p:
        lost = sorted(p.changed)
        p.close()
        return 'closed' + (f'; discarded edits to {lost}' if lost else '')
    return 'not open'


# ------------------------------------------------------------------ ladder
@mcp.tool()
def ladder_read(path: str, pou: str, start: int = 0, count: int = 200) -> str:
    """Read a ladder POU as IL (Mitsubishi instruction list), one block per rung, numbered from 0."""
    rs = P(path).ld_rungs(pou)
    out = []
    for i, r in enumerate(rs[start:start + count], start):
        tag = {1: ' (statement)', 4: ' (FB call)', 5: ' (END)'}.get(r['blocktype'], '')
        out.append(f'# rung {i}{tag}\n' + '\n'.join(r['il']))
    return f'{len(rs)} rungs\n\n' + '\n\n'.join(out)


@mcp.tool()
def ladder_write(path: str, pou: str, il: str, mode: str = 'append', at: int = -1, count: int = -1) -> str:
    """Write ladder rungs given as IL. Rungs are separated by a blank line.
    Supported: LD/LDI/LDP/LDF/AND*/OR*, compare contacts (LD= AND<> OR>= ... with D/E prefixes),
    ANB/ORB/MPS/MRD/MPP, INV/MEP/MEF, OUT (incl. OUT T0 K10), SET/RST/PLS/PLF/FF, MC/MCR,
    any GX Works3 instruction by name (MOV, DMOVP, BMOV, +, E*, $MOV, BKCMP=, CALL, FOR/NEXT, CJ P10 ...),
    devices (X10 Y20 M0 D100 W1.A K4M0 D0Z1 R0 ZR0), constants (K H E "text"),
    labels incl. struct members and arrays (st.a[3]) that already exist in the project.
    FB call box (one rung): FBCALL <instance> pin:=value ... pin=>device, e.g.
      FBCALL meter1 xEn:=X0 iAddr:=K1 rValue=>D100 xDone=>M0
      BOOL pins are wired through ladder (xEn:=X0 becomes contact X0 -> pin); a network can be given as
      pin:={LD X1; AND X2} or pin=>{LD meter1.xDone; OUT M0}. The instance must be a label of the FB type and the
      project must have been rebuilt once since the instance was declared (labels get memory on Rebuild).
    Inline ST box (ladder_read shows it; to write one use gx3_add_objects, which imports through GX Works3):
      INLINE_ST { ...ST statements, may span lines... }, e.g.
      LD X0
      INLINE_ST {
        D600 := D600 + 1;
        IF D600 > 1000 THEN D600 := 0; END_IF;
      }
    mode: append (before END) | replace (whole POU) | insert (before rung `at`) | overwrite (rungs at..at+count-1)."""
    p = P(path)
    rungs = _rungs(il)
    if any(x.startswith('INLINE_ST') for r in rungs for x in r):
        raise ProjectError('inline ST boxes are compiled by GX Works3 on import: write the whole program (or FB) with '
                           'gx3_add_objects (same IL, INLINE_ST { ... } rungs; an existing program is replaced). '
                           'Read the current rungs first with ladder_read.')
    n, note = p.ld_write(pou, rungs, mode, None if at < 0 else at, None if count < 0 else count)
    return f'{n} rungs written to {pou} ({mode}){note}. Not saved yet: call gx3_save.'


@mcp.tool()
def ladder_delete(path: str, pou: str, start: int, count: int = 1) -> str:
    """Delete rungs start..start+count-1 (0-based, END is never deleted)."""
    return f'deleted {P(path).ld_delete(pou, start, count)} rungs'


@mcp.tool()
def ladder_find(path: str, text: str) -> str:
    """Cross-reference: find a device/label/instruction (regex) in all ladder POUs."""
    p, rx, out = P(path), re.compile(text, re.I), []
    for x in p.pous():
        if x['lang'] != 'Ladder':
            continue
        for i, r in enumerate(p.ld_rungs(x['name'])):
            hits = [l for l in r['il'] if rx.search(l)]
            if hits:
                out.append(f"{x['name']} rung {i}: " + ' | '.join(hits))
    return '\n'.join(out[:400]) or 'not found'


@mcp.tool()
def instruction_info(name: str) -> str:
    """Operand types of a GX Works3 instruction from the installed GX Works3 instruction library."""
    s = instdb.sig(name)
    if not s:
        return f'{name}: not found in {instdb.MLIB}'
    return f'{name}: MIL {s[0]} / LD {s[1]} / execution {"pulse" if s[2] == "p" else "normal"} / operands {s[3]}'


# ------------------------------------------------------------------ ST
@mcp.tool()
def st_read(path: str, pou: str) -> str:
    """Read an ST POU body."""
    return '\n\n'.join(d.replace('\r\n', '\n') for _, d in P(path).st_text(pou))


@mcp.tool()
def st_write(path: str, pou: str, text: str, old: str = '') -> str:
    """Replace an ST POU body (old empty) or replace one unique snippet `old` with `text`.
    The POU's compiled MIL is cleared; GX Works3 recompiles it on Rebuild All."""
    P(path).st_write(pou, text, old or None)
    return 'ST updated. Not saved yet: call gx3_save.'


# ------------------------------------------------------------------ comments / labels
def _dc(p, write=False):
    names = [n for n in os.listdir(p.dir) if n.endswith('_DC.db')]
    if not names:
        raise ProjectError('project has no device comment DB')
    return p.db(names[0], write)


@mcp.tool()
def comments_read(path: str, device_prefix: str = '', pattern: str = '', limit: int = 500) -> str:
    """Read device comments. device_prefix e.g. 'X', 'W', 'D'; pattern = regex on text or device."""
    c = _dc(P(path))
    rows = cmt.read(c, pattern or None, device_prefix or None, limit)
    c.close()
    return '\n'.join(f'{d}\t{t}' for d, t in rows) or 'none'


@mcp.tool()
def comments_write(path: str, items: dict[str, str]) -> str:
    """Write device comments: {"X0": "PB START", "W0.1": "...", "D100": ""} (empty text deletes)."""
    c = _dc(P(path), True)
    n = cmt.write(c, items)
    c.close()
    return f'{n} comments written. Not saved yet: call gx3_save.'


@mcp.tool()
def labels_list(path: str, kind: str = 'global') -> str:
    """List labels: kind = global | program-local | struct | FB | all."""
    L = P(path).labels
    if not L:
        return 'no LabelData.db'
    rows = L.listing(None if kind == 'all' else kind)
    return '\n'.join(f"{r['name']}\t{r['type']}\t{r['cls']}\t{r['device']}\t{r['comment']}" for r in rows) or 'none'


# ------------------------------------------------------------------ parameters
@mcp.tool()
def params_sections(path: str) -> str:
    """List parameter files (*.w3pa: CPU, system, module/Ethernet ...) with their dominant group."""
    return '\n'.join(f"{s['file']}\t{s['group']}\t{s['size']} B\t{', '.join(s['hints'])}"
                     for s in params.sections(P(path).dir))


@mcp.tool()
def params_get(path: str, pattern: str = '', section: str = '') -> str:
    """Read parameters by node-name regex, e.g. 'ENET.*(Ip|Subnet|Gateway)', 'PCRas', 'Timer'.
    Names come from GX Works3's ParameterDB (NID_...)."""
    rows = params.listing(P(path).dir, pattern or None, section or None)
    return '\n'.join(f"{r['section']}\t{r['name']}\t{r['value']}" for r in rows[:600]) or 'none'


@mcp.tool()
def params_set(path: str, name: str, value: str, section: str = '') -> str:
    """Set one parameter (exact NID name or 0x node id). IPs as dotted text, bools 0/1, numbers as text.
    If the node exists in several files (CPU port vs RJ71EN71) give `section` (file name from params_sections).
    Verify afterwards in GX Works3 (parameter dialog + Rebuild All)."""
    p = P(path)
    try:
        done = params.set_value(p.dir, name, value, section or None)
    except params.AmbiguousParam as e:
        raise ProjectError(f'{name} exists in several sections {e.args[0]}; nothing changed - retry with section=')
    for f, _, _ in done:
        p.changed.add(f)
    return '\n'.join(f'{f}: {o} -> {n}' for f, o, n in done) + '\nNot saved yet: call gx3_save.'


@mcp.tool()
def program_settings(path: str, program: str = '', execution: str = '', interval_ms: float = 0) -> str:
    """CPU parameter > Program Setting: list program files with execution type and fixed-scan interval, or change
    one: program (file name as listed), execution scan | initial | fixed | standby | event, interval_ms (fixed scan).
    Then gx3_save and gx3_rebuild. New programs get their type with gx3_add_objects (execution, interval)."""
    p = P(path)
    if program:
        f = params.program_setting_set(p.dir, program, execution or None, interval_ms or None)
        p.changed.add(f)
    rows = params.program_settings(p.dir)
    return '\n'.join(f"{r['name']}\t{r['execution']}" + (f"\t{r['interval_ms']} ms" if r['execution'] == 'fixed' else '')
                     for r in rows) + ('\nNot saved yet: call gx3_save.' if program else '')


@mcp.tool()
def module_params(path: str, file: str = '', pattern: str = '') -> str:
    """Intelligent/IO module parameter DBs. No file: list modules. With file: rows (table, label, index, value)."""
    root = P(path).dir
    if not file:
        return '\n'.join(f"{m['file']}\t{m['model']}\thead {m['head_io']}\tslot {m['slot']}\t{m['tables']}"
                         for m in params.module_dbs(root)) or 'no module parameter DBs'
    rows = params.module_rows(root, file, None, pattern or None)
    return '\n'.join(f"{r['table']}\t{r['label']}[{r['x']},{r['y']}]\t{r['value']}" for r in rows[:800])


@mcp.tool()
def module_param_set(path: str, file: str, table: str, label: str, value: str, x: int = 1, y: int = 1) -> str:
    """Set one module parameter row (see module_params for table/label/index)."""
    p = P(path)
    params.module_set(p.dir, file, table, label, value, x, y)
    p.changed.add(file)
    return 'set. Not saved yet: call gx3_save.'


# ------------------------------------------------------------------ Ethernet tables
def _sec(e, what):
    raise ProjectError(f'{what} exists in several sections {e.args[0]}; nothing changed - retry with section=')


def _drop_cache(*paths):
    for x in paths:
        k = os.path.normcase(os.path.abspath(x))
        p = OPEN.pop(k, None)
        if p:
            p.close()


@mcp.tool()
def gx3_watch(on: bool = True, hold_seconds: float = 3) -> str:
    """Watch mode: GX Works3 tools (add_objects, rebuild, new_project, sim_test, ...) show the GX Works3 window
    while they work, open the editors of the programs/FBs they add, and keep the window up for hold_seconds at
    the end (it closes after that; the work is saved in the project file). Off = hidden (default). Costs about
    1 s per job plus hold_seconds. Do not click in the window while a job runs. Default from env GX3MCP_SHOW=1."""
    from . import openif
    openif.SHOW = bool(on)
    openif.SHOW_HOLD = max(0.0, min(float(hold_seconds), 120.0))
    return f"watch mode {'on' if on else 'off'}" + (f', window stays {openif.SHOW_HOLD:g} s after each job' if on else '')


@mcp.tool()
def gx3_add_objects(path: str, spec: dict, save_as: str = '') -> str:
    """Create new structures, FBs, programs (with their program file) and global labels through GX Works3
    itself (OpenIF COM, GX Works3 must be installed; runs hidden, ~1-2 min), then Rebuild All and save.
    spec = {structs:[{name, members:[{name,type,comment}]}],
            fbs:[{name, language:'ST'|'LD', file:'FBFILE', inputs/outputs/inouts/locals:[{name,type,comment}], body}],
            programs:[{name, language:'ST'|'LD', file:<program file, default name>, execution:'scan'|'fixed'|..., locals, body}],
            functions:[{name, language:'ST'|'LD', file:'FUNFILE', return_type:'INT', inputs/outputs/locals, body}],
            labels:[{name, type, comment, address:'D100', init, retain:true | constant:true}], remove_labels:[names]}
    FX5: its default latch ranges (e.g. D200 and up) take only retain labels: give retain:true there.
    Locals/inputs also take init (initial value).
    Objects that already exist are replaced: give an existing FB/function with a new interface to edit it (its body
    must be given again). Global labels are merged into the existing list (same name = updated).
    An existing ladder program listed without a body keeps its rungs (to change only its locals).
    body: ST text, or for LD the IL as in ladder_write (one instruction per line, rungs separated by a blank line,
      e.g. 'LD i_En', 'OUT tOn K5', 'LD tOn.S'). A ladder program body may call FBs: 'FBCALL inst pin:=X0 out=>D0'
      (declare inst in locals). Bodies are checked after import: empty_bodies lists any that did not arrive.
    SFC program: language 'SFC', chart: list alternating steps and transitions:
      {'step':'S1','action': IL}, {'when': IL condition e.g. 'LD X100'},
      {'select': [branch, ...]} after a step (each branch starts with 'when'; a branch without jump/end continues
      at the step after the block), {'parallel': [branch, ...]} after a transition (branches start and end with a
      step; a 'when' must follow), {'jump':'S0'}, {'end': True}. Simple form: steps:[{name, action, transition}].
      Step relay S is set to 8K points automatically when the project has none.
    FBD program: language 'FBD', blocks:[{id, type, in:{pin: value | '@id.pin' | '@id'}, out:{pin: device}, instance}]:
      any GX Works3 instruction (MOV: EN s/ENO d), IEC function (ADD: IN1 IN2 -> return '@id') or FB (TON: IN PT/Q ET,
      instance becomes a local label). Pins are checked against GX Works3's libraries; EN defaults to SM400.
    Types: BOOL INT DINT WORD DWORD REAL LREAL TIME STRING(n) TIMER COUNTER, 'INT[0..9]', struct or FB names.
    Default writes in place after a .bak.gx3 copy; give save_as for a new file (recommended).
    Ladder bodies may contain inline ST boxes as a rung output: LD X0 / INLINE_ST { D0 := D0 + 1; } (multi-line OK);
    GX Works3 compiles them on import (giving an existing program replaces it: read it first with ladder_read)."""
    src = os.path.abspath(path)
    k = os.path.normcase(src)
    if k in OPEN and OPEN[k].changed:
        raise ProjectError(f'{path} has unsaved MCP edits: call gx3_save first')
    r = openif.add(src, spec, save_as)
    _drop_cache(src, r.get('target', src))
    reb = next((s for s in r.get('steps', []) if s['op'] == 'rebuild'), {})
    head = 'OK' if r.get('ok') else 'FAILED'
    out = [f"{head}: {r.get('target')}",
           f"rebuild: errors {reb.get('errors')}, warnings {reb.get('warnings')}, compiled {reb.get('compiled')}"]
    if r.get('missing'):
        out.append(f"not created: {r['missing']}")
    if r.get('error'):
        out.append(r['error'])
    if not r.get('ok'):
        out.append('steps: ' + json.dumps(r.get('steps', [])))
        out.append('Rebuild errors are listed in GX Works3 (open the file > Convert > Rebuild All).')
    return '\n'.join(out)


KINDS = {'program': 1, 'fb_file': 8, 'fun_file': 16, 'fb': 32, 'function': 256, 'global_list': 2048, 'struct': 4096}


def _target(path, save_as):
    src = os.path.abspath(path)
    k = os.path.normcase(src)
    if k in OPEN and OPEN[k].changed:
        raise ProjectError(f'{path} has unsaved MCP edits: call gx3_save first')
    if save_as:
        dst = os.path.abspath(save_as)
        if os.path.exists(dst):
            raise ProjectError(f'{save_as} exists')
        shutil.copy2(src, dst)
        return src, dst
    shutil.copy2(src, src[:-4] + '.bak.gx3')
    return src, src


def _steps(r):
    return [s for s in r.get('steps', []) if s['op'] not in ('open', 'close')]


_TYPES = {}


def _plc_codes(name):
    if not _TYPES:
        for sid, sn in openif.run_job('', [], product=True).get('series', []):
            for tid, tn in openif.run_job('', [], product=True, series=sid).get('types', []):
                _TYPES[tn.upper()] = (sid, tid, sn)
    n = name.upper().replace('CPU', '') if name.upper() not in _TYPES else name.upper()
    if n not in _TYPES:
        raise ProjectError(f'unknown CPU {name}; known: {", ".join(sorted(_TYPES))}')
    return _TYPES[n]


@mcp.tool()
def gx3_login(path: str, user: str, password: str) -> str:
    """Remember the user/password of a project with user authentication (safety CPU projects): every tool that
    runs GX Works3 on that file then opens it with them (kept in memory for this session only)."""
    openif.CREDS[os.path.normcase(os.path.abspath(path))] = (user, password)
    r = openif.run_job(os.path.abspath(path), [])
    st = (r.get('steps') or [{}])[0]
    return 'OK' if st.get('rc') == '0x0' else f"FAILED to open ({st.get('rc')}): wrong user/password?"


@mcp.tool()
def gx3_new_project(path: str, cpu: str = 'R04', language: str = 'LD', title: str = '', user: str = '',
                    password: str = '') -> str:
    """Create a new, empty GX Works3 project (.gx3) through GX Works3 (hidden, ~30 s).
    cpu: R00..R120, R04EN, R08P/PSF/SF (process/safety), RJ72GF15-T2, L04H/L08H/L16H, FX5U/FX5UJ/FX5S, R16NC
    (exact list from GX Works3: call gx3_plc_types). language of the first program: LD, ST, SFC, FBD.
    Safety CPUs (..SF / ..PSF) need user + password (project user authentication); later calls use them too."""
    dst = os.path.abspath(path)
    if os.path.exists(dst):
        raise ProjectError(f'{path} exists')
    sid, tid, sn = _plc_codes(cpu)
    lang = {'LD': 1, 'LADDER': 1, 'ST': 2, 'SFC': 3, 'FBD': 4, 'FBD/LD': 4}[language.upper()]
    if 'SF' in cpu.upper() and not user:
        raise ProjectError('safety CPU projects need user authentication: give user and password')
    if user:
        openif.CREDS[os.path.normcase(dst)] = (user, password)
    r = openif.run_job(dst, [{'op': 'save'}], create={'series': sid, 'type': tid, 'language': lang, 'title': title,
                                                     'save_type': 1})
    ok = r.get('ok') and os.path.exists(dst)
    return f"{'OK' if ok else 'FAILED'}: {dst} ({sn} {cpu.upper()}, {language.upper()})" + ('' if ok else '\n' + json.dumps(r))


@mcp.tool()
def gx3_plc_types() -> str:
    """CPU models this GX Works3 install can create, by series (from GX Works3 itself)."""
    _plc_codes('R04')
    by = {}
    for n, (_, _, sn) in _TYPES.items():
        by.setdefault(sn, []).append(n)
    return '\n'.join(f'{k}: {", ".join(v)}' for k, v in by.items())


@mcp.tool()
def gx3_objects(path: str) -> str:
    """List a project's objects as GX Works3 sees them: programs, FBs, functions, structures, global label
    lists, POUs locked with a block password, CPU type."""
    r = openif.run_job(os.path.abspath(path), [{'op': 'plc_type'}, {'op': 'pou_names', 'type': 1}, {'op': 'pou_names', 'type': 32},
                                             {'op': 'pou_names', 'type': 256}, {'op': 'sdt_names'}, {'op': 'global_lists'},
                                             {'op': 'locked_pous', 'type': 0}])
    st = _steps(r)
    if len(st) < 7:
        return 'FAILED: ' + json.dumps(r)
    _plc_codes('R04')
    names = {t: n for n, (_, t, _) in _TYPES.items()}
    return '\n'.join([f"cpu: {names.get(st[0].get('type'), st[0].get('type'))}",
                      f"programs: {st[1]['names']}", f"function blocks: {st[2]['names']}", f"functions: {st[3]['names']}",
                      f"structures: {st[4]['names']}", f"global label lists: {st[5]['names']}",
                      f"block-password locked: {st[6]['names']}"])


@mcp.tool()
def gx3_object_edit(path: str, action: str, name: str, kind: str, new_name: str = '', save_as: str = '') -> str:
    """Delete or rename a project object through GX Works3, then save.
    action: 'delete' | 'rename'. kind: program | fb | function | struct | global_list | fb_file | fun_file.
    Rename does not update callers (same as GX Works3): fix references, then gx3_rebuild.
    Default writes in place after a .bak.gx3 copy; give save_as for a new file."""
    if kind not in KINDS or action not in ('delete', 'rename'):
        raise ProjectError(f'kind one of {list(KINDS)}, action delete|rename')
    src, dst = _target(path, save_as)
    op = {'op': action, 'name': name, 'type': KINDS[kind]}
    if action == 'rename':
        op['new'] = new_name
    r = openif.run_job(dst, [op, {'op': 'save'}])
    _drop_cache(src, dst)
    st = _steps(r)
    msg = {'0x1902': 'not found', '0x1001': 'not allowed for this kind'}.get(st[0].get('rc'), st[0].get('rc')) if st else ''
    return f"{'OK' if r.get('ok') and st and st[0]['rc'] == '0x0' else 'FAILED'}: {action} {kind} {name} ({msg}) -> {dst}"


@mcp.tool()
def gx3_change_cpu(path: str, cpu: str, save_as: str = '') -> str:
    """Change the project's CPU type (e.g. R04 -> R08, within or across series as GX Works3 allows), then save.
    Give save_as to keep the original."""
    sid, tid, sn = _plc_codes(cpu)
    src, dst = _target(path, save_as)
    r = openif.run_job(dst, [{'op': 'change_plc', 'series': sid, 'type': tid, 'path': dst}, {'op': 'save'}, {'op': 'plc_type'}])
    _drop_cache(src, dst)
    st = _steps(r)
    ok = r.get('ok') and st and st[0]['rc'] == '0x0' and st[-1].get('type') == tid
    return f"{'OK' if ok else 'FAILED'}: {dst} -> {cpu.upper()}" + ('' if ok else '\n' + json.dumps(st))


@mcp.tool()
def gx3_block_password(path: str, pou: str, password: str, action: str = 'add', save_as: str = '') -> str:
    """Block password on a POU (program, FB or function body protection; password 6-32 characters).
    action 'add' (then save) | 'check' (tests the password against an existing lock). A locked body can no
    longer be read or edited by this MCP's file-level tools."""
    if not 6 <= len(password) <= 32:
        raise ProjectError('block password must be 6-32 characters')
    if action == 'add':
        src, dst = _target(path, save_as)
        r = openif.run_job(dst, [{'op': 'add_password', 'pou': pou, 'password': password}, {'op': 'save'}])
        _drop_cache(src, dst)
    else:
        dst = os.path.abspath(path)
        r = openif.run_job(dst, [{'op': 'unlock_password', 'pou': pou, 'password': password}])
    st = _steps(r)
    rc = st[0]['rc'] if st else '?'
    lk = _steps(openif.run_job(dst, [{'op': 'locked_pous', 'type': 0}]))    # the list updates only after reopening
    return (f"{'OK' if rc == '0x0' else 'FAILED'} ({ {'0x100a': 'invalid password', '0x1f00': 'wrong password'}.get(rc, rc) }): {dst}; "
            f"locked POUs: {lk[0].get('names') if lk else '?'}")


@mcp.tool()
def gx3_verify(path: str, other: str, report_dir: str = '') -> str:
    """Compare two projects with GX Works3's verify (programs, parameters, labels...). Returns identical or not;
    GX Works3 writes its report into report_dir (default: a folder next to path)."""
    a = os.path.abspath(path)
    rep = os.path.abspath(report_dir) if report_dir else a[:-4] + '_verify'
    r = openif.run_job(a, [{'op': 'verify', 'other': os.path.abspath(other), 'report': rep}])
    st = _steps(r)
    if not st or st[0]['rc'] != '0x0':
        return 'FAILED: ' + json.dumps(r)
    files = [os.path.join(rep, f) for f in os.listdir(rep)] if os.path.isdir(rep) else []
    return f"{'IDENTICAL' if st[0]['identical'] else 'DIFFERENT'}; report: {files or rep}"


_BIT_DEV = re.compile(r'(X|Y|M|L|B|F|SB|V|S|SM|TS|TC|CS|CC|STS|STC|LTS|LTC|LSTS|LSTC|LCS|LCC|DX|DY)[0-9A-F]+$', re.I)


@mcp.tool()
def gx3_sim_test(path: str, steps: list, settle: float = 20) -> str:
    """Run the project in GX Simulator3 (offline, no PLC) and drive/check devices: GX Works3 starts the simulator,
    writes the project to it and RUNs it; afterwards the simulator is stopped. Rebuild the project first.
    steps, in order: {'set': {'X0': 1, 'D300': -5, 'D400:32': 70000}}   (bit 0/1, word, ':32' = double word)
                     {'wait': 0.5}                                        (seconds)
                     {'get': ['Y1', 'D100', 'D400:32']}
                     {'expect': {'D100': 2, 'Y1': 1}}                     (get + compare; FAIL lines listed)
    Global labels with an assigned device may be used by name. settle: seconds to let the simulator start."""
    a = os.path.abspath(path)
    lab = {}
    try:
        for r in P(a).labels.listing('global'):
            if r.get('device'):
                lab[r['name']] = r['device']
    except Exception:
        pass

    def dev(n):
        d, _, w = lab.get(n.split(':')[0], n.split(':')[0]).partition(':')
        w = n.partition(':')[2] or w
        kind = 'dwords' if w == '32' else 'bits' if _BIT_DEV.match(d) or '.' in d else 'words'
        return d.upper(), kind

    ops = [{'op': 'sim_start', 'mode': 0}, {'op': 'sleep', 's': settle}, {'op': 'plc_online'}]
    plan = []
    for stp in steps:
        if 'wait' in stp:
            ops.append({'op': 'sleep', 's': float(stp['wait'])})
        elif 'set' in stp:
            o = {'op': 'dev_set'}
            for n, v in stp['set'].items():
                d, k = dev(n)
                v = int(v)
                if k == 'dwords':      # as two words (low, high)
                    m = re.match(r'([A-Z]+)(\d+)$', d)
                    o.setdefault('words', []).extend([d, f'{m.group(1)}{int(m.group(2)) + 1}'])
                    o.setdefault('word_values', []).extend([v & 0xffff, (v >> 16) & 0xffff])
                else:
                    o.setdefault(k, []).append(d)
                    o.setdefault(k[:-1] + '_values', []).append(v)
            ops.append(o)
        else:
            names = list(stp.get('get') or stp.get('expect') or [])
            o = {'op': 'dev_get'}
            for n in names:
                d, k = dev(n)
                if k == 'dwords':
                    m = re.match(r'([A-Z]+)(\d+)$', d)
                    o.setdefault('words', []).extend([d, f'{m.group(1)}{int(m.group(2)) + 1}'])
                else:
                    o.setdefault(k, []).append(d)
            ops.append(o)
            plan.append((len(ops) - 1, names, stp.get('expect')))
    ops.append({'op': 'sim_stop'})
    r = openif.run_job(a, ops)
    st = r.get('steps') or []
    if len(st) < len(ops) + 1:
        return 'FAILED: ' + json.dumps(r)[:1500]
    on = st[3]
    out = [f"simulator: online={on.get('online')} simulation={on.get('simulation')} cpu={on.get('type')}"]
    fails = 0
    for i, s in enumerate(st[1:-1]):
        if s['op'] in ('dev_set', 'dev_get') and s.get('rc') != '0x0':
            out.append(f"step {i}: {s['op']} rc {s.get('rc')} (device not accepted)")
            fails += 1
        if s.get('errors'):
            out.append(f"step {i}: not readable: {', '.join(s['errors'])}")
    for idx, names, exp in plan:
        s = st[idx + 1]
        vals = {**s.get('bits', {}), **s.get('words', {})}

        def val(n):
            d, k = dev(n)
            if k != 'dwords':
                return vals.get(d)
            m = re.match(r'([A-Z]+)(\d+)$', d)
            lo, hi = vals.get(d), vals.get(f'{m.group(1)}{int(m.group(2)) + 1}')
            if lo is None or hi is None:
                return None
            v = (lo & 0xffff) | ((hi & 0xffff) << 16)
            return v - (1 << 32) if v >= 1 << 31 else v
        got = {n: val(n) for n in names}
        if exp:
            bad = {n: (got[n], v) for n, v in exp.items() if got.get(n) != v}
            fails += len(bad)
            out.append(('FAIL ' + ', '.join(f'{n}={g} (expected {v})' for n, (g, v) in bad.items())) if bad else f'OK {got}')
        else:
            out.append(f'{got}')
    out.insert(0, 'PASS' if not fails else f'{fails} FAILED')
    return '\n'.join(out)


@mcp.tool()
def gx3_pou_read(path: str, pou: str, kind: str = 'program') -> str:
    """Read a program / FB / function as GX Works3 exports it (~30 s), in a form you can edit and give back to
    gx3_add_objects (which then replaces the POU):
    SFC -> steps with their action IL and 'S1 --[LD X1]--> S2' links (selection / parallel split / parallel join);
    FBD -> blocks:[{id, type, instance, in:{pin: value | '@id.pin'}, out:{pin: device}}]; ST -> text.
    Ladder bodies read faster with ladder_read. kind: program | fb | function."""
    from . import pouxml
    a = os.path.abspath(path)
    import tempfile
    with tempfile.TemporaryDirectory(prefix='gx3pou_') as d:
        x = os.path.join(d, 'pou.xml')
        r = openif.run_job(a, [{'op': 'export_object', 'name': pou, 'type': KINDS[kind], 'xml': x}])
        if not os.path.exists(x):
            return 'FAILED: ' + json.dumps(r)
        raw = open(x, 'rb').read()
        txt = raw.decode('utf-16') if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else raw.decode('utf-8-sig')
        txt = re.sub(r'encoding="[^"]*"', 'encoding="utf-8"', txt, count=1)
    lang, v = pouxml.read(txt, pou)
    if lang == 'FBD':
        return f'{pou}: FBD\n' + json.dumps({'name': pou, 'language': 'FBD', 'blocks': v}, ensure_ascii=False, indent=1)
    return f'{pou}: {lang}\n' + '\n'.join(v)


@mcp.tool()
def gx3_export_xml(path: str, xml_path: str) -> str:
    """Export the whole project as PLCopen XML through GX Works3 (OpenIF): POUs, FBs, structs, labels, comments."""
    r = openif.run_job(os.path.abspath(path), [{'op': 'export', 'xml': os.path.abspath(xml_path)}])
    return json.dumps(r)


@mcp.tool()
def gx3_rebuild(path: str, save: bool = True) -> str:
    """Rebuild All through GX Works3 (OpenIF), optionally save. Returns error/warning counts."""
    k = os.path.normcase(os.path.abspath(path))
    if k in OPEN and OPEN[k].changed:
        raise ProjectError(f'{path} has unsaved MCP edits: call gx3_save first')
    ops = [{'op': 'rebuild'}] + ([{'op': 'save'}] if save else [])
    r = openif.run_job(os.path.abspath(path), ops)
    _drop_cache(path)
    return json.dumps(r)


@mcp.tool()
def module_config(path: str) -> str:
    """System configuration: main base / power supply and the modules mounted in the slots
    (System Parameter > I/O Assignment). An empty base list stops GX Works3 from opening Module Configuration."""
    p = P(path)
    sec, bases, mods = unitcfg.read(p.dir)
    out = [sec]
    out += [f"base {b['index']}: {b['base'] or '(none)'} {b['slots']} slots, power {b['power'] or '(none)'}" for b in bases] or ['base: (not set)']
    out += [f'slot module: {m}' for m in mods]
    return '\n'.join(out)


@mcp.tool()
def module_config_set(path: str, base: str = 'R35B', power: str = 'R61P') -> str:
    """Set the main base and power supply. base: R33B | R35B | R38B | R312B | R310RB;
    power: R61P | R62P | R63P | R64P | R63RP | R64RP. Adding new modules still needs GX Works3."""
    p = P(path)
    sec, msg = unitcfg.base_set(p.dir, base, power)
    p.changed.add(sec)
    return f'{sec}: {msg}. Not saved yet: call gx3_save.'


@mcp.tool()
def ext_devices(path: str, section: str = '') -> str:
    """External Device Configuration (Ethernet Configuration) of the CPU built-in port or an RJ71EN71 port.
    Without section lists which parameter files carry the table."""
    root = P(path).dir
    if not section:
        tabs = ethcfg.tables(root, ethcfg.ENET_EXT)
        if len(tabs) != 1:
            return 'sections with External Device Configuration:\n' + '\n'.join(f'{f}\t{n} rows' for f, n in tabs)
    sec, rows = ethcfg.ext_read(root, section or None)
    head = f'{sec}\nNo\tmethod\tproto\topen\tPLC port\tdevice IP\tdevice port'
    return head + '\n' + '\n'.join(
        f"{r['no']}\t{r['method']}\t{r['protocol']}\t{r['open']}\t{r['plc_port']}\t{r['device_ip']}\t{r['device_port']}"
        for r in rows)


@mcp.tool()
def ext_device_edit(path: str, action: str, section: str = '', no: int = 0, method: str = 'SLMP',
                    protocol: str = 'TCP', open_method: str = '', plc_port: int = 0, device_ip: str = '',
                    device_port: int = 0) -> str:
    """Edit External Device Configuration. action: add | set (replace row `no`) | delete (row `no`) | clear.
    method: SLMP | Socket | MELSOFT | PredefinedProtocol | BroadcastSend | MODBUS/TCP (RJ71EN71) |
    FixedBuffer(Procedure) | FixedBuffer(NoProcedure) (RJ71EN71) or a number. open_method: Active | Unpassive |
    Fullpassive (TCP). PLC port 1-4999 or 5010-65534. Active/Fullpassive/UDP also need device_ip + device_port.
    Rows are renumbered automatically. GX Works3 redraws the configuration picture when the dialog is opened."""
    p = P(path)
    try:
        sec, msg = ethcfg.ext_write(p.dir, action, section or None, no or None, method, protocol,
                                    open_method or None, plc_port or None, device_ip, device_port or None)
    except params.AmbiguousParam as e:
        _sec(e, 'External Device Configuration')
    p.changed.add(sec)
    return f'{sec}: {msg}. Not saved yet: call gx3_save.'


@mcp.tool()
def simple_cpu_comm(path: str, section: str = '') -> str:
    """Simple CPU Communication settings (CPU built-in port or RJ71EN71): one line per setting."""
    root = P(path).dir
    if not section:
        tabs = ethcfg.tables(root, ethcfg.ENET_SCPU)
        if len(tabs) != 1:
            return 'sections with Simple CPU Communication:\n' + '\n'.join(f'{f}\t{n} settings' for f, n in tabs)
    sec, rows = ethcfg.scpu_read(root, section or None)
    out = [sec]
    for r in rows:
        mode = f"every {r['interval_ms']} ms" if r['fixed'] else 'on request'
        out.append(f"{r['no']}: {r['pattern']} {mode} | {r['target']} {r['ip']}:{r['port']} (host port {r['host_port']}, "
                   f"conn {r['conn']}) | bits {r['bit_points']} {r['local_bit']}<->{r['remote_bit']} | words "
                   f"{r['word_points']} {r['local_word']}<->{r['remote_word']} | timeout {r['timeout_ms']} ms, "
                   f"retries {r['retries']}, monitor {r['monitor_s']} s, option {r['option']} | {r['comment']}")
    return '\n'.join(out)


@mcp.tool()
def simple_cpu_comm_edit(path: str, action: str, section: str = '', no: int = 0, fields: dict | None = None) -> str:
    """Edit Simple CPU Communication. action: add | set (row `no`) | delete (row `no`) | clear.
    fields (add: target, ip, points and devices required; set: only what changes): pattern read|write,
    fixed 0 (on request)|1 (fixed interval), interval_ms, target (e.g. 'MODBUS/TCP', 'iQ-R (Ethernet module)',
    'SIEMENS S7', 'KEYENCE KV', 'OMRON' or the id), ip, port (default per target, MODBUS 502), host_port
    (auto for non-MELSEC targets), bit_points, word_points, local_bit, local_word, remote_bit, remote_word
    (devices as GX shows them: 'D3424', 'M96', MODBUS 'Holding Register768' / 'Input Register0' / 'Coil0' /
    'Input0'), timeout_ms (default 1000), retries (3), monitor_s (fixed interval, default 30),
    option (MODBUS unit ID, default 1), comment.
    Read: remote -> local (remote is GX's Source column); write: local -> remote (Destination column).
    Connection numbers are recomputed per remote IP:port."""
    p = P(path)
    try:
        sec, msg = ethcfg.scpu_write(p.dir, action, section or None, no or None, fields or {})
    except params.AmbiguousParam as e:
        _sec(e, 'Simple CPU Communication')
    p.changed.add(sec)
    return f'{sec}: {msg}. Not saved yet: call gx3_save.'


# ------------------------------------------------------------------ online (SLMP)
def _conv(words, dtype):
    raw = struct.pack('<%dH' % len(words), *words)
    if dtype == 'int16':
        return list(struct.unpack('<%dh' % len(words), raw))
    if dtype == 'int32':
        return list(struct.unpack('<%di' % (len(words) // 2), raw))
    if dtype == 'float':
        return [round(x, 6) for x in struct.unpack('<%df' % (len(words) // 2), raw)]
    if dtype == 'string':
        return raw.split(b'\0')[0].decode('ascii', 'replace')
    return words


@mcp.tool()
def plc_info(host: str, port: int = 5000) -> str:
    """Connect by SLMP (3E binary, TCP) and read the CPU model."""
    m, code = Slmp(host, port).cpu_model()
    return f'{m} (code 0x{code:04X})'


@mcp.tool()
def plc_read(host: str, device: str, count: int = 1, dtype: str = 'uint16', port: int = 5000) -> str:
    """Read devices online. Bit devices (X Y M B SM TS ...) return 0/1; words: dtype uint16|int16|int32|float|string
    (count = number of values; 32-bit types read 2 words each)."""
    s = Slmp(host, port)
    if is_bit(device):
        return str(s.read_bits(device, count))
    n = count * (2 if dtype in ('int32', 'float') else 1)
    return str(_conv(s.read_words(device, n), dtype))


@mcp.tool()
def plc_write(host: str, device: str, values: list[float], dtype: str = 'int16', port: int = 5000) -> str:
    """Write devices online (needs env GX3MCP_ALLOW_PLC_WRITE=1). Bits 0/1; words int16|uint16|int32|float."""
    if not ALLOW_PLC_WRITE:
        return 'refused: set GX3MCP_ALLOW_PLC_WRITE=1 in the MCP server environment to allow writes to a live PLC'
    s = Slmp(host, port)
    if is_bit(device):
        s.write_bits(device, [int(v) for v in values])
    elif dtype in ('int32', 'float'):
        raw = b''.join(struct.pack('<i' if dtype == 'int32' else '<f', int(v) if dtype == 'int32' else v) for v in values)
        s.write_words(device, list(struct.unpack('<%dH' % (len(raw) // 2), raw)))
    else:
        s.write_words(device, [int(v) for v in values])
    return 'written'


@mcp.tool()
def plc_run_stop(host: str, action: str, port: int = 5000) -> str:
    """Remote RUN or STOP (needs GX3MCP_ALLOW_PLC_WRITE=1). action: run | stop."""
    if not ALLOW_PLC_WRITE:
        return 'refused: set GX3MCP_ALLOW_PLC_WRITE=1 to allow remote RUN/STOP'
    s = Slmp(host, port)
    (s.run if action == 'run' else s.stop)()
    return f'remote {action} sent'


def main():
    mcp.run()


if __name__ == '__main__':
    main()
