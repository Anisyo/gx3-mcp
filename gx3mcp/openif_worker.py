"""32-bit worker for GX Works3's own automation interface "OpenIF" (GXW3Call.dll, COM, in-process, x86).

Run with a 32-bit Python:  python openif_worker.py job.json   -> prints one JSON line with the results.
job = {"project": path, "ops": [{"op": "import", "xml": path} | {"op": "export", "xml": path}
                                | {"op": "rebuild"} | {"op": "save"} | {"op": "save_as", "path": p}],
       "timeout": 120, "ui": 2 (hidden; 0 = visible GX window)}
No third-party packages: plain ctypes on the COM vtable (comtypes cannot parse this type library).
"""
import ctypes
import json
import sys
from ctypes import POINTER, byref, c_long, c_ulong, c_ushort, c_void_p

if ctypes.sizeof(c_void_p) != 4:
    print(json.dumps({'ok': False, 'error': 'needs 32-bit Python (GXW3Call.dll is a 32-bit COM server)'}))
    sys.exit(2)

ole32 = ctypes.oledll.ole32
oleaut = ctypes.windll.oleaut32
oleaut.SysAllocString.restype = c_void_p
oleaut.SysAllocString.argtypes = [ctypes.c_wchar_p]


class GUID(ctypes.Structure):
    _fields_ = [('d1', c_ulong), ('d2', ctypes.c_ushort), ('d3', ctypes.c_ushort), ('d4', ctypes.c_ubyte * 8)]


def guid(s):
    g = GUID()
    ole32.CLSIDFromString(ctypes.c_wchar_p(s), byref(g))
    return g


CLSID = guid('{B8FB0F14-3102-4C45-BC50-DDD931402475}')   # GXW3CallProject
IID = guid('{E08D3C60-12E5-4F3C-9A79-315CFBFE3389}')     # IGXW3CallProject
CallID = ctypes.c_ubyte * 32
HR = ctypes.HRESULT
# vtable slots (IDispatch = 0..6)
INITIALIZE, OPEN, CLOSE, SAVE, SAVE_AS = 7, 10, 11, 13, 14
EXPORT_XML, IMPORT_XML, REBUILD, IS_COMPILED = 24, 26, 41, 38


def bstr(s):
    return c_void_p(oleaut.SysAllocString(s))


def rc_hex(v):
    return hex(v.value & 0xffffffff)


class Project:
    def __init__(self):
        ole32.CoInitialize(None)
        self.p = c_void_p()
        ole32.CoCreateInstance(byref(CLSID), None, 1 | 4, byref(IID), byref(self.p))
        self.vt = ctypes.cast(ctypes.cast(self.p, POINTER(c_void_p))[0], POINTER(c_void_p))
        self.cid = CallID()
        self.call(INITIALIZE, [c_void_p], None)

    def call(self, idx, argtypes, *args):
        return ctypes.WINFUNCTYPE(HR, c_void_p, *argtypes)(self.vt[idx])(self.p, *args)

    def open(self, path, timeout, ui, user='', password=''):
        ro, rc = c_long(), c_long()
        if user:      # projects with user authentication (safety CPU)
            self.call(32, [c_void_p, c_ushort, c_long, c_void_p, c_void_p, POINTER(CallID), POINTER(c_long), POINTER(c_long)],
                      bstr(path), timeout, ui, bstr(user), bstr(password), byref(self.cid), byref(ro), byref(rc))
            return rc
        self.call(OPEN, [c_void_p, c_ushort, c_long, POINTER(CallID), POINTER(c_long), POINTER(c_long)],
                  bstr(path), timeout, ui, byref(self.cid), byref(ro), byref(rc))
        return rc

    def close(self):
        rc = c_long()
        self.call(CLOSE, [POINTER(CallID), c_long, POINTER(c_long)], byref(self.cid), 1, byref(rc))
        return rc


