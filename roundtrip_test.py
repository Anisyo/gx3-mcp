"""Round-trip check: every MIL rung of a real project -> IL -> regenerated MIL/LD == original."""
import collections, glob, os, sqlite3, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gx3mcp import ilcore
from gx3mcp.ildecode import mil_to_il, Unsupported
from gx3mcp.mil2il import decode, P

def canon_ld(d):
    toks, body = decode(d); t = P(body, toks).val()
    if t['_'] != 'cb': return repr(t)
    fg = t['fg']
    return (fg['dim'], frozenset((e['pos'], repr(e['s'])) for e in fg['es']), frozenset(v['pos'] for v in fg.get('vs', [])))

def run(root):
    st = collections.Counter(); why = collections.Counter(); bad = []
    for f in sorted(glob.glob(os.path.join(root, '*_MilDB.db'))):
        mil = sqlite3.connect(f).execute('select id,data from MIL').fetchall()
        ld = {r[0]: r[1:] for r in sqlite3.connect(f.replace('_MilDB', '_LDDB')).execute('select id,data,blocktype,rowsize from LadderBlocks')}
        for k, d in mil:
            st['rungs'] += 1
            try:
                il = mil_to_il(d)
            except Unsupported as e:
                st['undecodable'] += 1; why[str(e).split('{')[0][:40]] += 1; continue
            except Exception as e:
                st['decode_err'] += 1; why['ERR ' + type(e).__name__] += 1; continue
            try:
                g = ilcore.to_mil(il); gl, bt, rs = ilcore.to_ld(il)
            except Exception as e:
                st['gen_err'] += 1; why['GEN ' + str(e)[:50]] += 1; continue
            st['mil_ok' if g == d else 'mil_diff'] += 1
            if g != d and len(bad) < 8: bad.append(('MIL', il, d, g))
            if k in ld:
                o = ld[k]
                try: same = canon_ld(gl) == canon_ld(o[0]) and bt == o[1] and rs == o[2]
                except Exception: same = False
                st['ld_ok' if same else 'ld_diff'] += 1
                if not same and len(bad) < 16: bad.append(('LD', il, o, (gl, bt, rs)))
    return st, why, bad

if __name__ == '__main__':
    for root in sys.argv[1:]:
        st, why, bad = run(root)
        print('==', root, dict(st)); print('   not handled:', why.most_common(12))
        for b in bad[:int(os.environ.get('SHOW', 4))]:
            print(' ', b[0], b[1]); print('     ORIG', str(b[2])[:400]); print('     GEN ', str(b[3])[:400])
