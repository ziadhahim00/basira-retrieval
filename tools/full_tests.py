"""Regression suite with Full dependencies. Historic omitted-engine assertions require the Core default."""
import subprocess,sys,os,tempfile
from pathlib import Path
root=Path(__file__).resolve().parents[1]
app=root/'runtime/app'
assert (root/'e0/basira_kb/core.py').is_file(), 'install with --verification'
assert (app/'data/ACTIVE.json').is_file()
with tempfile.TemporaryDirectory(dir=root) as tmp:
    env=dict(os.environ,BASIRA_PROFILE='core',BASIRA_P01=str(root),BASIRA_E0_ROOT=str(root/'e0'),BASIRA_DATA=str(app/'data'),BASIRA_REAL_DATA=str(app/'data'),BASIRA_INDEX_ROOTS=str(root/'sprint5/semantic_indexes'),HF_HOME=str(root/'hf_home'),TMP=tmp,TEMP=tmp)
    result=subprocess.run([sys.executable,'-I','-B','-X','utf8','tests/run_tests.py'],cwd=app,env=env,capture_output=True,encoding='utf8')
    log=result.stdout+result.stderr
    print(log)
    if result.returncode or 'Ran 104 tests' not in log or not log.rstrip().endswith('OK'):sys.exit(1)
