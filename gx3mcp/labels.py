"""LabelData.db: global/local labels, structures, FB instances (read; resolve names <-> _lid ids)."""
import re
import sqlite3

KIND = {5121: 'program-local', 5122: 'global', 5123: 'struct', 5124: 'other', 5125: 'FUN', 5126: 'FB'}
CLASS = {1: 'VAR_GLOBAL', 2: 'VAR_GLOBAL_CONSTANT', 3: 'VAR_GLOBAL_RETAIN', 4: 'VAR', 5: 'VAR_CONSTANT',
         6: 'VAR_RETAIN', 7: 'VAR_INPUT', 8: 'VAR_INPUT_RETAIN', 9: 'VAR_OUTPUT', 10: 'VAR_OUTPUT_RETAIN',
         11: 'VAR_IN_OUT', 12: 'VAR_PUBLIC', 13: 'VAR_PUBLIC_RETAIN'}
DTYPE = {1: 'BOOL', 2: 'WORD', 3: 'DWORD', 4: 'INT', 5: 'DINT', 6: 'REAL', 7: 'LREAL', 8: 'TIME', 9: 'STRING',
         10: 'WSTRING', 12: 'TIMER', 13: 'COUNTER', 14: 'LCOUNTER', 15: 'RETENTIVETIMER'}


class Labels:
    def __init__(self, path):
        c = sqlite3.connect(path)
        self.kind = {str(a): b for a, b in c.execute('select LabelID, LabelTypeID from LabelTbl')}
        cols = {}
        for lid, rid, col, sv, iv in c.execute('select LabelID, RowID, ColumnID, ColumnStrValue, ColumnIntValue '
                                                'from ColumnDataTbl where ColumnID in (1,2,3,5,7,9)'):
            cols.setdefault((str(lid), rid), {})[col] = (sv, iv)
        self.rel = {(str(a), b): str(r) for a, b, r in
                    c.execute('select LabelID, RowID, RelatedLabelID from RowRelationTbl')}
        try:   # RowNo = order shown in the label editor (and of the pins on an FB box)
            self.rowno = {(str(a), b): n for a, b, n in c.execute('select LabelID, RowID, RowNo from RowTbl')}
        except sqlite3.Error:
            self.rowno = {}
        self.arr = {}
        for lid, rid, no, cnt, start in c.execute('select LabelID, RowID, ArrayNo, ArrayCount, StartNo from ArrayInfoTbl'):
            self.arr.setdefault((str(lid), rid), []).append((no, start, start + cnt - 1))
        self.rows = {}
        for (lid, rid), d in cols.items():
            name = (d.get(2) or ('', 0))[0]
            cls = d.get(1, ('', 0))[1]
            ty = d.get(3, ('', 0))
            dtype = ty[0] if ty[1] == 99 else DTYPE.get(ty[1], str(ty[1]))
            for _, a, b in sorted(self.arr.get((lid, rid), [])):
                dtype = f'ARRAY[{a}..{b}] OF {dtype}'
            self.rows[(lid, rid)] = dict(name=name, cls=CLASS.get(cls, str(cls)), type=dtype,
                                         device=(d.get(7) or ('', 0))[0], init=(d.get(5) or ('', 0))[0],
                                         comment=(d.get(9) or ('', 0))[0], table=lid,
                                         kind=KIND.get(self.kind.get(lid), '?'))
        c.close()
        self.by_id = {f'_lid/{lid}/{rid}': r for (lid, rid), r in self.rows.items()}
        self.ids = {}
        for (lid, rid), r in self.rows.items():
            self.ids.setdefault((lid, r['name']), f'_lid/{lid}/{rid}')

    # ------------------------------------------------------------ reading
    def name(self, lid):
        r = self.by_id.get(lid)
        return r['name'] if r else lid

    def tables(self, kind=None):
        return sorted({lid for lid in self.kind if kind is None or KIND.get(self.kind[lid]) == kind})

    def listing(self, kind=None):
        out = []
        for (lid, rid), r in sorted(self.rows.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            if kind and r['kind'] != kind:
                continue
            if r['kind'] in ('struct', 'FB', 'FUN') and kind is None:
                continue
            out.append(r)
        return out

    def operand(self, node, fmt):
        """decode l / I / A operand trees (fmt = function for nested operands)"""
        k = node['_']
        if k in ('l', 'pl'):
            return self.name(node['id'])
        if k == 'I':
            return fmt(node['b']) + '.' + fmt(node['m'])
        if k == 'A':
            idx = [fmt(i) for i in node['i']]
            idx = [x[1:] if re.fullmatch(r'K-?\d+', x) else x for x in idx]
            return fmt(node['a']) + '[' + ','.join(idx) + ']'
        raise KeyError(k)

    # ------------------------------------------------------------ writing
    def _find(self, name, tables):
        for t in tables:
            if (t, name) in self.ids:
                return self.ids[(t, name)]
        return None

    def encode(self, em, text, local_tables=()):
        """'Name', 'Name.Member', 'Name[3]', 'Arr[K1].x' -> ladder operand tree"""
        parts = re.findall(r'[A-Za-z_\u0080-￿][\w\u0080-￿]*|\[[^\]]*\]', text)
        if not parts or ''.join(parts) != text.replace('.', ''):
            raise ValueError(f'bad device or label {text!r}')
        scope = list(local_tables) + self.tables('global')
        lid = self._find(parts[0], scope)
        if lid is None:
            raise ValueError(f'unknown label {parts[0]!r} (add it in GX Works3 first, or use a device)')
        tree = 'l{id=%s}' % em.t(lid)
        cur = lid
        for p in parts[1:]:
            _, tab, row = cur.split('/')
            if p.startswith('['):
                idx = []
                for x in p[1:-1].split(','):
                    x = x.strip()
                    if re.fullmatch(r'K?-?\d+', x):
                        x = x.lstrip('K')
                        idx.append('c{s=%s:v=%s:t=%s:si=s}' % (em.t('K_1'), x, em.t(x)))
                    else:
                        from .ilcore import dev
                        idx.append(dev(em, x))
                tree = 'A{a=%s:i=[%s]}' % (tree, ':'.join(idx))
                continue
            sub = self.rel.get((tab, int(row)))
            if sub is None:
                raise ValueError(f'{text!r}: {self.name(cur)} has no members')
            mid = self.ids.get((sub, p))
            if mid is None:
                raise ValueError(f'{text!r}: no member {p!r}')
            tag = 'pl' if KIND.get(self.kind.get(sub)) == 'struct' else 'l'
            tree = 'I{b=%s:m=%s{id=%s}}' % (tree, tag, em.t(mid))
            cur = mid
        return tree
