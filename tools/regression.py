"""Run only the archived development queries with the packaged engines."""
from pathlib import Path
import sys,json
root=Path(__file__).resolve().parents[1]
app=root/'runtime/app'
sys.path.insert(0,str(app))
from basira.engine import Engine
from basira import contract
def rows(p):return [json.loads(x) for x in p.read_bytes().splitlines() if x]
qs={q['query_id']:q['query'] for q in rows(root/'sprint3/queries_dev.jsonl') if q['split']=='dev'}
assert len(qs)==56
engine=Engine(app/'data')
engine.preload('semantic')
for mode in ['semantic','lexical','hybrid']:
    for ver in [1,2]:
        name=f'E_{mode.upper()}_V{ver}'
        directory=root/'frozen'/name
        baseline=rows(directory/'raw'/f'{name}_dev_rankings.jsonl')
        assert len(baseline)==(56 if ver==1 else 336 if mode=='semantic' else 280)
        if ver==2:assert (directory/'code/filtered.py').read_bytes()==(app/'basira/filtered.py').read_bytes()
        diff=[]
        for item in baseline:
            query=qs[item['query_id']]
            if name=='E_SEMANTIC_V1':
                sem=engine.engines.semantic()
                ids=[x['document_id'] for x in sem.rank(sem.encode(query),20)]
                ok=ids==item['ranked_ids']
            else:
                args=dict(query=query,top_k=20,engine=mode,material_types=item['material_types'] if ver==2 else [])
                if name=='E_HYBRID_V1':del args['engine']
                r=contract.call_tool(engine,'search_knowledge',args,'internal')
                contract.check(r,contract.RETRIEVE_RESPONSE)
                ids=[x['document_id'] for x in r['results']]
                ok=ids==item['ranked_ids'] and r['engine']['engine_id']==name and not r['engine']['fallback']
                if ver==2:
                    ok=ok and r['ranking']['method']==item['method'] and r['engine']['route']==item['route'] and (r['reference'] or {}).get('status')==item['reference_status']
            if not ok:diff.append(item['query_id'])
        print(json.dumps(dict(engine=name,checked=len(baseline),different=diff)),flush=True)
        assert not diff
