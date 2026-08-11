"""Dependency-free local web console for live AgentLab runs."""

from __future__ import annotations

import argparse
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .agentlab import AgentLabRunner, RunManager, Skill, TraceStore

_APP_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AgentLab</title>
<style>
:root{--ink:#16212b;--muted:#657381;--line:#d9e1e7;--paper:#f5f7fa;--panel:#fff;--teal:#087a74;--teal-soft:#dff5f1;--blue:#276fbf;--blue-soft:#e8f1fb;--amber:#a45d00;--amber-soft:#fff0d0;--red:#b62e42;--red-soft:#ffe5e8;--violet:#7050ad;--mono:ui-monospace,SFMono-Regular,Consolas,monospace}*{box-sizing:border-box}body{margin:0;min-width:1040px;color:var(--ink);background:var(--paper);font:14px/1.45 Inter,Segoe UI,Arial,sans-serif}button,input,textarea,select{font:inherit}button{min-height:32px;padding:0 10px;border:1px solid var(--line);border-radius:5px;background:#fff;color:var(--ink);cursor:pointer}button:hover{border-color:var(--teal);color:var(--teal)}button.primary{background:var(--teal);border-color:var(--teal);color:#fff}button.danger{color:var(--red);border-color:#e5b0b8}.topbar{height:54px;display:flex;align-items:center;gap:10px;padding:0 16px;background:#fff;border-bottom:1px solid var(--line)}.brand{font-size:17px;font-weight:700}.brand span{color:var(--teal)}.run-title{min-width:0;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--muted)}.shell{height:calc(100vh - 54px);display:grid;grid-template-columns:250px minmax(440px,1fr) 390px;overflow:hidden}.runs-pane,.main,.inspector{min-height:0;background:var(--panel)}.runs-pane{border-right:1px solid var(--line);display:flex;flex-direction:column}.main{display:flex;flex-direction:column;min-width:0}.inspector{border-left:1px solid var(--line);display:flex;flex-direction:column}.head{height:48px;padding:0 14px;display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid var(--line);font-size:12px;font-weight:700;letter-spacing:0;text-transform:uppercase;color:var(--muted)}.runs{padding:8px;overflow:auto}.run{display:block;width:100%;min-height:74px;margin-bottom:6px;padding:9px;text-align:left;border-color:transparent;background:transparent}.run:hover{background:#f5f8fa;color:var(--ink)}.run.active{background:var(--teal-soft);border-color:#abdcd6}.line{display:flex;align-items:center;justify-content:space-between;gap:6px}.run-name{max-width:155px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:600}.sub{margin-top:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--muted);font-size:12px}.badge{padding:1px 7px;border-radius:9px;font:11px/1.55 var(--mono)}.badge.running{background:var(--amber-soft);color:var(--amber)}.badge.completed{background:#dcf4e7;color:#087150}.badge.failed{background:var(--red-soft);color:var(--red)}.summary{display:grid;grid-template-columns:repeat(4,1fr);border-bottom:1px solid var(--line)}.metric{padding:10px 13px;border-right:1px solid var(--line)}.metric:last-child{border:0}.metric label,.label{display:block;color:var(--muted);font-size:11px;font-weight:700;text-transform:uppercase}.metric strong{display:block;margin-top:2px;font:600 15px var(--mono)}.timeline{padding:16px 22px;overflow:auto;flex:1}.event{position:relative;display:grid;grid-template-columns:32px minmax(0,1fr) auto;gap:10px;padding:9px;margin:0 0 2px 18px;border:1px solid transparent;border-radius:5px;cursor:pointer}.event:before{content:"";position:absolute;left:-14px;top:-3px;bottom:-3px;width:1px;background:var(--line)}.event:hover{background:#f4f8fb}.event.active{background:var(--blue-soft);border-color:#bbd5f4}.dot{position:relative;z-index:1;width:22px;height:22px;display:grid;place-items:center;border-radius:50%;background:var(--blue);color:#fff;font:11px var(--mono)}.tool .dot{background:var(--teal)}.checkpoint .dot{background:var(--violet)}.approval .dot{background:var(--amber)}.error .dot{background:var(--red)}.complete .dot{background:#178859}.event-title{font-weight:650}.event-summary{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--muted);font:12px/1.4 var(--mono)}.event-time{padding-top:3px;color:var(--muted);font:11px var(--mono)}.composer{display:grid;grid-template-columns:1fr 150px auto auto;gap:8px;padding:12px;border-top:1px solid var(--line)}textarea,input,select{border:1px solid var(--line);border-radius:5px;padding:8px;outline:none}textarea:focus,input:focus,select:focus{border-color:var(--teal);box-shadow:0 0 0 2px var(--teal-soft)}textarea{height:42px;resize:none}.status{padding:8px 14px;border-top:1px solid var(--line);color:var(--muted);font-size:12px}.content{padding:14px;overflow:auto}.empty{padding:30px 12px;text-align:center;color:var(--muted)}.detail-title{margin:0 0 5px;font-size:16px}.meta{margin-bottom:12px;color:var(--muted);font:12px var(--mono)}.notice{margin:10px 0;padding:9px;border:1px solid #c7dedb;border-radius:5px;background:var(--teal-soft);color:#185a56}.approval-box{margin:12px 0;padding:10px;border:1px solid #e5c77d;border-radius:5px;background:var(--amber-soft)}.actions{display:flex;gap:8px;margin-top:8px}pre{margin:5px 0 0;padding:10px;overflow:auto;border-radius:5px;background:#17212b;color:#edf4f7;font:12px/1.5 var(--mono);white-space:pre-wrap;word-break:break-word}.diff{background:#f5f7f8;color:#26313a;border:1px solid var(--line)}.overlay{position:fixed;inset:0;display:none;align-items:center;justify-content:center;background:rgba(22,33,43,.34)}.overlay.open{display:flex}.dialog{width:min(860px,90vw);max-height:84vh;overflow:auto;padding:18px;background:#fff;border:1px solid var(--line);border-radius:7px;box-shadow:0 20px 50px rgba(0,0,0,.18)}.dialog-head{display:flex;justify-content:space-between;align-items:center;margin-bottom:14px}.compare{display:grid;grid-template-columns:1fr 1fr;gap:12px}.compare section{border:1px solid var(--line);border-radius:5px;padding:12px}.skill-list{margin:12px 0}.skill{padding:9px 0;border-bottom:1px solid var(--line)}.skill:last-child{border:0}.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:8px}.form-grid textarea{height:76px}.wide{grid-column:1/-1}@media(max-width:1120px){body{min-width:920px}.shell{grid-template-columns:220px minmax(360px,1fr) 330px}}
</style></head><body>
<header class="topbar"><div class="brand">Agent<span>Lab</span></div><div class="run-title" id="title">Live CoreCoder control console</div><button id="skillsButton">Skills</button><select id="compareSelect" title="Choose a run to compare"></select><button id="compareButton">Compare</button><button id="refreshButton">Refresh</button></header>
<div class="shell"><aside class="runs-pane"><div class="head"><span>Runs</span><span id="count">0</span></div><div class="runs" id="runs"><div class="empty">No runs.</div></div></aside><main class="main"><div class="summary" id="summary"><div class="metric"><label>Status</label><strong>-</strong></div><div class="metric"><label>Events</label><strong>-</strong></div><div class="metric"><label>Skill</label><strong>-</strong></div><div class="metric"><label>Model</label><strong>-</strong></div></div><div class="timeline" id="timeline"><div class="empty">Run the offline demo to watch the event stream.</div></div><div class="composer"><textarea id="task" placeholder="Run a task with your configured CoreCoder model"></textarea><select id="skillSelect"><option value="">Auto skill</option></select><button id="demo">Run demo</button><button class="primary" id="run">Run task</button></div><div class="status" id="status">Demo is offline. Writing, shell, and sub-agent tools pause for approval.</div></main><section class="inspector"><div class="head"><span>Step inspector</span><span id="step">-</span></div><div class="content" id="inspector"><div class="empty">Select an event.</div></div></section></div>
<div class="overlay" id="overlay"><div class="dialog" id="dialog"></div></div>
<script>
const s={runs:[],run:null,event:null,stream:null};const $=id=>document.getElementById(id);const esc=v=>String(v??'').replace(/[&<>'"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[c]));const short=(v,n=100)=>{const t=String(v??'').replace(/\s+/g,' ');return t.length>n?t.slice(0,n-3)+'...':t};const labels={'run.started':'Run started','run.resumed':'Run resumed','input.received':'User task','model.requested':'Model request','model.responded':'Model response','tool.requested':'Tool requested','tool.started':'Tool started','tool.completed':'Tool completed','artifact.diff':'File diff','test.evidence':'Test evidence','checkpoint.created':'Checkpoint','approval.requested':'Approval required','approval.resolved':'Approval resolved','error.tool':'Tool error','error.raised':'Run error','run.completed':'Model completed','run.finished':'Run finished'};const cls=t=>t.includes('approval')?'approval':t.includes('checkpoint')?'checkpoint':t.includes('tool')?'tool':t.includes('artifact')||t.includes('test')?'checkpoint':t.includes('error')?'error':t.includes('finished')||t.includes('completed')?'complete':'';const summary=e=>{const d=e.data||{};return d.name?d.name+' '+short(JSON.stringify(d.arguments||{}),62):d.content?short(d.content):d.message?short(d.message):d.checkpoint_id||d.result||short(JSON.stringify(d))};
async function api(url,opt={}){const r=await fetch(url,opt);const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||'Request failed');return d}function post(url,data){return api(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data||{})})}
async function load(){s.runs=await api('/api/runs');$('count').textContent=s.runs.length;renderRuns();renderSelectors();if(!s.run&&s.runs[0])selectRun(s.runs[0].run_id)}async function loadSkills(){s.skills=await api('/api/skills');renderSelectors()}function renderRuns(){const t=$('runs');if(!s.runs.length){t.innerHTML='<div class="empty">No runs.</div>';return}t.innerHTML=s.runs.map(r=>`<button class="run ${s.run&&s.run.run_id===r.run_id?'active':''}" data-run="${esc(r.run_id)}"><div class="line"><span class="run-name">${esc(short(r.task,30))}</span><span class="badge ${esc(r.status)}">${esc(r.status)}</span></div><div class="sub">${esc(r.model)} · ${r.event_count} events</div></button>`).join('');t.querySelectorAll('[data-run]').forEach(b=>b.onclick=()=>selectRun(b.dataset.run))}function renderSelectors(){const opts=s.runs.map(r=>`<option value="${esc(r.run_id)}">${esc(short(r.task,28))}</option>`).join('');$('compareSelect').innerHTML='<option value="">Compare with...</option>'+opts;const skills=s.skills||[];$('skillSelect').innerHTML='<option value="">Auto skill</option>'+skills.filter(x=>x.status==='active').map(x=>`<option value="${esc(x.name)}">${esc(x.name)}</option>`).join('')}
async function selectRun(id){if(s.stream){s.stream.close();s.stream=null}s.run=await api('/api/runs/'+encodeURIComponent(id));s.event=s.run.events.at(-1)||null;renderRuns();renderRun();renderInspector();if(s.run.status==='running')openStream(id,(s.run.events.at(-1)||{sequence:0}).sequence)}function openStream(id,after){s.stream=new EventSource('/api/runs/'+encodeURIComponent(id)+'/events?after='+after);s.stream.addEventListener('trace',e=>{const event=JSON.parse(e.data);if(!s.run||s.run.run_id!==id)return;s.run.events.push(event);s.event=event;if(event.type==='run.finished'){s.run.status=event.data.status;s.stream.close();s.stream=null;load()}renderRun();renderInspector()});s.stream.onerror=()=>{if(s.run&&s.run.status!=='running')s.stream.close()}}
function renderRun(){const r=s.run;if(!r)return;const usage=r.usage||{};const cost=usage.estimated_cost_usd==null?'-':'$'+Number(usage.estimated_cost_usd).toFixed(4);$('title').textContent=r.task;$('summary').innerHTML=[['Status',r.status],['Events',r.events.length],['Skill',r.skill||'none'],['Cost',cost]].map(x=>`<div class="metric"><label>${x[0]}</label><strong>${esc(x[1])}</strong></div>`).join('');$('timeline').innerHTML=r.events.map(e=>`<div class="event ${cls(e.type)} ${s.event&&s.event.sequence===e.sequence?'active':''}" data-event="${e.sequence}"><div class="dot">${e.sequence}</div><div><div class="event-title">${esc(labels[e.type]||e.type)}</div><div class="event-summary">${esc(summary(e))}</div></div><div class="event-time">${esc((e.timestamp||'').slice(11,23))}</div></div>`).join('');$('timeline').querySelectorAll('[data-event]').forEach(n=>n.onclick=()=>{s.event=r.events.find(e=>e.sequence===Number(n.dataset.event));renderRun();renderInspector()})}
function renderInspector(){const e=s.event;if(!e){$('inspector').innerHTML='<div class="empty">Select an event.</div>';return}const d=e.data||{},out=d.diff||d.result||d.output||'',label=d.diff?'Diff':d.output?'Output':d.result?'Result':'';let action='';if(e.type==='approval.requested')action=`<div class="approval-box"><strong>${esc(d.name)} requires approval</strong><div class="actions"><button class="primary" onclick="decide('${esc(d.approval_id)}',true)">Approve</button><button class="danger" onclick="decide('${esc(d.approval_id)}',false)">Reject</button></div></div>`;if(e.type==='checkpoint.created')action=`<div class="actions"><button class="primary" onclick="forkRun('${esc(d.checkpoint_id)}')">Fork from checkpoint</button></div>`;$('step').textContent='#'+e.sequence;$('inspector').innerHTML=`<h2 class="detail-title">${esc(labels[e.type]||e.type)}</h2><div class="meta">${esc(e.timestamp)}</div>${action}${d.name?`<div class="notice">Tool: <strong>${esc(d.name)}</strong>${d.duration_ms!=null?' · '+esc(d.duration_ms)+' ms':''}</div>`:''}<span class="label">Event data</span><pre>${esc(JSON.stringify(d,null,2))}</pre>${out?`<span class="label">${label}</span><pre class="${d.diff?'diff':''}">${esc(out)}</pre>`:''}`}
async function start(path,data,label){$('status').textContent=label+'...';try{const r=await post(path,data);await load();await selectRun(r.run_id);$('status').textContent=label+' started.'}catch(e){$('status').textContent=e.message}}async function decide(id,approved){try{await post('/api/runs/'+s.run.run_id+'/approve',{approval_id:id,approved});$('status').textContent=approved?'Approved.':'Rejected.'}catch(e){$('status').textContent=e.message}}async function forkRun(cp){try{const model=prompt('Optional model name for this branch:','')||undefined;const r=await post('/api/runs/'+s.run.run_id+'/fork',{checkpoint_id:cp,model});await load();selectRun(r.run_id)}catch(e){$('status').textContent=e.message}}
async function compare(){const other=$('compareSelect').value;if(!s.run||!other){$('status').textContent='Select a run to compare.';return}try{const d=await api('/api/compare?left='+encodeURIComponent(s.run.run_id)+'&right='+encodeURIComponent(other));openDialog(`<div class="dialog-head"><h2>Run comparison</h2><button onclick="closeDialog()">Close</button></div><div class="compare">${compareSide('Selected',d.left,d.left_metrics)}${compareSide('Other',d.right,d.right_metrics)}</div>`)}catch(e){$('status').textContent=e.message}}function compareSide(title,r,m){return `<section><span class="label">${title}</span><h3>${esc(short(r.task,60))}</h3><div class="meta">${esc(r.model)} · ${esc(r.status)}</div><pre>${esc(JSON.stringify(m,null,2))}</pre><span class="label">Final result</span><pre>${esc(r.result||r.error||'Running')}</pre></section>`}
function openDialog(content){$('dialog').innerHTML=content;$('overlay').classList.add('open')}function closeDialog(){$('overlay').classList.remove('open')}async function skills(){await loadSkills();const list=s.skills;const rows=list.map(x=>`<div class="skill"><strong>${esc(x.name)}</strong> <span class="badge ${x.status==='active'?'completed':'running'}">${esc(x.status)}</span><div class="sub">${esc(x.description)}</div>${x.origin==='trajectory-learner'?`<div class="sub">learned from ${x.evidence_run_ids.length} successful runs</div>`:''}${x.status!=='active'?`<div class="actions"><button onclick="activateSkill('${esc(x.name)}')">Activate</button></div>`:''}</div>`).join('')||'<div class="empty">No Skills.</div>';openDialog(`<div class="dialog-head"><h2>Skill registry</h2><div class="actions"><button onclick="learnSkills()">Learn from runs</button><button onclick="closeDialog()">Close</button></div></div><div class="skill-list">${rows}</div><form id="skillForm"><div class="form-grid"><input name="name" placeholder="skill name" required><input name="triggers" placeholder="triggers, comma separated"><input class="wide" name="description" placeholder="description"><textarea class="wide" name="instructions" placeholder="instructions" required></textarea><input name="tools" placeholder="allowed tools, comma separated" required><input name="verification" placeholder="verification command or criteria"><button class="primary" type="submit">Create draft</button></div></form>`);$('skillForm').onsubmit=async e=>{e.preventDefault();const f=new FormData(e.target);try{await post('/api/skills',{name:f.get('name'),description:f.get('description'),triggers:String(f.get('triggers')).split(',').map(x=>x.trim()).filter(Boolean),instructions:f.get('instructions'),allowed_tools:String(f.get('tools')).split(',').map(x=>x.trim()).filter(Boolean),verification:f.get('verification')});await skills();await load()}catch(err){$('status').textContent=err.message}}}async function activateSkill(name){try{await post('/api/skills/'+encodeURIComponent(name)+'/activate',{});await skills();await load()}catch(e){$('status').textContent=e.message}}async function learnSkills(){try{const drafts=await post('/api/skills/learn',{});$('status').textContent=drafts.length?`Created ${drafts.length} Skill draft(s).`:'No repeated successful run pattern yet.';await skills();await load()}catch(e){$('status').textContent=e.message}}
$('refreshButton').onclick=()=>load();$('demo').onclick=()=>start('/api/demo',{},'Offline demo');$('run').onclick=()=>{const task=$('task').value.trim();if(!task){$('status').textContent='Enter a task first.';return}start('/api/runs',{task,skill:$('skillSelect').value||null},'Live task')};$('compareButton').onclick=compare;$('skillsButton').onclick=skills;$('overlay').onclick=e=>{if(e.target===$('overlay'))closeDialog()};load().then(loadSkills).catch(e=>{$('status').textContent=e.message});
</script></body></html>"""


class _Handler(BaseHTTPRequestHandler):
    manager: RunManager

    def do_GET(self):
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/":
                return self._send_html(_APP_HTML)
            if parsed.path == "/api/runs":
                return self._send_json(self.manager.list())
            if parsed.path == "/api/skills":
                return self._send_json(self.manager.runner.skills.list())
            if parsed.path == "/api/adapters":
                return self._send_json(self.manager.runner.adapters.list())
            if parsed.path == "/api/compare":
                query = parse_qs(parsed.query)
                return self._send_json(self.manager.compare(query.get("left", [""])[0], query.get("right", [""])[0]))
            if parsed.path.endswith("/events") and parsed.path.startswith("/api/runs/"):
                run_id = unquote(parsed.path.split("/")[3])
                after = int(parse_qs(parsed.query).get("after", ["0"])[0])
                return self._send_sse(run_id, after)
            if parsed.path.startswith("/api/runs/"):
                run_id = unquote(parsed.path.rsplit("/", 1)[-1])
                run = self.manager.get(run_id)
                return self._send_json(run if run else {"error": "Run not found"}, HTTPStatus.OK if run else HTTPStatus.NOT_FOUND)
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        except (ValueError, BrokenPipeError, ConnectionResetError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            data = self._read_json()
            if parsed.path == "/api/demo":
                return self._send_json(self.manager.start_demo().to_dict(), HTTPStatus.CREATED)
            if parsed.path == "/api/runs":
                task = str(data.get("task", "")).strip()
                if not task:
                    raise ValueError("Task is required")
                return self._send_json(self.manager.start_live(task, skill_name=data.get("skill")).to_dict(), HTTPStatus.CREATED)
            if parsed.path == "/api/skills":
                skill = Skill.from_dict(data)
                return self._send_json(self.manager.runner.skills.save(skill).to_dict(), HTTPStatus.CREATED)
            if parsed.path == "/api/skills/learn":
                return self._send_json(self.manager.learn_skills(), HTTPStatus.CREATED)
            if parsed.path.startswith("/api/skills/") and parsed.path.endswith("/activate"):
                name = unquote(parsed.path.split("/")[3])
                return self._send_json(self.manager.runner.skills.activate(name).to_dict())
            if parsed.path.startswith("/api/runs/") and parsed.path.endswith("/approve"):
                run_id = unquote(parsed.path.split("/")[3])
                self.manager.decide(run_id, str(data["approval_id"]), bool(data.get("approved")))
                return self._send_json({"ok": True})
            if parsed.path.startswith("/api/runs/") and parsed.path.endswith("/fork"):
                run_id = unquote(parsed.path.split("/")[3])
                return self._send_json(self.manager.fork(run_id, str(data["checkpoint_id"]), data.get("model")).to_dict(), HTTPStatus.CREATED)
            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as exc:  # noqa: BLE001 - the local UI needs actionable failures
            self._send_json({"error": f"{type(exc).__name__}: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def _send_sse(self, run_id: str, after: int):
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        for event in self.manager.stream(run_id, after):
            payload = json.dumps(event, ensure_ascii=False)
            self.wfile.write(f"event: trace\ndata: {payload}\n\n".encode())
            self.wfile.flush()

    def _read_json(self) -> dict[str, Any]:
        size = int(self.headers.get("Content-Length", "0"))
        if size > 65_536:
            raise ValueError("Request body is too large")
        return json.loads(self.rfile.read(size) or b"{}")

    def _send_html(self, content: str):
        body = content.encode("utf-8")
        self.send_response(HTTPStatus.OK); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def _send_json(self, data: Any, status: HTTPStatus = HTTPStatus.OK):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def log_message(self, _format, *_args):
        return


def serve(host: str = "127.0.0.1", port: int = 8765, store: TraceStore | None = None):
    manager = RunManager(AgentLabRunner(store))
    handler = type("AgentLabHandler", (_Handler,), {"manager": manager})
    server = ThreadingHTTPServer((host, port), handler)
    print(f"AgentLab running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main():
    parser = argparse.ArgumentParser(prog="corecoder-lab", description="Run the local CoreCoder AgentLab console.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--trace-dir")
    args = parser.parse_args()
    serve(args.host, args.port, TraceStore(args.trace_dir) if args.trace_dir else None)


if __name__ == "__main__":
    main()