PRODUCT_CLSID = '{8DA501E2-A5C2-48F5-9E18-B396FE88C5DC}'
VIEW_CLSID = '{9B637ECA-AD0C-44A8-A8DC-8D84AA631894}'
COMM_CLSID = '{59F35404-36D9-4291-92DE-1E8F5F540F13}'
DELETE_OBJ, RENAME_OBJ, EXPORT_OBJ, POU_NAMES, VERIFY = 27, 39, 25, 60, 67
LOCKED_POUS, UNLOCK_PW, ADD_PW, CHANGE_PLC, CREATE = 73, 74, 75, 33, 9
GLOBAL_LISTS, SDT_NAMES, EXPORT_LIB, BUILD = 58, 59, 62, 40


class ObjName(ctypes.Structure):
    _fields_ = [('name', ctypes.c_wchar * 257)]


class ProductInfo(ctypes.Structure):
    _fields_ = [('id', c_ulong), ('name', ctypes.c_wchar * 22)]


class UnitData(ctypes.Structure):
    _pack_ = 2
    _fields_ = [('series', c_ushort), ('code', c_ushort), ('excode', c_ushort), ('slots', c_ushort), ('kind', c_ushort),
                ('detail', c_ushort), ('io', c_ushort), ('name', ctypes.c_wchar * 100)]


class Com:
    """another OpenIF class (Product, View) on the same raw-vtable footing"""
    def __init__(self, clsid, iid_name):
        ole32.CoInitialize(None)
        self.p = c_void_p()
        iid = guid(IFACE_IIDS[iid_name])
        ole32.CoCreateInstance(byref(guid(clsid)), None, 1 | 4, byref(iid), byref(self.p))
        self.vt = ctypes.cast(ctypes.cast(self.p, POINTER(c_void_p))[0], POINTER(c_void_p))
        self.call(7, [c_void_p], None)

    def call(self, idx, argtypes, *args):
        return ctypes.WINFUNCTYPE(HR, c_void_p, *argtypes)(self.vt[idx])(self.p, *args)


IFACE_IIDS = {'IGXW3CallProduct': '{7AD9A457-0428-4B0D-9BB0-7DD3267821F6}',
              'IGXW3CallView': '{8BC7E5AD-7B5D-443D-8BD7-08A098327080}',
              'IGXW3CallCommunication': '{69F228F8-5EC3-4DC6-B870-63DC1A258AEE}'}


def names_out(ptr, n):
    arr = ctypes.cast(ptr, POINTER(ObjName))
    res = [arr[i].name for i in range(n)]
    if ptr:
        ole32.CoTaskMemFree(ptr)
    return res


def product(job):
    """series list, or PLC types of a series, (+ module list). The callee allocates the arrays."""
    pd = Com(PRODUCT_CLSID, 'IGXW3CallProduct')
    cid = CallID()
    out = {'ok': True}

    def lst(idx, pre, typ):
        n, ptr, rc = c_ulong(), c_void_p(), c_long()
        pd.call(idx, [POINTER(CallID)] + [a for a, _ in pre] + [c_ushort, POINTER(c_ulong), POINTER(c_void_p), POINTER(c_long)],
                byref(cid), *[v for _, v in pre], 60, byref(n), byref(ptr), byref(rc))
        arr = ctypes.cast(ptr, POINTER(typ))
        items = [arr[i] for i in range(n.value)] if ptr and not rc.value else []
        return rc, items

    if 'series' not in job:
        rc, it = lst(9, [], ProductInfo)
        out.update(rc=rc_hex(rc), series=[(x.id, x.name) for x in it])
    else:
        rc, it = lst(10, [(c_ulong, int(job['series']))], ProductInfo)
        out.update(rc=rc_hex(rc), types=[(x.id, x.name) for x in it])
        if job.get('plc_type'):
            rc, it = lst(11, [(c_ulong, int(job['plc_type']))], ProductInfo)
            out.update(lang_rc=rc_hex(rc), languages=[(x.id, x.name) for x in it])
    if job.get('units'):
        rc, it = lst(17, [], UnitData)
        out.update(units_rc=rc_hex(rc), units=[(x.series, x.code, x.excode, x.slots, x.kind, x.detail, x.io, x.name)
                                               for x in it])
    return out


