"""Dump every localize_text MonoBehaviour from a language's bundles to JSON: {asset: [[id,str],...]}"""
import os, sys, json, UnityPy
root, lang, out = sys.argv[1:4]
res = {}
for f in sorted(os.listdir(root)):
    if not f.endswith('_'+lang): continue
    env = UnityPy.load(os.path.join(root,f))
    for obj in env.objects:
        if obj.type.name!='MonoBehaviour': continue
        t = obj.read_typetree()
        lists = [v for k,v in t.items() if isinstance(v,list) and v and isinstance(v[0],dict)]
        rows=[]
        for L in lists:
            for e in L:
                ks=list(e.keys()); rows.append([str(e.get(ks[0])), *[str(e.get(k)) for k in ks[1:]]])
        res[f+':'+t['m_Name']] = {'fields':[k for k,v in t.items() if isinstance(v,list)], 'rows':rows}
json.dump(res, open(out,'w',encoding='utf-8'), ensure_ascii=False, indent=0)
print(len(res), 'assets', sum(len(v['rows']) for v in res.values()), 'rows')
