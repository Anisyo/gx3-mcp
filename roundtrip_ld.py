"""LD grid -> IL -> LD grid round trip on real projects."""
import collections, glob, os, sqlite3, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gx3mcp import ilcore
from gx3mcp.lddecode import ld_to_il
from gx3mcp.ildecode import Unsupported
from roundtrip_test import canon_ld
from gx3mcp.labels import Labels
for root in sys.argv[1:]:
    st = collections.Counter(); why = collections.Counter(); bad = []
    L = Labels(os.path.join(root, 'LabelData.db'))
    loc = L.tables('program-local')
    for f in sorted(glob.glob(os.path.join(root, '*_LDDB.db'))):
        for d, bt, rs in sqlite3.connect(f).execute('select data,blocktype,rowsize from LadderBlocks'):
            st['blocks'] += 1
            try: il = ld_to_il(d, L)
            except Unsupported as e: st['unsupported'] += 1; why[str(e)[:45]] += 1; continue
            except Exception as e: st['dec_err'] += 1; why['ERR '+type(e).__name__+' '+str(e)[:40]] += 1; bad.append(('DEC', d[:300], repr(e))); continue
            try: gl, gbt, grs = ilcore.to_ld(il, L, loc)
            except Exception as e: st['gen_err'] += 1; why['GEN '+str(e)[:50]] += 1; continue
            ok = gbt == bt and grs == rs and (canon_ld(gl) == canon_ld(d) if bt == 0 else True)
            st['ok' if ok else 'diff'] += 1
            if not ok: bad.append((il, d, gl, (bt, rs, gbt, grs)))
    print('==', os.path.basename(root), dict(st)); print('   not handled:', why.most_common(15))
    for b in bad[:int(os.environ.get('SHOW', 3))]:
        print('  IL ', b[0]); print('   ORIG', str(b[1])[:500]); print('   GEN ', str(b[2])[:500]); print('  ', b[3] if len(b)>3 else '')
