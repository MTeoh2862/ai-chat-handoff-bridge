#!/usr/bin/env python3
"""Private handoff inbox. Python 3.10+, standard library only."""
import argparse, datetime, json, os, pathlib, secrets, shutil, subprocess, tempfile, threading, uuid, webbrowser
from contextlib import contextmanager
from urllib.parse import urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

AGENTS = ("Dot", "ChatGPT", "Codex")
PROJECT = "Example project"
LIMIT = 2_000_000
ROUTE = ("running", "verified", "unconfirmed")
SAMPLE = {
    "id": "352d21c7-2331-44c6-8869-62ba37b3201a", "project": PROJECT,
    "source": "Dot", "target": "ChatGPT", "subject": "Review a draft walkthrough",
    "body": "Review the draft walkthrough for clarity. Reply with one change that would help a first-time reader, and note anything you couldn't verify.",
    "refs": "", "chat_url": "", "parent": "", "date": "2026-01-01T00:00:00+00:00"
}

def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")

def uid(value):
    if not isinstance(value, str) or str(uuid.UUID(value)) != value:
        raise ValueError("Use an exact UUID.")
    return value

def message(data, imported=False):
    if not isinstance(data, dict):
        raise ValueError("A handoff must be an object.")
    out = {}
    for field, cap in (("project",120),("source",20),("target",20),("subject",160),("body",24000),("refs",5000),("chat_url",1024),("parent",36)):
        value = data.get(field, "")
        if not isinstance(value, str) or len(value) > cap:
            raise ValueError("Invalid " + field + ".")
        out[field] = value.strip()
    if out["source"] not in AGENTS or out["target"] not in AGENTS or out["source"] == out["target"]:
        raise ValueError("Choose two different participants.")
    if not all(out[x] for x in ("project","subject","body")):
        raise ValueError("Project, subject and message are required.")
    if out["chat_url"]:
        link = out["chat_url"]
        if any(ch.isspace() or ch == chr(92) for ch in link):
            raise ValueError("Enter a direct https://chatgpt.com chat link.")
        url = urlsplit(link)
        if url.scheme != "https" or url.netloc != "chatgpt.com" or not (
            url.path.startswith("/c/") or (url.path.startswith("/g/") and "/c/" in url.path)
        ):
            raise ValueError("Enter a direct https://chatgpt.com chat link.")
        if out["target"] != "ChatGPT":
            raise ValueError("A ChatGPT link belongs only on a handoff addressed to ChatGPT.")
    if out["parent"]:
        uid(out["parent"])
    out["id"] = uid(data.get("id")) if imported else str(uuid.uuid4())
    out["date"] = data.get("date", "") if imported else stamp()
    if not isinstance(out["date"], str) or len(out["date"]) > 40:
        raise ValueError("Invalid date.")
    if imported:
        dt = datetime.datetime.fromisoformat(out["date"])
        if dt.tzinfo is None:
            raise ValueError("An imported date needs a time zone.")
    if out["parent"] == out["id"]:
        raise ValueError("A message cannot reply to itself.")
    return out

def packet(m):
    return ("Project: " + m["project"] + "\nHandoff ID: " + m["id"] +
            "\nFrom: " + m["source"] + "\nTo: " + m["target"] + "\nSubject: " + m["subject"] +
            "\n\n" + m["body"] + ("\n\nFile references (not uploaded):\n" + m["refs"] if m["refs"] else "") +
            "\n\nReturn your result and what remains open to " + m["source"] + ". Reference the handoff ID above.")

def match_return(parent, reply):
    return (reply["source"],reply["target"],reply["project"]) == (parent["target"],parent["source"],parent["project"])

def parse_codex(lines, session, expected_ok=True):
    seen, count, failed, reply = [], 0, False, ""
    for line in lines.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "thread.started":
            seen.append(event.get("thread_id"))
        elif kind == "turn.completed":
            count += 1
        elif kind in ("turn.failed","error"):
            failed = True
        elif kind == "item.completed" and isinstance(event.get("item"), dict):
            item = event["item"]
            if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                reply = item["text"].strip()
    if expected_ok and seen == [session] and count == 1 and not failed and reply:
        return reply
    return None

