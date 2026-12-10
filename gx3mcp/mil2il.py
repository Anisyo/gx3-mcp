import sqlite3,glob,re,sys,os
OCT={'X','Y'}; HEX={'W','B','SW','SB'}
def fmt_dev(t,n):
    if t in OCT: return f'{t}{n:X}'
    if t in HEX: return f'{t}{n:X}'
    return f'{t}{n}'
def decode(data):
    m=re.match(r'V1:(\d+):',data); n=int(m.group(1)); rest=data[m.end():]
    parts=rest.split(':'); lens=list(map(int,parts[:n])); s=':'.join(parts[n:])
    toks=[]
    for L in lens: toks.append(s[:L]); s=s[L+1:]
    return toks,s
class P:
    def __init__(s,txt,toks): s.t=txt; s.i=0; s.toks=iter(toks)
    def val(s):
        t=s.t
        if t[s.i]=='[':
            s.i+=1; L=[]
            while t[s.i]!=']':
                L.append(s.val())
                if t[s.i]==':': s.i+=1
            s.i+=1; return L
        if t[s.i]=='#': s.i+=1; return next(s.toks,'?')
        j=s.i
        while s.i<len(t) and t[s.i] not in '{}[]:': s.i+=1
        word=t[j:s.i]
        if s.i<len(t) and t[s.i]=='{':
            s.i+=1; d={'_':word}
            while t[s.i]!='}':
                k=s.i
                while t[s.i]!='=': s.i+=1
                key=t[k:s.i]; s.i+=1; d[key]=s.val()
                if t[s.i]==':': s.i+=1
            s.i+=1; return d
        return word
def arg(a):
    if isinstance(a,dict):
        k=a['_']
        if k=='d':
            try: return fmt_dev(a['s'],int(a['a']))
            except ValueError: return a['s']+'('+str(a['a'])+')'+('' if 'z' not in a else '')
        if k=='c':
            s=a['s']; v=a['v']
            if s=='Dots': return v
            if s.startswith('H'): return 'H'+format(int(v),'X') if v.lstrip('-').isdigit() else 'H'+v
            if s.startswith('K'): return 'K'+v
            if s.startswith('E'): return 'E'+v
            return f'"{v}"'
        if k=='M':  # bit of word
            b=a['b']; m=a['m']
            if isinstance(m,dict) and m['_']=='d': return fmt_dev(b['s'],int(b['a']))+'Z'+m['a']
            return fmt_dev(b['s'],int(b['a']))+'.'+format(int(arg(m)),'X')
        if k=='Z' or 'i' in a: pass
        return str(a)
    return str(a)
LT={'l':'LD','a':'AND','o':'OR'}
def render(body,toks):
    tree=P(body,toks).val()
    out=[]
    for mc in tree['el']:
        if mc['_']=='ma':
            return '// '+toks[0].strip()
        op=mc['op']; nm=op['op']; args=' '.join(arg(x) for x in mc.get('as',[]))
        if op['_']=='lct':
            lt=op.get('lt'); base=LT.get(lt,lt)
            if nm=='A': name=base
            elif nm=='B': name=base+'I'
            elif nm=='C': name=base+'P'
            elif nm=='D': name=base+'F'
            else: name=base+nm
            out.append(f'{name} {args}')
        else: out.append(f'{nm} {args}'.strip())
    return ' | '.join(out)
if __name__=='__main__':
    root=sys.argv[1]
    for f in sorted(glob.glob(os.path.join(root,'*_MilDB.db'))):
        c=sqlite3.connect(f); rows=c.execute('select data from MIL order by pos').fetchall()
        print(f'===== {os.path.basename(f)} rungs={len(rows)}')
        for (d,) in rows:
            toks,body=decode(d)
            try: print('   ',render(body,toks))
            except Exception as e: print('   !!',e,d[:200])
