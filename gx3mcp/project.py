"""GX Works3 .gx3 project: open (unzip to temp), find POUs, edit SQLite parts, save (re-zip, backup, lock check)."""
import glob
import os
import re
import shutil
import sqlite3
import struct
import tempfile
import time
import zipfile

from . import ilcore
from .ildecode import Unsupported
from .labels import Labels
from .lddecode import ld_to_il

LANG = {'_LDDB.db': 'Ladder', '_STDB.db': 'ST', '_FBDDB.db': 'FBD/LD', '_SFCDB.db': 'SFC'}


class ProjectError(Exception):
    pass


def _u16_strings(b):
    return [m.decode('utf-16le') for m in re.findall(rb'(?:[A-Za-z0-9_][\x00]){2,}', b)]


class Project:
    def __init__(self, path):
        if not path.lower().endswith('.gx3') or not os.path.isfile(path):
            raise ProjectError(f'not a .gx3 file: {path}')
        self.path = path
        self.zip = zipfile.ZipFile(path)
        self.infos = self.zip.infolist()
        self.dir = tempfile.mkdtemp(prefix='gx3mcp_')
        self.zip.extractall(self.dir)
        self.zip.close()
        self.changed = set()
        self._labels = None
        self._pous = None

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def f(self, name):
        return os.path.join(self.dir, name)

    def add_file(self, name, src=None):
        """add a new file to the archive (copied from src, a file name in the project, or empty)"""
        if any(i.filename == name for i in self.infos):
            raise ProjectError(f'{name} already exists')
        if src:
            shutil.copy(self.f(src), self.f(name))
        else:
            open(self.f(name), 'wb').close()
        zi = zipfile.ZipInfo(name, time.localtime()[:6])
        zi.compress_type = zipfile.ZIP_DEFLATED
        self.infos.append(zi)
        self.changed.add(name)

    def db(self, name, write=False):
        if write:
            self.changed.add(name)
        return sqlite3.connect(self.f(name))

    # ---------------------------------------------------------------- info
    def cpu(self):
        try:
            x = open(self.f('Config.xml'), encoding='utf-8-sig').read()
            return re.search(r'Unit="([^"]*)"', x).group(1)
        except Exception:
            return '?'

    @property
    def labels(self):
        if self._labels is None and os.path.exists(self.f('LabelData.db')):
            self._labels = Labels(self.f('LabelData.db'))
        return self._labels

    def bodies(self):
        """hash16 -> language for every POU body in the archive"""
        out = {}
        for n in os.listdir(self.dir):
            for suf, lang in LANG.items():
                if n.endswith(suf):
                    out[n[:-len(suf)]] = (lang, n)
            m = re.fullmatch(r'([0-9a-f]{16})_(\w+DB)\.db', n)
            if m and m.group(1) not in out and m.group(2) not in ('MilDB', 'DC', 'DM'):
                out[m.group(1)] = (m.group(2), n)
        return out

    def pous(self):
        """[{name, program_file, hash, lang, db}] using ConvertData (names) + StepInfo (id -> body hash)"""
        if self._pous is not None:
            return self._pous
        bodies = self.bodies()
        id2hash = {}
        for f in glob.glob(self.f('*_StepInfo.db')):
            pid = os.path.basename(f).split('_')[0]
            try:
                rows = sqlite3.connect(f).execute('select BlockID, BodyID from T_Block').fetchall()
            except sqlite3.Error:
                continue
            for _, body in rows:
                if body:
                    id2hash[pid] = '%016x' % (body & 0xFFFFFFFFFFFFFFFF)
                    break
        res, seen = [], set()
        for d in sorted(glob.glob(self.f('ConvertData/*/PouLinkOrder.info'))):
            ids = [x.strip() for x in open(d, encoding='utf-8', errors='ignore') if x.strip()]
            qpg = os.path.join(os.path.dirname(d), 'Program.qpg')
            names = []
            if os.path.exists(qpg):
                raw = open(qpg, 'rb').read()[100:]
                names = [s for s in _u16_strings(raw) if re.fullmatch(r'[A-Za-z_฀-๿][\w฀-๿]*', s)]
            fb = b'#FT_FB_#' in open(qpg, 'rb').read()[:400] if os.path.exists(qpg) else False
            for i, pid in enumerate(ids):
                h = id2hash.get(pid)
                if h is None or h not in bodies:
                    continue
                seen.add(h)
                res.append(dict(name=names[i] if i < len(names) else f'POU_{h}', hash=h, lang=bodies[h][0],
                                db=bodies[h][1], kind='FB' if fb else 'program',
                                file=os.path.basename(os.path.dirname(d))))
        for h, (lang, db) in sorted(bodies.items()):
            if h not in seen:
                res.append(dict(name=f'?{h}', hash=h, lang=lang, db=db, kind='unknown (not converted)', file=''))
        self._pous = res
        return res

    def pou(self, name):
        for p in self.pous():
            if name in (p['name'], p['hash'], '?' + p['hash']):
                return p
        raise ProjectError(f'POU {name!r} not found. Known: ' + ', '.join(p['name'] for p in self.pous()))

    def table_with(self, names, kind=5121):
        """label table (program-local by default) whose labels are exactly `names`"""
        L = self.labels
        want = set(names)
        for t in L.tables():
            if L.kind.get(t) == kind and {r['name'] for (lid, _), r in L.rows.items() if lid == t} - {'EN', 'ENO'} == want:
                return (t,)
        return ()

    def local_tables(self, pou):
        """label tables that the POU body references as base labels (its own locals)"""
        L = self.labels
        if not L:
            return ()
        p = pou if isinstance(pou, dict) else self.pou(pou)
        if p['lang'] != 'Ladder':
            return ()
        ids = set()
        c = sqlite3.connect(self.f(p['db']))
        for (d,) in c.execute('select data from LadderBlocks'):
            ids.update(re.findall(r'_lid/(\d+)/', d))
        c.close()
        found = tuple(t for t in ids if L.kind.get(t) in (5121, 5126))
        if found:
            return found
        # empty body (e.g. FB just made by gx3_add_objects): an FB's own label table is the table that
        # instance labels of this FB type point to (RowRelationTbl)
        for key, r in L.rows.items():
            t = L.rel.get(key)
            if r['type'] == p['name'] and t and L.kind.get(t) == 5126:
                return (t,)
        # program whose body does not use a local label yet: the one program-local table that no other
        # ladder body uses
        if p.get('kind') == 'program':
            used = set()
            for q in self.pous():
                if q is not p and q['lang'] == 'Ladder':
                    c = sqlite3.connect(self.f(q['db']))
                    for (d,) in c.execute('select data from LadderBlocks'):
                        used.update(re.findall(r'_lid/(\d+)/', d))
                    c.close()
            free = [t for t in L.tables() if L.kind.get(t) == 5121 and t not in used]
            if len(free) == 1:
                return tuple(free)
        return ()

    # ---------------------------------------------------------------- ladder
    def ld_rungs(self, pou):
        p = self.pou(pou)
        if p['lang'] != 'Ladder':
            raise ProjectError(f"{p['name']} is {p['lang']}, not ladder")
        c = sqlite3.connect(self.f(p['db']))
        rows = c.execute('select id, pos, blocktype, data, rowsize from LadderBlocks order by pos').fetchall()
        try:
            ist = dict(c.execute('select id, data from IstBlocks'))
        except sqlite3.Error:
            ist = {}
        c.close()
        out = []
        for rid, pos, bt, data, rs in rows:
            try:
                il = ld_to_il(data, self.labels, ist)
            except Unsupported as e:
                il = [f'#UNSUPPORTED {e}']
            except Exception as e:
                il = [f'#ERROR {type(e).__name__}: {e}']
            out.append(dict(id=rid, pos=pos, blocktype=bt, il=il))
        return out

    def ld_write(self, pou, rungs, mode='append', at=None, count=None, local_names=None, local_kind=5121):
        """rungs: list of IL lists. mode: replace (whole POU) | append (before END) | insert (before rung #at)
        | overwrite (rungs at..at+count-1 replaced)"""
        p = self.pou(pou)
        if p['lang'] != 'Ladder':
            raise ProjectError(f"{p['name']} is {p['lang']}, not ladder")
        loc = (self.table_with(local_names, local_kind) if local_names else ()) or self.local_tables(p)
        enc = []
        mil_ok = True
        ist_new = []
        for il in rungs:
            if il == ['END']:
                continue
            data, bt, rs = ilcore.to_ld(il, self.labels, loc, ist_new)
            if ist_new:     # GX Works3 keeps inline ST state in the encrypted _Project.txc: import instead
                raise ProjectError('INLINE_ST rungs can only be written with gx3_add_objects')
            try:
                mil = ilcore.to_mil(il, self.labels, loc)
            except ilcore.NoMil:
                mil, mil_ok = None, False
            enc.append((data, bt, rs, mil))
        ldn, miln = p['db'], p['db'].replace('_LDDB.db', '_MilDB.db')
        ld, mi = self.db(ldn, True), self.db(miln, True)
        rows = ld.execute('select id, pos, blocktype from LadderBlocks order by pos').fetchall()
        body = [r for r in rows if r[2] != 5]
        end = [r for r in rows if r[2] == 5]
        end_pos = end[0][1] if end else 1000000.0
        if mode == 'replace':
            for r in body:
                _drop_ist(ld, r[0])
                ld.execute('delete from LadderBlocks where id=?', (r[0],))
                mi.execute('delete from MIL where id=?', (r[0],))
            lo, hi = 0.0, end_pos
        elif mode == 'append':
            lo, hi = (body[-1][1] if body else 0.0), end_pos
        elif mode in ('insert', 'overwrite'):
            if at is None or not 0 <= at <= len(body):
                raise ProjectError(f'at must be 0..{len(body)} (rung index, 0-based)')
            if mode == 'overwrite':
                n = count if count is not None else len(enc)
                for r in body[at:at + n]:
                    _drop_ist(ld, r[0])
                    ld.execute('delete from LadderBlocks where id=?', (r[0],))
                    mi.execute('delete from MIL where id=?', (r[0],))
                rest = body[:at] + body[at + n:]
                body = rest
            lo = body[at - 1][1] if at > 0 else 0.0
            hi = body[at][1] if at < len(body) else end_pos
        else:
            raise ProjectError('mode: replace | append | insert | overwrite')
        step = (hi - lo) / (len(enc) + 1)
        if step <= 1e-9:
            raise ProjectError('no room between rung positions; use mode=replace')
        has_mil = mi.execute('select count(*) from MIL').fetchone()[0] > 0 or mode == 'replace'
        for i, (data, bt, rs, mil) in enumerate(enc):
            rid, pos = ilcore.new_id(), lo + step * (i + 1)
            ld.execute('insert into LadderBlocks(id,pos,blocktype,data,rowsize,translated,ConvTarget) '
                       'values(?,?,?,?,?,1,0)', (rid, pos, bt, data, rs))
            if mil_ok and has_mil and mil is not None:
                mi.execute('insert into MIL(id,pos,data,ConvTarget) values(?,?,?,0)', (rid, pos, mil))
        note = ''
        if not mil_ok or not has_mil:
            # GX Works3 accepts LD-only bodies (MIL empty) and rebuilds MIL on conversion
            keep = [r[0] for r in ld.execute('select id from LadderBlocks where blocktype=5')]
            mi.execute('delete from MIL where id not in (%s)' % ','.join('?' * len(keep)), keep)
            note = ' (MIL cleared for this POU; GX Works3 regenerates it on Rebuild All)'
        ld.execute('delete from DeletedBlockTable')
        for c in (ld, mi):
            c.commit()
            c.close()
        return len(enc), note

    def ld_delete(self, pou, start, count=1):
        p = self.pou(pou)
        ldn, miln = p['db'], p['db'].replace('_LDDB.db', '_MilDB.db')
        ld, mi = self.db(ldn, True), self.db(miln, True)
        body = [r for r in ld.execute('select id, pos, blocktype from LadderBlocks order by pos') if r[2] != 5]
        gone = body[start:start + count]
        for r in gone:
            _drop_ist(ld, r[0])
            ld.execute('delete from LadderBlocks where id=?', (r[0],))
            mi.execute('delete from MIL where id=?', (r[0],))
        for c in (ld, mi):
            c.commit()
            c.close()
        return len(gone)

    # ---------------------------------------------------------------- ST
    def st_text(self, pou):
        p = self.pou(pou)
        if p['lang'] != 'ST':
            raise ProjectError(f"{p['name']} is {p['lang']}, not ST")
        c = sqlite3.connect(self.f(p['db']))
        tabs = [r[0] for r in c.execute("select name from sqlite_master where type='table'")]
        if 'StBlocks' not in tabs:
            raise ProjectError(f'unknown ST layout: {tabs}')
        rows = c.execute('select id, data from StBlocks order by pos').fetchall()
        c.close()
        return rows

    def st_write(self, pou, text, old=None):
        p = self.pou(pou)
        rows = self.st_text(pou)
        c = self.db(p['db'], True)
        if old is None:
            if len(rows) != 1:
                raise ProjectError(f'{len(rows)} ST blocks; use old=... to edit one place')
            c.execute('update StBlocks set data=? where id=?', (text.replace('\r\n', '\n').replace('\n', '\r\n'), rows[0][0]))
        else:
            o = old.replace('\r\n', '\n')
            hits = [(i, d.replace('\r\n', '\n')) for i, d in rows if o in d.replace('\r\n', '\n')]
            n = sum(d.count(o) for _, d in hits)
            if n != 1:
                raise ProjectError(f'old text found {n} times; it must be unique')
            i, d = hits[0]
            c.execute('update StBlocks set data=? where id=?', (d.replace(o, text.replace('\r\n', '\n')).replace('\n', '\r\n'), i))
        mil = p['db'].replace('_STDB.db', '_MilDB.db')
        if os.path.exists(self.f(mil)):
            m = self.db(mil, True)
            m.execute('delete from MIL')
            m.commit()
            m.close()
        c.commit()
        c.close()

    # ---------------------------------------------------------------- save
    def save(self, out=None):
        out = out or self.path
        if not out.lower().endswith('.gx3'):
            raise ProjectError('output must end with .gx3')
        for n in [x for x in self.changed if x.endswith('.db')]:
            c = sqlite3.connect(self.f(n))
            ok = c.execute('pragma integrity_check').fetchone()[0]
            c.close()
            if ok != 'ok':
                raise ProjectError(f'{n} failed integrity check; nothing saved')
        tmp = out + '.tmp'
        with zipfile.ZipFile(tmp, 'w') as z:
            for info in self.infos:
                if info.is_dir():
                    z.writestr(info, b'')
                    continue
                z.writestr(info, open(self.f(info.filename), 'rb').read(), compress_type=info.compress_type)
        with zipfile.ZipFile(tmp) as z:
            if z.testzip() is not None:
                os.remove(tmp)
                raise ProjectError('zip check failed; nothing saved')
        backup = ''
        if os.path.exists(out):
            backup = out[:-4] + time.strftime('.%Y%m%d-%H%M%S') + '.bak.gx3'
            try:
                shutil.copy2(out, backup)
            except PermissionError:
                os.remove(tmp)
                raise ProjectError(f'{out} is locked (open in GX Works3?). Close it or save to another path.')
        try:
            os.replace(tmp, out)
        except PermissionError:
            os.remove(tmp)
            if backup:
                os.remove(backup)
            raise ProjectError(f'{out} is locked (open in GX Works3?). Close it or save to another path.')
        self.changed.clear()
        return out, backup


def _drop_ist(ld, rung_id):
    """delete the inline ST texts used by a ladder rung that is being removed"""
    from .lddecode import ist_id
    row = ld.execute('select data from LadderBlocks where id=?', (rung_id,)).fetchone()
    if row:
        for tok in re.findall(r'\.I\+ST[0-9a-f]{32}', row[0]):
            ld.execute('delete from IstBlocks where id=?', (ist_id(tok),))
