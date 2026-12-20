"""Compare every enabled release record with canonical S0. Only for a fresh build."""
import sys,hashlib,json
from pathlib import Path
root=Path(__file__).resolve().parents[1]
app=root/'runtime/app'
sys.path.insert(0,str(app))
from basira.releases import ReleaseStore
from basira.knowledge import connect_readonly
store=ReleaseStore(app/'data')
path=store.db_path(store.active_id())
def digest():
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
before=digest()
db=connect_readonly(path)
seen=set()
with (root/'canonical/S0/documents.jsonl').open(encoding='utf8') as f:
    for line in f:
        d=json.loads(line)
        i=d['document_id']
        assert i not in seen
        seen.add(i)
        row=db.execute('select * from documents where document_id=?',(i,)).fetchone()
        assert row and row['enabled']
        for field in ['text','title','reference','source_id','source_key','original_url','text_hash','content_hash','material_type','language']:
            assert d[field]==row[field],(i,field)
        assert json.loads(row['metadata'])==d['metadata']
        assert hashlib.sha256(row['text'].encode()).hexdigest()==row['text_hash']
assert len(seen)==db.execute('select count(*) from documents').fetchone()[0]==71837
db.close()
assert before==digest()
print(json.dumps(dict(checked=len(seen),mismatch=0,file_unchanged=True,sha256=before)))
