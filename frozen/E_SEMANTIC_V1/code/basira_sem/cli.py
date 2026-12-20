"""Experimental CLI (not part of the HTTP / MCP contract).

  python -I semctl.py build    --db K.db --model S1 --chunking C1 --out semantic_indexes [--shard-size 2048]
                                       [--batch-size 16] [--max-shards N] [--stop-after-seconds S]
  python -I semctl.py resume   (same arguments as build: re-verifies the plan and completed shards)
  python -I semctl.py validate --db K.db --index semantic_indexes/<index_id>
  python -I semctl.py search   --db K.db --index semantic_indexes/<index_id> --query "..." [--k 10]
                                       [--types quran_text hadith_text fatwa]
  python -I semctl.py update   --old-index semantic_indexes/<old> --db NEW.db --out semantic_indexes
Environment: HF_HOME = shared model cache (weights are never copied into experiment folders).
"""
import argparse
import json
import os
import sys


def _encoder(model_key, threads):
    from . import registry
    from .encoder import HFEncoder
    return HFEncoder(registry.model(model_key), threads=threads)


def main(argv=None):
    ap = argparse.ArgumentParser(prog='basira_sem')
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name in ('build', 'resume'):
        b = sub.add_parser(name)
        b.add_argument('--db', required=True)
        b.add_argument('--model', required=True)
        b.add_argument('--chunking', required=True)
        b.add_argument('--out', required=True)
        b.add_argument('--index-id')
        b.add_argument('--shard-size', type=int, default=2048)
        b.add_argument('--batch-size', type=int, default=16)
        b.add_argument('--threads', type=int, default=os.cpu_count())
        b.add_argument('--max-shards', type=int)
        b.add_argument('--stop-after-seconds', type=float)
    v = sub.add_parser('validate')
    v.add_argument('--db', required=True)
    v.add_argument('--index', required=True)
    s = sub.add_parser('search')
    s.add_argument('--db', required=True)
    s.add_argument('--index', required=True)
    s.add_argument('--query', required=True)
    s.add_argument('--k', type=int, default=10)
    s.add_argument('--types', nargs='*')
    s.add_argument('--threads', type=int, default=os.cpu_count())
    u = sub.add_parser('update')
    u.add_argument('--old-index', required=True)
    u.add_argument('--db', required=True)
    u.add_argument('--out', required=True)
    u.add_argument('--index-id')
    u.add_argument('--threads', type=int, default=os.cpu_count())
    a = ap.parse_args(argv)

    from . import kb, registry
    if a.cmd in ('build', 'resume'):
        from .builder import Builder
        enc = _encoder(a.model, a.threads)
        b = Builder(a.db, enc, registry.model(a.model), registry.chunking(a.chunking), a.out, index_id=a.index_id,
                    shard_size=a.shard_size, batch_size=a.batch_size,
                    log=lambda m: print(m, flush=True))
        if a.cmd == 'resume' and not (b.bdir / 'plan.json').exists():
            sys.exit(f'nothing to resume: {b.dir} has no build plan')
        r = b.run(max_shards=a.max_shards, stop_after_seconds=a.stop_after_seconds)
        print(json.dumps({k: r[k] for k in ('status', 'index_id')}))
        return 0 if r['status'] in ('complete', 'already_complete') else 3
    if a.cmd == 'validate':
        from .index import validate_index
        rep = validate_index(a.index, kb.open_ro(a.db))
        print(json.dumps(rep, indent=1))
        return 0 if rep['ok'] else 2
    if a.cmd == 'search':
        from .index import SemanticIndex
        man = json.load(open(os.path.join(a.index, 'index_manifest.json')))
        enc = _encoder(man['model']['key'], a.threads)
        idx = SemanticIndex(a.index, kb.open_ro(a.db), enc)
        r = idx.search(a.query, k=a.k, types=a.types)
        for i, x in enumerate(r['results'], 1):
            print(f"{i:2d}. {x['score']:.4f} {x['document_id']} | {x['reference']} | chunk {x['best_chunk_index'] + 1}/"
                  f"{x['n_chunks']}\n    {x['best_chunk_text'][:200]}")
        print(json.dumps({k: round(v, 2) if isinstance(v, float) else v for k, v in r['timings'].items()}))
        return 0
    if a.cmd == 'update':
        from .incremental import update_index
        man = json.load(open(os.path.join(a.old_index, 'index_manifest.json')))
        enc = _encoder(man['model']['key'], a.threads)
        rep = update_index(a.old_index, a.db, a.out, enc, index_id=a.index_id)
        print(json.dumps(rep['report'], indent=1))
        return 0


if __name__ == '__main__':
    sys.exit(main())
