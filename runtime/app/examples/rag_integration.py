"""Example: using Basira as the retrieval step of an external RAG application (no LLM is called here).

The application owns its own model. Basira only returns verbatim source texts with ids, references, sources,
metadata and hadith grades, plus a receipt. The pattern:

  1. retrieve with an explicit engine (and check that engine.used is the one you asked for);
  2. build the context block from the returned fields only (never edit `text`; keep reference, source, grades);
  3. call validate_evidence with the ids you are about to cite, immediately before using them;
  4. on `engine_unavailable`, decide yourself (show an error, or ask the user to switch engine): Basira never
     switches engine for you.

  python examples/rag_integration.py "حكم صيام يوم عرفة" hybrid
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from client import BasiraClient, BasiraError   # noqa: E402

GRADE_NONE = 'no grade recorded'


def context_block(result):
    """Plain-text context for an external model. Every line comes from a response field."""
    blocks = []
    for item in result['results']:
        head = f"[{item['rank']}] {item['material_type']} | {item['reference']} | {item['source_name']} | id={item['document_id']}"
        lines = [head]
        if item['material_type'] == 'hadith_text':
            grades = item['grades'] or []
            lines.append('grades: ' + ('; '.join(f"{g.get('original_grade') or g.get('grade') or g.get('upstream_category')}"
                                                 f" ({g.get('scholar') or g['entry_method']})" for g in grades)
                                       if grades else GRADE_NONE))
        lines.append('review: ' + item['review_status'])
        lines.append(item['text'])
        blocks.append('\n'.join(lines))
    return '\n\n'.join(blocks)


def main(query, engine='lexical'):
    client = BasiraClient()
    try:
        result = client.search(query, engine=engine, top_k=5)
    except BasiraError as e:
        if e.body.get('error') == 'engine_unavailable':
            print(f"engine {e.body['engine']} unavailable: {e.body['reason']} (retryable={e.body.get('retryable')})")
            return 3
        raise
    assert result['engine']['used'] == engine and not result['engine']['fallback']
    if not result['results']:
        print('no evidence; status', result['status'], 'reference', result['reference'])
        return 0
    check = client.validate(result)               # right before use
    if not check['allowed']:
        print('evidence changed or expired, search again:', check['reason'])
        return 4
    print(json.dumps(result['engine'], ensure_ascii=False))
    print(result['answer_policy'])
    print(context_block(result))
    return 0


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main(*sys.argv[1:3]))
