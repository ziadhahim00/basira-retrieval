"""Run against a provisioned checkout. Pass --browser with a local Playwright harness to capture real UI evidence."""
import json,sys,os,secrets,threading,subprocess,urllib.request,argparse
from pathlib import Path
root=Path(__file__).resolve().parents[1]
app=root/'runtime/app'
sys.path.insert(0,str(app))
from basira.engine import Engine
from basira.http import create_server
from basira.engines import DEFAULT_MODE
args=argparse.ArgumentParser()
args.add_argument('expected',choices=['hybrid','lexical'])
args.add_argument('--browser',type=Path)
opt=args.parse_args()
assert DEFAULT_MODE==opt.expected
query='فضل الصدقة'
def cli(*argv,body=None,env=None):
    return subprocess.run([sys.executable,'-I','-B','-X','utf8',str(app/'launch.py'),*argv],input=body,env=env,capture_output=True,encoding='utf8',timeout=600)
def validate(label,result,mode=None):
    info=result['engine']
    assert info['used']==(mode or opt.expected) and info['default_engine']==opt.expected and not info['fallback']
    ids=[d['document_id'] for d in result['results']]
    assert ids
    print(label,info['used'],info['engine_id'],len(ids),flush=True)
    return ids
def execute(*args,**kwargs):
    p=cli(*args,**kwargs)
    if p.returncode:raise RuntimeError(p.stderr[-1500:]+p.stdout[:300])
    return p.stdout
ids=validate('cli',json.loads(execute('search',query)))
msg=[dict(jsonrpc='2.0',id=1,method='initialize',params={'protocolVersion':'2025-06-18'}),dict(jsonrpc='2.0',method='notifications/initialized'),dict(jsonrpc='2.0',id=2,method='tools/call',params={'name':'search_knowledge','arguments':{'query':query}})]
resp=json.loads(execute('mcp',body=''.join(json.dumps(x)+'\n' for x in msg)).splitlines()[-1])
assert validate('mcp',json.loads(resp['result']['content'][0]['text']))==ids
if opt.expected=='hybrid':
    env=dict(os.environ,HF_HOME=str(root/'empty-cache'),HF_HUB_CACHE=str(root/'empty-cache/hub'))
    fail=cli('search',query,env=env)
    assert fail.returncode==3 and 'engine_unavailable' in fail.stdout and 'semantic_model_unavailable' in fail.stdout,fail.stdout[:200]
    validate('explicit without model',json.loads(execute('search',query,'--engine','lexical',env=env)),'lexical')
token=secrets.token_urlsafe(48)
server=create_server(Engine(app/'data'),token,port=0)
threading.Thread(target=server.serve_forever,daemon=True).start()
url=f'http://127.0.0.1:{server.server_port}'
try:
    def post(path,data):
        req=urllib.request.Request(url+'/v2/evidence/'+path,json.dumps(data).encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=300) as r:return json.load(r)
    result=post('retrieve',{'query':query})
    assert validate('http',result)==ids
    assert post('validate',dict(retrieval_id=result['retrieval_id'],document_ids=ids))['allowed']
    with urllib.request.urlopen(url+'/engines') as r:state=json.load(r)
    assert [m for m,v in state['engines'].items() if v['default']]==[opt.expected]
    with urllib.request.urlopen(url+'/openapi.json') as r:
        assert json.load(r)['paths']['/v2/evidence/retrieve']['post']['requestBody']['content']['application/json']['schema']['properties']['engine']['default']==opt.expected
    if opt.browser:
        subprocess.run(['node',str(opt.browser.resolve()),url,opt.expected],input=token,encoding='utf8',check=True,timeout=360)
finally:
    server.shutdown();server.server_close()
print('PASS default selection, ids, OpenAPI, receipt')
