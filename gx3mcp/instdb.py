"""Instruction signatures from the GX Works3 install (MlibDatabase.db), read-only.

sig(name) -> (mil_token, ld_token, ct, [vt...] in IL/display order)  or None
IL/display operand order = the order of the MIL footer code (#MOV2##@1##@2 -> args 1,2),
which is also the order GX Works3 shows them in the ladder editor.
"""
import functools
import os
import re
import sqlite3

GXW3_DIR = os.environ.get('GXW3_DIR', r'C:\Program Files (x86)\MELSOFT\GPPW3')
MLIB = os.path.join(GXW3_DIR, 'MlibDatabase.db')

# generic data type id -> ladder 'vt' code (verified ones marked V; others inferred from naming)
VT = {211: 'Abl',   # ANY_BOOL           V (OUT/SET)
      220: 'A16',   # ANY16              V (MOV)
      221: 'A16s',  # ANY16_S            V (INC, compare)
      222: 'A16u',  # ANY16_U
      223: 'A32',   # ANY32              (DMOV)
      224: 'A32s',  # ANY32_S
      225: 'A32u',  # ANY32_U
      207: 'Aea',   # ANY_ELEMENTARY     V (DECO)
      201: 'Aea',   # ANY
      217: 'Ar32',  # ANYREAL_32         V (LegnA12 notes)
      216: 'Ar64',  # ANYREAL_64
      246: 'Aba',   # ANYBIT_ARRAY       (LegnA12 notes)
      231: 'A16a', 232: 'A16sa', 233: 'A16ua', 234: 'A32a', 235: 'A32sa', 236: 'A32ua',
      241: 'Ar32a', 242: 'Ar64a', 205: 'Ass', 206: 'Aws', 301: 'A16s', 11: 'p', 212: 'A16s'}
VERIFIED_VT = {'Abl', 'A16', 'A16s', 'Aea', 'Ar32'}

# special cases proven against real projects
OVERRIDE = {
    'FF': ('FF', 'FF', 'p', ['Abl']),
    '+': ('AddOpe', '+', 'a', ['A16s', 'A16s', 'A16s']),
    'END': ('END', 'END', 'a', None), 'NEXT': ('NEXT', 'NEXT', 'a', None),
    'FEND': ('FEND', 'FEND', 'a', None), 'RET': ('RET', 'RET', 'a', None),
    'BREAK': ('BREAK', 'BREAK', 'a', None),
}


@functools.lru_cache(maxsize=None)
def _db():
    if not os.path.exists(MLIB):
        return None
    return sqlite3.connect(f'file:{MLIB}?mode=ro', uri=True, check_same_thread=False)


@functools.lru_cache(maxsize=None)
def _raw(name, argc=None):
    """operand data types of instruction `name`; with argc, the variant taking that many operands (EI / EI n)"""
    db = _db()
    if db is None:
        return None
    rows = db.execute('select i.Id, m.FooterMilCode from InstructionTable i join MilCodeTable m on m.InstructionId=i.Id '
                      'where i.InstructionName=? and i.PouKindId=2 order by i.Id', (name,)).fetchall()
    if not rows:
        return None
    variants = []
    for iid, footer in rows:
        # a no-operand instruction (EI, FEND, ...) carries one placeholder row ArgumentNo 0 / type 0
        args = {n: t for n, t in db.execute('select ArgumentNo, DataTypeId from ArgumentTable where InstructionId=?', (iid,))
                if (n, t) != (0, 0)}
        order = [int(x) for x in re.findall(r'#@N?(\d+)#', footer + '#')] or sorted(args)
        variants.append([args[k] for k in order if k in args])
    if argc is not None:
        for v in variants:
            if len(v) == argc:
                return v
    return variants[0]


CMPNAME = {'=': 'EQ', '<>': 'NE', '>': 'GT', '<': 'LT', '>=': 'GE', '<=': 'LE'}
NOMIL = set()   # display names whose MIL spelling is unknown -> those rungs are written LD-only


def mlib_name(op):
    """ladder display name -> MlibDatabase instruction name"""
    m = re.fullmatch(r'\$(MOV|\+)(P?)', op)
    if m:
        return ('STRINGMOV' if m.group(1) == 'MOV' else 'STRINGPLUS') + m.group(2)
    m = re.fullmatch(r'BKCMP(=|<>|>=|<=|>|<)(P?)', op)
    if m:
        return 'BKCMP_' + CMPNAME[m.group(1)] + m.group(2)
    m = re.fullmatch(r'(SP?)\.(\w+)', op)
    if m:
        return m.group(1) + '_' + m.group(2)
    return op


ARITH = {'+': 'AddOpe', '-': 'SubOpe', '*': 'MulOpe', '/': 'DivOpe'}   # Sub: inferred, others seen in MIL
PULSE_CT = {'PLS': 'p', 'PLF': 'f'}


