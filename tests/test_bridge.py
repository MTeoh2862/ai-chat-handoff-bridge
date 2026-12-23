import importlib.util,json,pathlib,re,subprocess,sys,tempfile,time,urllib.request,urllib.error,uuid
p=pathlib.Path(__file__).resolve().parent.parent
spec=importlib.util.spec_from_file_location('bridge',p/'project_bridge.py')
b=importlib.util.module_from_spec(spec);spec.loader.exec_module(b)
s=str(uuid.uuid4())
events='\n'.join(map(json.dumps,[{'type':'thread.started','thread_id':s},{'type':'item.completed','item':{'type':'agent_message','text':'x'}},{'type':'turn.completed'}]))
assert b.parse_codex(events,s)=='x'
assert b.parse_codex(events,str(uuid.uuid4())) is None
assert b.parse_codex(events,s,False) is None
assert b.parse_codex(events+'\n{"type":"turn.failed"}',s) is None
with tempfile.TemporaryDirectory() as d:
 store=pathlib.Path(d)/'test.json'
 proc=subprocess.Popen([sys.executable,str(p/'project_bridge.py'),'--no-open','--store',str(store),'--codex',str(p/'tests'/'fake_codex')],stdout=subprocess.PIPE,text=True)
 try:
  u=proc.stdout.readline().strip().split()[-1]
  raw=urllib.request.urlopen(u).read().decode();assert "Private · on this computer" in raw
  nonce=re.search(r'token="([^"]+)"',raw).group(1)
  def api(ep,data=None,status=200,origin=u):
   rq=urllib.request.Request(u+ep,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json','Origin':origin,'X-Bridge-Token':nonce})
   try: res=urllib.request.urlopen(rq)
   except urllib.error.HTTPError as e: res=e
   assert res.code==status,(res.code,status,res.read())
   return json.load(res)
  api('/demo',{},403,'https://example.org')
  api('/demo',{},201);api('/demo',{},201)
  st=api('/state');assert len(st['messages'])==1 and st['has_cli']
  orig=st['messages'][0]
  api('/message',{'source':'ChatGPT','target':'Dot','project':orig['project'],'subject':'Result','body':'Keep shield opening simple.','parent':orig['id']},201)
  saved=api('/state')['messages']
  assert api('/import',{'format':'project-bridge-1','messages':saved})['added']==0
  api('/import',{'format':'project-bridge-1','messages':[dict(orig,subject='tampered')]},400)
  api('/message',{'source':'Dot','target':'ChatGPT','project':orig['project'],'subject':'Bad link','body':'test','chat_url':'https://chatgpt.com@evil.example/c/123'},400)
  api('/message',{'source':'Dot','target':'ChatGPT','project':orig['project'],'subject':'Public example link','body':'test','chat_url':'https://chatgpt.com/c/example'},201)
  api('/message',{'source':'Dot','target':'Codex' ,'project':orig['project'],'subject':'Sample read-only review','body':'Review the private shot order.'},201)
  target=api('/state')['messages'][-1]['id']
  req={'id':target,'session':s,'cwd':d}
  api('/relay',req,400)
  api('/relay',dict(req,confirmed=True,session='--last'),400)
  api('/relay',dict(req,confirmed=True,id=orig['id']),400)
  api('/relay',dict(req,confirmed=True),202)
  for i in range(30):
   st=api('/state')
   if st['receipts'][target]['status']!='running': break
   time.sleep(.1)
  assert st['receipts'][target]['status']=='verified' and len(st['messages'])==5
  assert st['messages'][-1]['source']=='Codex' and st['messages'][-1]['target']=='Dot' and st['messages'][-1]['parent']==target
  api('/relay',dict(req,confirmed=True),400)
  assert json.loads(store.read_text())['messages']==st['messages']
  js=re.search(r'<script>(.*?)</script>',raw,re.S).group(1)
  node=subprocess.run(['node','--check','-'],input=js,text=True,capture_output=True)
  assert node.returncode==0,node.stderr
 finally:
  proc.terminate();proc.wait(timeout=5)
print('PASS: local HTTP, origin check, draft/reply, exports/import deduplication and conflicts, explicit route checks, mock Codex exact-session receipt and reverse reply, repeat protection, persistence and browser JavaScript syntax.')
