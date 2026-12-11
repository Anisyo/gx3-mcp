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

    def open(self, path, timeout, ui):
        ro, rc = c_long(), c_long()
        self.call(OPEN, [c_void_p, c_ushort, c_long, POINTER(CallID), POINTER(c_long), POINTER(c_long)],
                  bstr(path), timeout, ui, byref(self.cid), byref(ro), byref(rc))
        return rc

    def close(self):
        rc = c_long()
        self.call(CLOSE, [POINTER(CallID), c_long, POINTER(c_long)], byref(self.cid), 1, byref(rc))
        return rc


def run(job):
    out = {'ok': True, 'steps': []}
    pr = Project()
    rc = pr.open(job['project'], int(job.get('timeout', 120)), int(job.get('ui', 2)))
    out['steps'].append({'op': 'open', 'rc': rc_hex(rc)})
    if rc.value:
        out['ok'] = False
        return out
    try:
        for op in job.get('ops', []):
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
            out['steps'].append(st)
    finally:
        out['steps'].append({'op': 'close', 'rc': rc_hex(pr.close())})
    return out


if __name__ == '__main__':
    try:
        res = run(json.load(open(sys.argv[1], encoding='utf-8')))
    except Exception as ex:  # report instead of a traceback on stdout
        res = {'ok': False, 'error': f'{type(ex).__name__}: {ex}'}
    print(json.dumps(res))
