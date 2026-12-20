"""Reproduce a frozen V2 engine's dev rankings through the product (Sprint 8 closeout).

  HF_HOME=<hf> BASIRA_INDEX_ROOTS=<P01>/sprint5/semantic_indexes <venv>/bin/python -I -B reproduce.py \
      --product <P01>/sprint8/basira --data <data dir with the active full release> [--write]

The folder this file sits in is the frozen engine folder (E_LEXICAL_V2, E_HYBRID_V2 or E_SEMANTIC_V2). Every record
of raw/<ENGINE>_dev_rankings.jsonl is one dev query (development split only; the test split is never read) with one
material-type setting. The request goes through contract.call_tool, the path HTTP, MCP and CLI use. The returned
engine_id, method, reference status and ranked ids (top 20) must equal the record. --write regenerates the file
(used once, at freeze time). Exit 0 = all identical.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE_ID = HERE.name
MODE = {'E_LEXICAL_V2': 'lexical', 'E_HYBRID_V2': 'hybrid', 'E_SEMANTIC_V2': 'semantic'}[ENGINE_ID]
FILTERS = [['quran_text'], ['hadith_text'], ['fatwa'], ['hadith_text', 'quran_text'], ['fatwa', 'hadith_text']]
SETTINGS = ([[]] if MODE == 'semantic' else []) + FILTERS     # V2 lexical / hybrid are used only with a filter
RAW = HERE / 'raw' / f'{ENGINE_ID}_dev_rankings.jsonl'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--product', required=True)
    ap.add_argument('--data', required=True)
    ap.add_argument('--write', action='store_true')
    a = ap.parse_args()
    sys.path.insert(0, str(Path(a.product).resolve()))
    from basira import contract
    from basira.engine import Engine
    code = Path(a.product) / 'basira' / 'filtered.py'
    frozen_code = HERE / 'code' / 'filtered.py'
    same_code = hashlib.sha256(code.read_bytes()).digest() == hashlib.sha256(frozen_code.read_bytes()).digest()
    dev = HERE.parents[1] / 'sprint3' / 'queries_dev.jsonl'
    queries = [json.loads(x) for x in dev.read_text(encoding='utf-8').splitlines() if x.strip()]
    assert len(queries) == 56 and all(q['split'] == 'dev' for q in queries)
    eng = Engine(a.data)
    rows = []
    for q in queries:
        for types in SETTINGS:
            r = contract.call_tool(eng, 'search_knowledge', {'query': q['query'], 'top_k': 20, 'engine': MODE,
                                                             'material_types': types}, 'internal')
            contract.check(r, contract.RETRIEVE_RESPONSE)
            rows.append({'query_id': q['query_id'], 'material_types': types, 'engine_id': r['engine']['engine_id'],
                         'method': r['ranking']['method'], 'route': r['engine']['route'],
                         'reference_status': (r['reference'] or {}).get('status'),
                         'ranked_ids': [x['document_id'] for x in r['results']]})
    if a.write:
        RAW.parent.mkdir(exist_ok=True)
        RAW.write_text(''.join(json.dumps(x, ensure_ascii=False) + '\n' for x in rows), encoding='utf-8')
        print(json.dumps({'written': str(RAW), 'records': len(rows)}))
        return
    want = [json.loads(x) for x in RAW.read_text(encoding='utf-8').splitlines() if x.strip()]
    diff = [w['query_id'] + ':' + '+'.join(w['material_types']) for w, g in zip(want, rows) if w != g]
    ok = len(want) == len(rows) and not diff and same_code
    print(json.dumps({'engine': ENGINE_ID, 'records': len(rows), 'identical': len(rows) - len(diff), 'different': diff,
                      'product_filtered_py_equals_frozen': same_code, 'ok': ok}))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