def _op(pr, op, out):
    k = op['op']
    st = {'op': k}
    if k == 'import':
        n, rc = c_long(), c_long()
        pr.call(IMPORT_XML, [POINTER(CallID), c_void_p, c_long, c_long, c_void_p, POINTER(c_long), POINTER(c_long)],
                byref(pr.cid), bstr(op['xml']), int(op.get('flags', 1)), int(op.get('mode', 1)), bstr(op.get('log', '')),
                byref(n), byref(rc))
        st.update(rc=rc_hex(rc), import_errors=n.value)
    elif k == 'export':
        n, rc = c_long(), c_long()
        pr.call(EXPORT_XML, [POINTER(CallID), c_void_p, c_long, POINTER(c_long), POINTER(c_long)],
                byref(pr.cid), bstr(op['xml']), 1, byref(n), byref(rc))
        st.update(rc=rc_hex(rc), export_errors=n.value)
    elif k == 'rebuild':
        e, w, cw, rc = c_ulong(), c_ulong(), c_ulong(), c_long()
        # label assignment 2 (reassign all) checks every program, SFC included; 1 skips the check when
        # the project holds SFC (rc 0x1AA6, error count 0 even with errors)
        for la in ([int(op['la'])] if 'la' in op else (2, 1)):
            e, w, cw, rc = c_ulong(), c_ulong(), c_ulong(), c_long()
            pr.call(REBUILD, [POINTER(CallID), c_long, c_long, POINTER(c_ulong), POINTER(c_ulong), POINTER(c_ulong),
                              POINTER(c_long)], byref(pr.cid), la, 0, byref(e), byref(w), byref(cw), byref(rc))
            if (rc.value & 0xffffffff) != 0x1001:
                break
        b, rc2 = c_long(), c_long()
        pr.call(IS_COMPILED, [POINTER(CallID), POINTER(c_long), POINTER(c_long)], byref(pr.cid), byref(b), byref(rc2))
        st.update(rc=rc_hex(rc), errors=e.value, warnings=w.value, compiled=bool(b.value))
        if e.value or rc.value:
            out['ok'] = False
    elif k == 'save':
        rc = c_long()
        pr.call(SAVE, [POINTER(CallID), POINTER(c_long)], byref(pr.cid), byref(rc))
        st.update(rc=rc_hex(rc))
        out['ok'] &= rc.value == 0
    elif k == 'save_as':
        rc = c_long()
        pr.call(SAVE_AS, [POINTER(CallID), c_void_p, c_void_p, c_long, c_long, POINTER(c_long)],
                byref(pr.cid), bstr(op['path']), bstr(''), 0, 0, byref(rc))
        st.update(rc=rc_hex(rc))
        out['ok'] &= rc.value == 0
    elif k == 'pou_names':
        n, ptr, rc = c_ulong(), c_void_p(), c_long()
        pr.call(POU_NAMES, [POINTER(CallID), c_long, POINTER(c_ulong), POINTER(c_void_p), POINTER(c_long)],
                byref(pr.cid), int(op.get('type', 0)), byref(n), byref(ptr), byref(rc))
        st.update(rc=rc_hex(rc), names=names_out(ptr, n.value) if not rc.value else [])
    elif k in ('global_lists', 'sdt_names'):
        n, ptr, rc = c_ulong(), c_void_p(), c_long()
        pr.call(GLOBAL_LISTS if k == 'global_lists' else SDT_NAMES,
                [POINTER(CallID), POINTER(c_ulong), POINTER(c_void_p), POINTER(c_long)],
                byref(pr.cid), byref(n), byref(ptr), byref(rc))
        st.update(rc=rc_hex(rc), names=names_out(ptr, n.value) if not rc.value else [])
    elif k == 'delete':
        rc = c_long()
        pr.call(DELETE_OBJ, [POINTER(CallID), c_void_p, c_long, POINTER(c_long)],
                byref(pr.cid), bstr(op['name']), int(op['type']), byref(rc))
        st.update(rc=rc_hex(rc))
    elif k == 'rename':
        rc = c_long()
        pr.call(RENAME_OBJ, [POINTER(CallID), c_void_p, c_long, c_void_p, POINTER(c_long)],
                byref(pr.cid), bstr(op['name']), int(op['type']), bstr(op['new']), byref(rc))
        st.update(rc=rc_hex(rc))
    elif k == 'export_object':
        n, rc = c_long(), c_long()
        pr.call(EXPORT_OBJ, [POINTER(CallID), c_void_p, c_long, c_void_p, c_long, POINTER(c_long), POINTER(c_long)],
                byref(pr.cid), bstr(op['xml']), 1, bstr(op['name']), int(op['type']), byref(n), byref(rc))
        st.update(rc=rc_hex(rc), export_errors=n.value)
    elif k == 'locked_pous':
        n, ptr, rc = c_ulong(), c_void_p(), c_long()
        pr.call(LOCKED_POUS, [POINTER(CallID), c_long, POINTER(c_ulong), POINTER(c_void_p), POINTER(c_long)],
                byref(pr.cid), int(op.get('type', 0)), byref(n), byref(ptr), byref(rc))
        st.update(rc=rc_hex(rc), names=names_out(ptr, n.value) if not rc.value else [])
    elif k in ('add_password', 'unlock_password'):
        rc = c_long()
        if k == 'add_password':
            pr.call(ADD_PW, [POINTER(CallID), c_void_p, c_void_p, c_long, POINTER(c_long)],
                    byref(pr.cid), bstr(op['pou']), bstr(op['password']), int(op.get('options', 0)), byref(rc))
        else:
            pr.call(UNLOCK_PW, [POINTER(CallID), c_void_p, c_void_p, POINTER(c_long)],
                    byref(pr.cid), bstr(op['pou']), bstr(op['password']), byref(rc))
        st.update(rc=rc_hex(rc))
    elif k == 'verify':
        same, rc = c_long(), c_long()
        pr.call(VERIFY, [POINTER(CallID), c_void_p, c_void_p, c_void_p, c_void_p, POINTER(c_long), POINTER(c_long)],
                byref(pr.cid), bstr(op['other']), bstr(op['report']), bstr(op.get('src', 'A')),
                bstr(op.get('dst', 'B')), byref(same), byref(rc))
        st.update(rc=rc_hex(rc), identical=bool(same.value))
    elif k == 'change_plc':
        rc = c_long()
        pr.call(CHANGE_PLC, [POINTER(CallID), c_ulong, c_ulong, c_void_p, c_void_p, c_void_p, c_long, POINTER(c_long)],
                byref(pr.cid), int(op['series']), int(op['type']), bstr(''), bstr(''), bstr(op['path']), 1,
                byref(rc))
        st.update(rc=rc_hex(rc))
    elif k == 'export_library':
        rc = c_long()
        pr.call(EXPORT_LIB, [POINTER(CallID), c_void_p, c_long, POINTER(c_long)],
                byref(pr.cid), bstr(op['path']), 1, byref(rc))
        st.update(rc=rc_hex(rc))
    elif k == 'plc_type':
        t, se, rc = c_ulong(), c_ulong(), c_long()
        pr.call(20, [POINTER(CallID), POINTER(c_ulong), POINTER(c_ulong), POINTER(c_long)],
                byref(pr.cid), byref(t), byref(se), byref(rc))
        st.update(rc=rc_hex(rc), type=t.value, series=se.value)
    elif k == 'show':          # show / hide the GX Works3 window of this session
        vw = Com(VIEW_CLSID, 'IGXW3CallView')
        rc = c_long()
        vw.call(20, [POINTER(CallID), c_long, POINTER(c_long)], byref(pr.cid), int(op.get('show', 1)), byref(rc))
        st.update(rc=rc_hex(rc))
    elif k == 'show_pou':      # open a POU body editor (or its label list) in the visible window
        vw = Com(VIEW_CLSID, 'IGXW3CallView')
        rc = c_long()
        if op.get('labels'):
            vw.call(15, [POINTER(CallID), c_void_p, c_void_p, POINTER(c_long)], byref(pr.cid), bstr(op['name']),
                    bstr(''), byref(rc))
        else:
            vw.call(14, [POINTER(CallID), c_void_p, c_void_p, c_void_p, POINTER(c_long)], byref(pr.cid),
                    bstr(op['name']), bstr(''), bstr(op.get('at', '')), byref(rc))
        st.update(rc=rc_hex(rc), name=op['name'])
    elif k in ('sim_start', 'sim_stop'):
        vw = Com(VIEW_CLSID, 'IGXW3CallView')
        rc = c_long()
        if k == 'sim_start':
            vw.call(29, [POINTER(CallID), c_long, POINTER(c_long)], byref(pr.cid), int(op.get('mode', 0)), byref(rc))
        else:
            vw.call(30, [POINTER(CallID), POINTER(c_long)], byref(pr.cid), byref(rc))
        st.update(rc=rc_hex(rc))
    elif k == 'dev_read':
        cm = Com(COMM_CLSID, 'IGXW3CallCommunication')
        n = int(op.get('n', 1))
        buf, rc = (c_ushort * max(n, 1))(), c_long()
        addr = bstr(op['dev'])
        cm.call(23, [POINTER(CallID), POINTER(c_void_p), c_ulong, c_void_p, POINTER(c_long)],
                byref(pr.cid), byref(addr), n, buf, byref(rc))
        st.update(rc=rc_hex(rc), values=list(buf))
    elif k == 'plc_online':
        cm = Com(COMM_CLSID, 'IGXW3CallCommunication')
        on, sim, typ, rc = c_long(), c_long(), c_void_p(), c_long()
        cm.call(62, [POINTER(CallID), POINTER(c_long), POINTER(c_long), POINTER(c_void_p), POINTER(c_long)],
                byref(pr.cid), byref(on), byref(sim), byref(typ), byref(rc))
        st.update(rc=rc_hex(rc), online=on.value, simulation=sim.value,
                  type=ctypes.wstring_at(typ.value) if typ.value else '')
    elif k == 'dev_get' and not op.get('_single') and len((op.get('bits') or []) + (op.get('words') or [])) > 1:
        # one rejected device fails the whole batch: read one by one so the others still come back
        st.update(rc='0x0', bits={}, words={}, errors=[])
        for kind in ('bits', 'words'):
            for d in op.get(kind) or []:
                sub = run({'_pr': pr, 'ops': [{'op': 'dev_get', kind: [d], '_single': True}]})['steps'][0]
                if sub.get('rc') == '0x0':
                    st[kind][d] = sub[kind][d]
                else:
                    st['errors'].append(f"{d}: {sub.get('rc')}")
    elif k in ('dev_get', 'dev_set'):
        # bits / words / dwords: device lists; dev_set also takes values
        cm = Com(COMM_CLSID, 'IGXW3CallCommunication')
        bits, words, dwords = op.get('bits') or [], op.get('words') or [], op.get('dwords') or []
        sep = op.get('sep', '\0')   # a NUL-separated, double-NUL-terminated list
        ws = lambda l: ctypes.create_unicode_buffer(sep.join(l) + ('\0' if sep == '\0' else '')) if l else None
        bv = (c_ushort * max(len(bits), 1))(*(op.get('bit_values') or []))
        wv = (c_ushort * max(len(words), 1))(*[v & 0xffff for v in op.get('word_values') or []])
        dv = (c_ulong * max(len(dwords), 1))(*[v & 0xffffffff for v in op.get('dword_values') or []])
        qv = (ctypes.c_uint64 * 1)()
        rc0, rc, rc2 = c_long(), c_long(), c_long()
        read = k == 'dev_get'
        cm.call(85 if read else 88, [POINTER(CallID), POINTER(c_long)], byref(pr.cid), byref(rc0))
        pre = [c_long] if read else []
        args = [1] if read else []
        cm.call(86 if read else 89, [POINTER(CallID)] + pre + [c_ulong] * 4 + [c_void_p] * 8 + [POINTER(c_long)],
                byref(pr.cid), *args, len(bits), len(words), len(dwords), 0, ws(bits), ws(words), ws(dwords), None,
                bv, wv, dv, qv, byref(rc))
        cm.call(87 if read else 90, [POINTER(CallID), POINTER(c_long)], byref(pr.cid), byref(rc2))
        st.update(rc=rc_hex(rc), open_rc=rc_hex(rc0))
        if read:
            sgn = lambda v, b: v - (1 << b) if v >= 1 << (b - 1) else v
            st.update(bits=dict(zip(bits, list(bv)[:len(bits)])), words=dict(zip(words, [sgn(v, 16) for v in list(wv)[:len(words)]])),
                      dwords=dict(zip(dwords, [sgn(v, 32) for v in list(dv)[:len(dwords)]])))
    elif k == 'sleep':
        import time
        time.sleep(float(op.get('s', 1)))
    elif k == 'build':
        e, w, cw, rc = c_ulong(), c_ulong(), c_ulong(), c_long()
        pr.call(BUILD, [POINTER(CallID), POINTER(c_ulong), POINTER(c_ulong), POINTER(c_ulong), POINTER(c_long)],
                byref(pr.cid), byref(e), byref(w), byref(cw), byref(rc))
        st.update(rc=rc_hex(rc), errors=e.value, warnings=w.value)
        if e.value or rc.value:
            out['ok'] = False
    return st