@functools.lru_cache(maxsize=None)
def sig(op, argc=None):
    if op in OVERRIDE:
        return OVERRIDE[op]
    m = re.fullmatch(r'([DE]?)([-+*/])(P?)', op)
    if m:
        pre, sym, p = m.groups()
        base = {'': 'A16s', 'D': 'A32s', 'E': 'Ar32'}[pre]
        wide = {'': 'A32s', 'D': 'A64s', 'E': 'Ar32'}[pre]
        n = argc or 3
        vts = [base] * n
        if sym in '*/' and n == 3:
            vts[-1] = wide
        return (ARITH[sym], op, 'p' if p else 'a', vts)
    name = mlib_name(op)
    types = _raw(name, argc)
    if types is None:
        return None
    vts = [VT.get(t, 'Aea') for t in types] or None
    if name != op:
        NOMIL.add(op)
        pulse = op.endswith('P') and not op.endswith('.P')
        return (name, op, 'p' if pulse else 'a', vts)
    if op in PULSE_CT:
        return (op, op, PULSE_CT[op], vts)
    # pulse variants: MIL uses the base name with ct=p (proven for MOVP); LD keeps the P name
    if op.endswith('P') and len(op) > 1 and _raw(op[:-1]) is not None:
        return (op[:-1], op, 'p', vts)
    return (op, op, 'a', vts)


def exists(op):
    return sig(op) is not None


def unverified_vts(op):
    s = sig(op)
    return [] if not s or not s[3] else [v for v in s[3] if v not in VERIFIED_VT]


@functools.lru_cache(maxsize=None)
def _all_names():
    """every instruction / standard function / FB name (MlibDatabase + SlibDataBase)"""
    out = set()
    for f in (MLIB, os.path.join(GXW3_DIR, 'SlibDataBase.db')):
        if os.path.exists(f):
            db = sqlite3.connect(f'file:{f}?mode=ro', uri=True)
            out |= {n.upper() for (n,) in db.execute('select distinct InstructionName from InstructionTable') if n}
            db.close()
    return frozenset(out)


_DEV_HEX = re.compile(r'(X|Y|B|W|SB|SW|DX|DY|H)[0-9A-F]+', re.I)
_DEV_DEC = re.compile(r'(M|L|F|V|S|D|R|ZR|RD|T|ST|C|LC|LT|LST|SM|SD|Z|LZ|TS|TC|TN|CS|CC|CN|STS|STC|STN|LTS|LTC|LTN|'
                      r'LSTS|LSTC|LSTN|LCS|LCC|LCN|FX|FY|FD|K|E|P|I|J|N|BL|U)[0-9]+(\.[0-9A-F])?', re.I)


# IEC 61131-3 keywords (IL operators, ST, types, POU / SFC words) GX Works3 reserves as well
IEC_RESERVED = set("""LD LDN ST STN S R AND ANDN OR ORN XOR XORN NOT ADD SUB MUL DIV MOD GT GE EQ NE LE LT JMP JMPC JMPCN
CAL CALC CALCN RET RETC RETCN IF THEN ELSE ELSIF END_IF CASE OF END_CASE FOR TO BY DO END_FOR WHILE END_WHILE REPEAT
UNTIL END_REPEAT EXIT RETURN TRUE FALSE VAR VAR_INPUT VAR_OUTPUT VAR_IN_OUT VAR_GLOBAL VAR_EXTERNAL VAR_TEMP
VAR_CONSTANT VAR_RETAIN END_VAR CONSTANT RETAIN AT PROGRAM END_PROGRAM FUNCTION END_FUNCTION FUNCTION_BLOCK
END_FUNCTION_BLOCK TYPE END_TYPE STRUCT END_STRUCT ARRAY STEP END_STEP INITIAL_STEP TRANSITION END_TRANSITION ACTION
END_ACTION FROM CONFIGURATION RESOURCE TASK ON WITH BOOL BYTE WORD DWORD LWORD SINT INT DINT LINT USINT UINT UDINT
ULINT REAL LREAL TIME DATE TIME_OF_DAY TOD DATE_AND_TIME DT STRING WSTRING TIMER COUNTER LTIMER LCOUNTER
RETENTIVETIMER LRETENTIVETIMER POINTER ANY ANY_NUM ANY_INT ANY_REAL ANY_BIT""".split())


def bad_label(name):
    """why GX Works3 refuses `name` as a label (it parses as a device/constant or is an instruction/FB name), or ''"""
    if _DEV_HEX.fullmatch(name) or _DEV_DEC.fullmatch(name):
        return 'reads as a device or constant'
    if name.upper() in IEC_RESERVED:
        return 'is an IEC 61131-3 reserved word'
    if name.upper() in _all_names():
        return 'is an instruction / standard FB name'
    return ''