class Store:
    def __init__(self, file):
        self.file = pathlib.Path(file)
        self.lock = threading.RLock()
        self.data = json.loads(self.file.read_text(encoding="utf-8")) if self.file.exists() else {"messages":[],"receipts":{}}

    def save(self, data):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.file.parent, delete=False) as temp:
            path = pathlib.Path(temp.name)
            json.dump(data, temp, ensure_ascii=False)
        try:
            os.replace(path, self.file)
        finally:
            path.unlink(missing_ok=True)
        self.data = data

    def merge(self, items, needs_parent=False):
        if not isinstance(items, list) or len(items) > 500:
            raise ValueError("Import up to 500 handoffs at a time.")
        with self.lock:
            old = {m["id"]:m for m in self.data["messages"]}
            combined = dict(old)
            for m in items:
                if m["id"] in combined and m != combined[m["id"]]:
                    raise ValueError("A handoff ID already has different content. No changes saved.")
                combined[m["id"]] = m
            for m in combined.values():
                parent = combined.get(m["parent"])
                if m["parent"] and ((needs_parent and m["id"] not in old and not parent) or (parent and not match_return(parent,m))):
                    raise ValueError("A reply must return to its original sender in the same project.")
            self.save({"messages":list(combined.values()),"receipts":self.data["receipts"]})
            return len(combined)-len(old)

    def reserve(self, mid, session):
        with self.lock:
            m = next((m for m in self.data["messages"] if m["id"] == mid), None)
            if not m or m["target"] != "Codex":
                raise ValueError("Only a handoff addressed to Codex can use this relay.")
            if mid in self.data["receipts"]:
                raise ValueError("This handoff already has a send attempt. Check the target before making a new handoff.")
            receipts = {**self.data["receipts"],mid:{"status":"running","session":session,"date":stamp()}}
            self.save({"messages":self.data["messages"],"receipts":receipts})
            return m

    def finish(self, m, session, reply=None):
        with self.lock:
            items = list(self.data["messages"])
            if reply:
                suffix = "\n\n[Reply truncated by the bridge. Read the complete reply in Codex.]"
                body = reply if len(reply) <= 24000 else reply[:24000-len(suffix)] + suffix
                items.append(message({"project":m["project"],"source":"Codex","target":m["source"],"subject":("Re: "+m["subject"])[:160],"body":body,"parent":m["id"]}))
            receipts = {**self.data["receipts"],m["id"]:{"status":"verified" if reply else "unconfirmed","session":session,"date":stamp()}}
            self.save({"messages":items,"receipts":receipts})

def command(exe, session):
    return [exe,"exec","--sandbox","read-only","--json","resume",uid(session),"-"]

def relay(st, m, session, exe, cwd):
    reply = None
    try:
        result = subprocess.run(command(exe,session), cwd=cwd, input=packet(m)+"\n\nThis is a read-only handoff. Do not publish, spend, edit project files or call external services. Return a text reply.",
                                capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=240,check=False)
        reply = parse_codex(result.stdout,session,result.returncode==0)
    except (OSError,subprocess.TimeoutExpired):
        pass
    finally:
        st.finish(m,session,reply)

