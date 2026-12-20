"""Core checks with no data downloads. Run with CPython 3.13."""
import sys,sqlite3,hashlib,json,unittest
from pathlib import Path
root=Path(__file__).resolve().parents[1]
app=root/'runtime/app'
sys.path[:0]=[str(app),str(app/'tests')]
from basira import contract
from basira.engines import DEFAULT_MODE
from basira.search import normalize
from test_sprint8_engines import TestFrozenWiring

class Core(unittest.TestCase):
    def test_profile(self):
        self.assertEqual(DEFAULT_MODE,'lexical')
        self.assertEqual(contract.search_input_schema()['properties']['engine']['default'],'lexical')
        self.assertNotIn('torch',sys.modules)
    def test_sqlite(self):
        db=sqlite3.connect(':memory:')
        db.execute('create virtual table test using fts5(body)')
        db.execute("insert into test values ('بصيرة')")
        self.assertEqual(db.execute("select count(*) from test where test match 'بصيرة'").fetchone()[0],1)
        db.close()
    def test_normalize(self):
        self.assertEqual(normalize('إِحْسَان'),normalize('احسان'))
    def test_all_versions(self):
        for d in (root/'frozen').glob('E_*'):
            for line in (d/'SHA256SUMS').read_text().splitlines():
                digest,name=line.split(maxsplit=1)
                self.assertEqual(hashlib.sha256((d/name).read_bytes()).hexdigest(),digest)
    def test_schema(self):
        self.assertEqual(json.loads((app/'docs/openapi.json').read_bytes()),json.loads(json.dumps(contract.openapi(['fatwa','hadith_text','quran_text']))))
if __name__=='__main__':unittest.main(verbosity=2)