def run(job):
    if job.get('product'):
        return product(job)
    out = {'ok': True, 'steps': []}
    if '_pr' in job:     # sub-ops on an already open project
        pr = job['_pr']
        for op in job['ops']:
            out['steps'].append(_op(pr, op, out))
        return out
    pr = Project()
    if 'create' in job:
        c = job['create']
        rc = c_long()
        if job.get('user'):
            pr.call(31, [c_void_p, c_void_p, c_long, c_ulong, c_ulong, c_ulong, c_ushort, c_long, c_void_p, c_void_p,
                         POINTER(CallID), POINTER(c_long)], bstr(job['project']), bstr(c.get('title', '')),
                    int(c.get('save_type', 1)), int(c['series']), int(c['type']), int(c.get('language', 0)),
                    int(job.get('timeout', 120)), int(job.get('ui', 2)), bstr(job['user']), bstr(job.get('password', '')),
                    byref(pr.cid), byref(rc))
        else:
            pr.call(CREATE, [c_void_p, c_void_p, c_long, c_ulong, c_ulong, c_ulong, c_ushort, c_long, POINTER(CallID),
                             POINTER(c_long)], bstr(job['project']), bstr(c.get('title', '')), int(c.get('save_type', 1)), int(c['series']),
                    int(c['type']), int(c.get('language', 0)), int(job.get('timeout', 120)), int(job.get('ui', 2)),
                    byref(pr.cid), byref(rc))
        out['steps'].append({'op': 'create', 'rc': rc_hex(rc)})
    else:
        rc = pr.open(job['project'], int(job.get('timeout', 120)), int(job.get('ui', 2)), job.get('user', ''),
                     job.get('password', ''))
        out['steps'].append({'op': 'open', 'rc': rc_hex(rc)})
    if rc.value:
        out['ok'] = False
        return out
    try:
        for op in job.get('ops', []):
            out['steps'].append(_op(pr, op, out))
    finally:
        out['steps'].append({'op': 'close', 'rc': rc_hex(pr.close())})
    return out


if __name__ == '__main__':
    try:
        res = run(json.load(open(sys.argv[1], encoding='utf-8')))
    except Exception as ex:  # report instead of a traceback on stdout
        res = {'ok': False, 'error': f'{type(ex).__name__}: {ex}'}
    if len(sys.argv) > 2:      # result file (the caller does not use a pipe: GX may outlive this process)
        with open(sys.argv[2], 'w', encoding='utf-8') as f:
            f.write(json.dumps(res))
    print(json.dumps(res))