PAGE = r"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI Chat Handoff Bridge · private inbox</title>
<style>
:root{--ink:#182920;--muted:#52635b;--green:#235640;--line:#d3dfd6;--paper:#fbfcf8;--warm:#f9eed9}
*{box-sizing:border-box}body{margin:0;background:#e9f0ea;color:var(--ink);font:16px/1.48 system-ui,sans-serif}
main{max-width:1050px;margin:auto;padding:32px 20px 65px}header{background:#173d2d;color:#fff;border-radius:20px;padding:28px 32px;margin-bottom:18px}
h1,h2,h3,p{margin:0 0 10px}h1{font-size:clamp(2rem,6vw,3rem);letter-spacing:-.05em}header p{color:#d6e8dd}small,.sub{color:var(--muted)}
header small{color:#abceba;font-size:.76rem;letter-spacing:.16em;text-transform:uppercase;font-weight:800}
.grid{display:grid;grid-template-columns:1fr 1.2fr;gap:18px;align-items:start}.panel,article{background:var(--paper);border:1px solid var(--line);border-radius:16px;padding:20px}
.row,.tools{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.row>*{flex:1;min-width:100px}label{display:block;font-weight:650;margin:10px 0 4px}
input,textarea,select,button,.link{font:inherit;border:1px solid var(--line);border-radius:8px;padding:8px 10px}
input,textarea,select{width:100%;background:#fff;color:var(--ink)}textarea{min-height:112px;resize:vertical}button,.link{background:#f1f5ef;color:#173d2d;cursor:pointer;text-decoration:none;font-weight:650}
button.primary{background:var(--green);color:white;border-color:var(--green)}button:disabled{opacity:.55;cursor:not-allowed}button:focus-visible,a:focus-visible,input:focus-visible,textarea:focus-visible,select:focus-visible{outline:3px solid #a1631d;outline-offset:2px}
#status{padding:10px 12px;background:#fff;border-radius:9px;margin:12px 0;min-height:44px}article{margin:10px 0;padding:15px}article p{white-space:pre-wrap;overflow-wrap:anywhere}.ref{font-size:.88rem}
.badge{display:inline-block;background:var(--warm);border-radius:20px;padding:2px 9px;margin:0 5px 8px 0;font-size:.78rem;font-weight:700}.route{color:#234e3d;font-weight:750}.fine{font-size:.88rem}.tools{margin:9px 0}details{border-top:1px solid var(--line);padding-top:10px;margin-top:13px}summary{cursor:pointer;font-weight:700}a{color:#24513d}.check{width:auto}#attach{min-height:53px}#filter{width:auto}#replyTo{background:var(--warm);padding:6px;border-radius:7px}
@media(max-width:740px){.grid{display:block}.panel{margin-bottom:13px}header{padding:21px}main{padding:16px 12px}}
</style>
<main>
<header><small>Private · on this computer</small><h1>AI Chat Handoff Bridge</h1><p>Hand work off without losing the decisions, the files, or the reply.</p></header>
<div id="status" role="status" aria-live="polite">Loading the local inbox…</div>
<div class="grid">
<section class="panel"><h2>New handoff</h2><p class="sub fine">Saving a handoff does not send it. File references travel as text, not file uploads.</p>
<form id="compose"><p id="replyTo" hidden></p><label for="project">Project</label><input id="project" required maxlength="120" value="Example project">
<div class="row"><div><label for="source">From</label><select id="source"><option>Dot</option><option>ChatGPT</option><option>Codex</option></select></div>
<div><label for="target">To</label><select id="target"><option>ChatGPT</option><option>Codex</option><option>Dot</option></select></div></div>
<label for="subject">Subject</label><input id="subject" required maxlength="160" placeholder="Draft walkthrough review">
<label for="body">Request or reply</label><textarea id="body" required maxlength="24000" placeholder="What changed? What should happen next?"></textarea>
<label for="attach">File links or names (optional)</label><textarea id="attach" maxlength="5000" placeholder="One reference per line"></textarea>
<label for="chatUrl">ChatGPT conversation link (optional)</label><input id="chatUrl" maxlength="1024" placeholder="https://chatgpt.com/c/…"><p class="sub fine">Used only to open the destination. It is included in exports.</p>
<div class="tools"><button class="primary" id="save">Save handoff</button><button type="button" id="cancel" hidden>Cancel reply</button></div></form>
<details id="routes"><summary>Direct-send options</summary>
<p class="fine">ChatGPT project posting is unavailable through this bridge. Use <b>Copy for chat</b> and open the destination yourself. Dot chat entry is also manual.</p>
<p class="fine"><b>Codex CLI:</b> Only for an existing local Codex session you choose, not an arbitrary web or desktop project chat. The relay submits a read-only turn with your installed CLI. Normal Codex usage applies. File references are not uploaded.</p>
<label for="session">Exact Codex session UUID</label><input id="session" placeholder="No automatic session selection" autocomplete="off">
<label for="workspace">Local project folder</label><input id="workspace" placeholder="Absolute path to your project" autocomplete="off">
<p id="cliStatus" class="fine"></p></details></section>
<section class="panel"><div class="tools"><h2 style="margin-right:auto">Inbox</h2><label for="filter" style="margin:0">For</label><select id="filter"><option>Everyone</option><option>Dot</option><option>ChatGPT</option><option>Codex</option></select></div>
<div class="tools"><button id="demo">Add example handoff</button><button id="export">Export inbox</button><label for="import" class="link" style="margin:0">Import handoffs</label><input id="import" type="file" accept=".json,application/json" style="max-width:100%"></div>
<p class="fine sub">Export and import to carry a conversation between tools or computers. Import never sends a message or grants permissions. Keep exports private.</p><div id="inbox"></div></section>
</div>
</main>
<script>
const $=x=>document.getElementById(x), token="__TOKEN__";
let data={messages:[],receipts:{},has_cli:false}, parent="", busy=false;
const status=t=>$("status").textContent=t;
async function api(path,payload){const r=await fetch(path,{method:payload===undefined?"GET":"POST",headers:{"Content-Type":"application/json","X-Bridge-Token":token},body:payload===undefined?undefined:JSON.stringify(payload)});const v=await r.json();if(!r.ok)throw Error(v.error||"Request failed.");return v;}
function txt(tag,t,cls){const el=document.createElement(tag);el.textContent=t;if(cls)el.className=cls;return el;}
function button(t,f){const n=txt("button",t);n.type="button";n.onclick=()=>Promise.resolve().then(f).catch(e=>status(e.message));return n;}
function link(t,u){const n=txt("a",t,"link");n.href=u;n.target="_blank";n.rel="noopener noreferrer";return n;}
function packet(m){return "Project: "+m.project+"\nHandoff ID: "+m.id+"\nFrom: "+m.source+"\nTo: "+m.target+"\nSubject: "+m.subject+"\n\n"+m.body+(m.refs?"\n\nFile references (not uploaded):\n"+m.refs:"")+"\n\nReturn your result and what remains open to "+m.source+". Reference the handoff ID above.";}
async function copy(str){try{await navigator.clipboard.writeText(str);}catch{const x=document.createElement("textarea");x.value=str;document.body.append(x);x.select();const ok=document.execCommand("copy");x.remove();if(!ok)throw Error("The browser blocked copying. Select the text in the card or export it.");}status("Copied for chat. Nothing sent.");}
function reset(){parent="";$("replyTo").hidden=true;$("cancel").hidden=true;$("subject").value="";$("body").value="";$("attach").value="";$("chatUrl").value="";}
function startReply(m){parent=m.id;$("replyTo").textContent="Replying to "+m.subject;$("replyTo").hidden=false;$("cancel").hidden=false;$("project").value=m.project;$("source").value=m.target;$("target").value=m.source;$("subject").value=("Re: "+m.subject).slice(0,160);$("body").value="";$("attach").value="";$("chatUrl").value="";$("body").focus();}
async function sendCodex(m){const session=$("session").value.trim(),cwd=$("workspace").value.trim();if(!session||!cwd){$("routes").open=true;throw Error("Enter the exact Codex session UUID and local project folder first.");}
if(!confirm("Send this exact handoff to your existing Codex CLI session?\n\n"+session+"\n"+cwd+"\n\n"+packet(m)))return;
await api("/relay",{id:m.id,session,cwd,confirmed:true});await reload();status("Codex submission started. Wait here for a receipt and reply.");}
function render(){const box=$("inbox");box.replaceChildren();const filter=$("filter").value;const entries=data.messages.filter(m=>filter==="Everyone"||m.target===filter).slice().reverse();
$("cliStatus").textContent=data.has_cli?"Codex CLI found. Sign-in and access to a particular session are not verified until you send.":"No Codex CLI executable found on this computer. You can still use copy and import.";
if(!entries.length)box.append(txt("p","No matching handoffs yet.","sub"));
for(const m of entries){const a=document.createElement("article");const r=data.receipts[m.id];const hasReply=data.messages.some(x=>x.parent===m.id);a.append(txt("span",m.source+" → "+m.target,"badge"),txt("span",r?.status==="verified"?"Codex verified":r?.status==="running"?"Sending to Codex":r?.status==="unconfirmed"?"Send not verified":hasReply?"Reply logged":"Saved locally","badge"),txt("h3",m.subject),txt("p",m.project+(m.parent?" · Reply":""),"fine sub"),txt("p",m.body));
if(m.refs)a.append(txt("p","File references: "+m.refs,"ref sub"));
const c=document.createElement("div");c.className="tools";c.append(button("Copy for chat",()=>copy(packet(m))),button("Log reply",()=>startReply(m)));
if(m.target==="ChatGPT"&&m.chat_url)c.append(link("Open ChatGPT chat",m.chat_url));
if(m.target==="Codex"&&data.has_cli&&!r)c.append(button("Send to Codex CLI",()=>sendCodex(m)));
if(r?.status==="unconfirmed")a.append(txt("p","Check the exact Codex session before retrying. The bridge will not resend this handoff.","fine sub"));
a.append(c);box.append(a);}}
async function reload(){data=await api("/state");render();}
$("compose").onsubmit=async e=>{e.preventDefault();if(busy)return;busy=true;$("save").disabled=true;
try{await api("/message",{project:$("project").value,source:$("source").value,target:$("target").value,subject:$("subject").value,body:$("body").value,refs:$("attach").value,chat_url:$("chatUrl").value,parent});reset();await reload();status("Handoff saved on this computer. Nothing sent.");}catch(e){status(e.message);}finally{busy=false;$("save").disabled=false;}};
$("cancel").onclick=reset;$("filter").onchange=render;
$("demo").onclick=async()=>{try{await api("/demo",{});await reload();status("Example handoff is in the inbox. Nothing sent.");}catch(e){status(e.message);}};
$("import").onchange=async e=>{const f=e.target.files[0];try{if(!f)return;if(f.size>2000000)throw Error("This inbox export is too large.");const r=await api("/import",JSON.parse(await f.text()));await reload();status("Imported "+r.added+" new handoff(s). Nothing sent.");}catch(e){status(e.message);}finally{e.target.value="";}};
$("export").onclick=()=>{const u=URL.createObjectURL(new Blob([JSON.stringify({format:"project-bridge-1",messages:data.messages},null,2)],{type:"application/json"}));const a=document.createElement("a");a.href=u;a.download="Project-Bridge-Handoffs.json";a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);status("Inbox exported; local delivery receipts are not transferred.");};
reload().then(()=>status("Ready. Nothing is sent without a separate action.")).catch(e=>status(e.message));
setInterval(async()=>{const was=Object.values(data.receipts).some(x=>x.status==="running");if(!was)return;try{await reload();if(!Object.values(data.receipts).some(x=>x.status==="running"))status("Codex relay finished. Check the handoff badge for the result.");}catch(e){status(e.message);}},1800);
</script>
"""

def get_cli(path=None):
    found = path or shutil.which("codex.exe" if os.name=="nt" else "codex")
    if not found:
        return None
    exe = pathlib.Path(found).resolve()
    if exe.is_file() and (os.name!="nt" or exe.suffix.lower()==".exe"):
        return str(exe)
    return None

def server(store, cli, port=0):
    nonce = secrets.token_urlsafe(32)
    page = PAGE.replace("__TOKEN__",nonce).encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        @property
        def host(self):
            return "127.0.0.1:" + str(self.server.server_port)

        def matched(self):
            return self.headers.get("Host") == self.host

        def reply(self, code, content, kind="application/json"):
            if not isinstance(content, bytes):
                content = json.dumps(content, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type",kind+"; charset=utf-8")
            self.send_header("Content-Length",str(len(content)))
            self.send_header("Cache-Control","no-store")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            if not self.matched():
                return self.reply(403,{"error":"Local address required."})
            if self.path == "/":
                return self.reply(200,page,"text/html")
            if self.path == "/state" and self.headers.get("X-Bridge-Token")==nonce:
                with store.lock:
                    return self.reply(200, {**store.data, "has_cli":bool(cli)})
            self.reply(404,{"error":"Not found."})

        def do_POST(self):
            if not self.matched() or self.headers.get("X-Bridge-Token")!=nonce or self.headers.get("Origin")!="http://"+self.host:
                return self.reply(403,{"error":"Open the app using its exact local address."})
            try:
                size = int(self.headers.get("Content-Length","0"))
                if not (0 < size <= LIMIT) or self.headers.get_content_type()!="application/json":
                    raise ValueError("Expected a small JSON request.")
                obj = json.loads(self.rfile.read(size))
                if not isinstance(obj,dict):
                    raise ValueError("The request must be an object.")
                if self.path == "/message":
                    return self.reply(201,{"added":store.merge([message(obj)],needs_parent=True)})
                if self.path == "/demo":
                    return self.reply(201,{"added":store.merge([dict(SAMPLE)])})
                if self.path == "/import":
                    if obj.get("format")!="project-bridge-1" or not isinstance(obj.get("messages"),list):
                        raise ValueError("Choose a Project Bridge inbox export.")
                    return self.reply(200,{"added":store.merge([message(m,imported=True) for m in obj["messages"]])})
                if self.path == "/relay":
                    if not cli:
                        raise ValueError("Install and sign into the official Codex CLI locally to enable this route.")
                    if obj.get("confirmed") is not True:
                        raise ValueError("Confirm this individual submission first.")
                    session = uid(obj.get("session"))
                    mid = uid(obj.get("id"))
                    cwd = pathlib.Path(obj.get("cwd","")).expanduser()
                    if not cwd.is_absolute() or not cwd.is_dir():
                        raise ValueError("Enter an existing absolute local project folder.")
                    m = store.reserve(mid,session)
                    threading.Thread(target=relay,args=(store,m,session,cli,cwd),daemon=True).start()
                    return self.reply(202,{"status":"running"})
                return self.reply(404,{"error":"Not found."})
            except (ValueError,TypeError,UnicodeError) as e:
                return self.reply(400,{"error":str(e)[:250]})
            except OSError:
                return self.reply(500,{"error":"Couldn’t save locally. Check the data folder permissions."})

    return ThreadingHTTPServer(("127.0.0.1",port),Handler)

def main():
    parser=argparse.ArgumentParser(description="Private local inbox for Dot, ChatGPT and Codex.")
    parser.add_argument("--no-open",action="store_true",help="Print the local link without opening a browser")
    parser.add_argument("--store",type=pathlib.Path,help="Optional path for the inbox JSON")
    parser.add_argument("--codex",help="Optional path to the official Codex executable (codex.exe on Windows)")
    args=parser.parse_args()
    root=pathlib.Path(os.environ.get("LOCALAPPDATA",str(pathlib.Path.home()/".local"/"share")))
    datafile=args.store or root/"ProjectBridge"/"inbox-v1.json"
    try:
        with inbox_lock(datafile):
            run_app(datafile,args)
    except BlockingIOError:
        parser.exit(1,"Project Bridge is already using this inbox. Use the existing window.\n")

@contextmanager
def inbox_lock(file):
    lockfile=file.with_name(file.name+".lock")
    lockfile.parent.mkdir(parents=True,exist_ok=True)
    with lockfile.open("a+b") as lock:
        if not lock.tell():
            lock.write(b"0");lock.flush()
        lock.seek(0)
        if os.name=="nt":
            import msvcrt
            try:
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError as e:
                raise BlockingIOError from e
        else:
            import fcntl
            fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield

def run_app(datafile,args):
    store=Store(datafile)
    with store.lock:
        if any(r["status"]=="running" for r in store.data["receipts"].values()):
            receipts={k:({**v,"status":"unconfirmed"} if v["status"]=="running" else v) for k,v in store.data["receipts"].items()}
            store.save({"messages":store.data["messages"],"receipts":receipts})
    with server(store,get_cli(args.codex)) as http:
        url="http://127.0.0.1:"+str(http.server_port)
        print("Project Bridge: "+url+"\nLeave this window open. Press Ctrl+C to stop.",flush=True)
        if not args.no_open:
            threading.Timer(0.25,lambda:webbrowser.open(url)).start()
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass

if __name__=="__main__":
    main()
