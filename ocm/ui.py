"""Single page web UI. No build step, no external assets."""

UI = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Open Context Memory</title>
<style>
:root{color-scheme:dark;--bg:#0d1117;--card:#161b22;--line:#30363d;--text:#e6edf3;
--muted:#8b949e;--accent:#238636;--accent2:#1f6feb}
*{box-sizing:border-box}body{font-family:system-ui,-apple-system,sans-serif;max-width:980px;
margin:32px auto;padding:0 16px;background:var(--bg);color:var(--text);line-height:1.45}
h1{margin-bottom:4px}h3{margin:0 0 10px}small,.muted{color:var(--muted)}
input,textarea,select{padding:9px;margin:4px 0;border-radius:8px;border:1px solid var(--line);
background:var(--card);color:var(--text);width:100%}
button{background:var(--accent);color:#fff;border:0;cursor:pointer;width:auto;
padding:9px 16px;border-radius:8px;margin:4px 4px 4px 0}
button.secondary{background:var(--accent2)}button.ghost{background:transparent;
border:1px solid var(--line);color:var(--text)}
.card{border:1px solid var(--line);border-radius:12px;padding:16px;margin:12px 0;background:var(--card)}
.row{display:flex;gap:8px;flex-wrap:wrap}.row>*{flex:1;min-width:140px}
.badge{display:inline-block;border:1px solid var(--line);border-radius:999px;
padding:1px 9px;font-size:12px;margin-right:6px;color:var(--muted)}
pre{white-space:pre-wrap;word-break:break-word;background:#010409;border-radius:8px;padding:12px}
a{color:#58a6ff}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.stat{border:1px solid var(--line);border-radius:12px;padding:14px}.stat b{font-size:26px;display:block}
</style></head><body>
<h1>One memory for your agents and your team</h1>
<p class="muted">Engines hold typed memories. Agents save through MCP or HTTP,
people read the same memory here. Search mixes keywords and meaning, answers name sources.</p>

<div class="grid" id="stats"></div>

<div class="card"><h3>Ask</h3>
<div class="row"><input id="q" placeholder="What did we decide about...">
<input id="qe" placeholder="Engine (optional)"></div>
<button onclick="ask()">Ask</button>
<button class="secondary" onclick="search()">Search</button>
<button class="ghost" onclick="brief()">Session brief</button>
<button class="ghost" onclick="digest()">Digest</button>
<pre id="out">Ask a question, or search with type:decision tag:billing -old &quot;exact phrase&quot;</pre></div>

<div class="card"><h3>New engine</h3>
<div class="row"><input id="en" placeholder="Engine name">
<input id="ep" placeholder="What is it for?"></div>
<button onclick="post('/api/engines',{name:en.value,purpose:ep.value})">Create engine</button></div>

<div class="card"><h3>Save a memory</h3>
<div class="row"><input id="me" placeholder="Engine"><input id="mt" placeholder="Title"></div>
<div class="row"><select id="my"><option>decision</option><option>note</option>
<option>person</option><option>customer</option><option>task</option><option>fact</option>
<option>file</option></select>
<input id="mtags" placeholder="Tags, comma separated">
<input id="mby" placeholder="Your name"></div>
<textarea id="mb" rows="4" placeholder="Body"></textarea>
<button onclick="saveMemory()">Save</button></div>

<div class="card"><h3>Import and export</h3>
<div class="row"><input id="ie" placeholder="Engine">
<input id="ifile" type="file"></div>
<button onclick="importFile()">Import file</button>
<button class="ghost" onclick="downloadExport('zip')">Export ZIP</button>
<button class="ghost" onclick="downloadExport('md')">Export Markdown</button>
<button class="ghost" onclick="downloadExport('csv')">Export CSV</button>
<button class="ghost" onclick="downloadExport('json')">Export JSON</button></div>

<div id="list"></div>
<script>
const $=id=>document.getElementById(id);
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
async function api(u,opts){let r=await fetch(u,opts);let d=await r.json().catch(()=>({}));
 if(!r.ok)throw new Error(d.error||r.status);return d}
async function post(u,b){try{await api(u,{method:'POST',headers:{'Content-Type':'application/json'},
 body:JSON.stringify(b)});load()}catch(e){$('out').textContent=e.message}}
async function saveMemory(){post('/api/memories',{engine:$('me').value,title:$('mt').value,
 body:$('mb').value,type:$('my').value,saved_by:$('mby').value||'web',tool:'web ui',
 tags:$('mtags').value.split(',').map(s=>s.trim()).filter(Boolean)})}
async function ask(){try{let d=await api('/api/ask?q='+encodeURIComponent($('q').value)+
 ($('qe').value?'&engine='+encodeURIComponent($('qe').value):''));
 $('out').textContent=d.answer+'\\n\\nSources: '+d.sources.map(s=>s.title+' ('+s.engine+')').join(', ')
 }catch(e){$('out').textContent=e.message}}
async function search(){try{let d=await api('/api/search?q='+encodeURIComponent($('q').value)+
 ($('qe').value?'&engine='+encodeURIComponent($('qe').value):''));
 $('out').textContent=d.map(m=>'['+m.type+'] '+m.title+'  score '+m.score+'\\n'+(m.snippet||m.body)).join('\\n\\n')
 ||'No matches'}catch(e){$('out').textContent=e.message}}
async function brief(){let e=$('qe').value||$('me').value;if(!e)return $('out').textContent='Type an engine name first';
 $('out').textContent=JSON.stringify(await api('/api/brief?engine='+encodeURIComponent(e)),null,2)}
async function digest(){let e=$('qe').value||$('me').value;if(!e)return $('out').textContent='Type an engine name first';
 let d=await api('/api/digest?engine='+encodeURIComponent(e));$('out').textContent=d.text}
async function flag(id,body){await post('/api/flags',{id,...body})}
async function importFile(){let f=$('ifile').files[0];if(!f||!$('ie').value)
 return $('out').textContent='Choose a file and engine';
 let buf=await f.arrayBuffer();
 let url=f.name.endsWith('.zip')?'/api/import-zip?engine='+encodeURIComponent($('ie').value)
  :'/api/import?engine='+encodeURIComponent($('ie').value)+'&filename='+encodeURIComponent(f.name);
 let d=await api(url,{method:'POST',body:buf});$('out').textContent=JSON.stringify(d);load()}
function downloadExport(fmt){let e=$('ie').value||$('qe').value||$('me').value;
 if(!e)return $('out').textContent='Type an engine name first';
 location.href='/api/export?format='+fmt+'&engine='+encodeURIComponent(e)}
async function load(){
 let s=await api('/api/stats');
 $('stats').innerHTML=[['Engines',s.engines],['Memories',s.memories],['Pinned',s.pinned],
  ['Links',s.links],['Connections',s.connections]].map(
  x=>'<div class="stat"><b>'+x[1]+'</b><small>'+x[0]+'</small></div>').join('');
 let es=await api('/api/engines'),ms=await api('/api/memories?limit=50');
 $('list').innerHTML='<h3>Engines</h3>'+es.map(e=>'<div class="card"><b>'+esc(e.name)+
  '</b> <span class="badge">'+e.memories+' memories</span><br><small>'+esc(e.purpose)+'</small></div>').join('')
 +'<h3>Memories</h3>'+ms.map(m=>'<div class="card"><b>['+esc(m.type)+'] '+esc(m.title)+'</b> '+
  (m.pinned?'<span class="badge">pinned</span>':'')+
  '<small>'+esc(m.engine)+' · '+esc(m.saved_by)+' via '+esc(m.tool)+'</small><p>'+esc(m.body)+'</p>'+
  (m.tags||[]).map(t=>'<span class="badge">'+esc(t)+'</span>').join('')+
  '<br><button class="ghost" onclick="flag('+m.id+',{pinned:'+(!m.pinned)+' })">'+
  (m.pinned?'Unpin':'Pin')+'</button>'+
  '<button class="ghost" onclick="flag('+m.id+',{archived:true})">Archive</button></div>').join('');
}
load().catch(e=>$('out').textContent=e.message);
</script></body></html>
"""
