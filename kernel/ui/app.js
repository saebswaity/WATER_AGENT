/* Water Container — UI Logic */

// ── DOM refs ──────────────────────────────────────
const out = document.getElementById('output');
const inp = document.getElementById('input');
const fileInput = document.getElementById('file-input');
const stConv = document.getElementById('st-conv');
const stCtx = document.getElementById('st-ctx');
const stCellEl = document.getElementById('st-cell');
const stModelEl = document.getElementById('st-model');
const cellTabsEl = document.getElementById('cell-tabs');
const cmdMenu = document.getElementById('cmd-menu');
const fileBrowser = document.getElementById('file-browser');
const inputArea = document.getElementById('input-area');
const fbListEl = document.getElementById('fb-list');
const fbPathEl = document.getElementById('fb-path');
const fbPreviewEl = document.getElementById('fb-preview');

// ── State ─────────────────────────────────────────
function lsGet(k,d){try{const v=localStorage.getItem(k);return v!==null?v:d;}catch(e){return d;}}
function lsGetJSON(k,d){try{return JSON.parse(localStorage.getItem(k))||d;}catch(e){return d;}}
function lsSet(k,v){try{localStorage.setItem(k,typeof v==='string'?v:JSON.stringify(v));}catch(e){}}

let convId = lsGet('water_conv_id', null);
let cmdHistory = lsGetJSON('water_history', []);
let chatLog = lsGetJSON('water_chatlog', []);
let currentModel = lsGet('water_model', null);
let currentCell = lsGet('water_cell', 'water');
let availableCells = [];
let histIdx = -1;
let filesMode = false;
let cellConvs = lsGetJSON('water_cell_convs', {});
let cellLogs = lsGetJSON('water_cell_logs', {});
let menuItems = [], menuIdx = -1;
let fbCurrentPath = '', fbSelectedFile = null, fbFocusIdx = -1;

const spin = ['⠋','⠙','⠹','⠸','⠼','⠴','⠦','⠧','⠇','⠏'];

const MODELS = [
  {id:'google/gemini-3-flash-preview', name:'Gemini 3 Flash', ctx:'1M', default:true},
  {id:'minimax/minimax-m2.5', name:'MiniMax M2.5', ctx:'196k'},
];

const COMMANDS = [
  {cmd:'/clear', desc:'Start new conversation'},
  {cmd:'/compact', desc:'Trim chat log to last 10'},
  {cmd:'/cell', desc:'Switch active cell agent'},
  {cmd:'/cells', desc:'List available cells'},
  {cmd:'/model', desc:'Switch LLM model'},
  {cmd:'/models', desc:'List available models'},
  {cmd:'/memory', desc:'Show saved memories'},
];

// ── Helpers ───────────────────────────────────────
function escapeHtml(s){return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
function addSys(text){const d=document.createElement('div');d.className='sys';d.textContent=text;out.appendChild(d);scroll();}
function scroll(){out.scrollTop=out.scrollHeight;}
function copyBlock(btn){const c=btn.closest('.block').querySelector('.cell-msg');navigator.clipboard.writeText(c?c.textContent:'');btn.textContent='copied!';setTimeout(()=>btn.textContent='copy',1500);}
function toggleGuide(){const g=document.getElementById('guide');g.style.display=g.style.display==='block'?'none':'block';}

function updateCtx(ev){
  const pct=ev.percent||0, used=ev.used||0, limit=ev.limit||0;
  const usedK=used>=1000?(used/1000).toFixed(0)+'k':used;
  const limitK=limit>=1000000?(limit/1000000).toFixed(0)+'M':limit>=1000?(limit/1000).toFixed(0)+'k':limit;
  stCtx.textContent=`ctx: ${pct}% (${usedK}/${limitK})`;
  stCtx.style.color=pct>80?'#e74c3c':pct>50?'#e5c07b':'#98c379';
}

function updateModelDisplay(){
  const m=MODELS.find(m=>m.id===currentModel)||MODELS[0];
  stCellEl.textContent=currentCell||'water';
  stModelEl.textContent=m.name;
  stConv.textContent=convId||'new';
}

// ── Markdown rendering ────────────────────────────
function renderMarkdownStr(text){
  if(typeof marked!=='undefined'&&typeof DOMPurify!=='undefined')return DOMPurify.sanitize(marked.parse(text));
  return escapeHtml(text);
}

function renderMarkdown(el,text){
  if(typeof marked==='undefined'){el.textContent=text;return;}
  marked.setOptions({breaks:true,gfm:true,highlight:function(code,lang){if(typeof Prism!=='undefined'&&Prism.languages[lang])return Prism.highlight(code,Prism.languages[lang],lang);return code;}});
  el.innerHTML=typeof DOMPurify!=='undefined'?DOMPurify.sanitize(marked.parse(text)):marked.parse(text);
  // Copy buttons on code blocks
  el.querySelectorAll('pre').forEach(pre=>{if(!pre.querySelector('.copy-btn')){const btn=document.createElement('button');btn.className='copy-btn';btn.textContent='copy';btn.onclick=()=>{navigator.clipboard.writeText((pre.querySelector('code')||pre).textContent);btn.textContent='copied!';setTimeout(()=>btn.textContent='copy',1500);};pre.style.position='relative';pre.appendChild(btn);}});
  // Auto-link /p/ paths and URLs
  el.querySelectorAll('p,li,td').forEach(node=>{
    if(node.querySelector('a,code,pre'))return;
    node.innerHTML=node.innerHTML.replace(/\/p\/[\w\-\.\/]+/g,m=>`<a href="${m}" target="_blank" style="color:#a78bfa;text-decoration:underline">${m}</a>`);
  });
  el.querySelectorAll('p,li,td').forEach(node=>{
    if(node.querySelector('a'))return;
    node.innerHTML=node.innerHTML.replace(/(https?:\/\/[^\s<]+)/g,m=>`<a href="${m}" target="_blank" rel="noopener" style="color:#a78bfa;text-decoration:underline">${m}</a>`);
  });
}

// ── Cell tabs ─────────────────────────────────────
async function loadCells(){
  try{const r=await fetch('/cells');availableCells=await r.json();}
  catch(e){availableCells=[{id:'water',name:'water',purpose:'default'}];}
  renderCellTabs();
}

function renderCellTabs(){
  cellTabsEl.innerHTML='';
  availableCells.forEach(c=>{
    const tab=document.createElement('div');
    tab.className='cell-tab'+(!filesMode&&c.id===currentCell?' active':'');
    tab.innerHTML=`<span class="tab-dot"></span>${c.name}`;
    tab.title=c.purpose;
    tab.addEventListener('click',()=>{if(filesMode){filesMode=false;showChat();}switchCell(c.id);});
    cellTabsEl.appendChild(tab);
  });
  const ftab=document.createElement('div');
  ftab.className='cell-tab files-tab'+(filesMode?' active':'');
  ftab.innerHTML='&#9776; files';
  ftab.title='Browse workspace files';
  ftab.addEventListener('click',()=>{filesMode=!filesMode;filesMode?showFiles():showChat();renderCellTabs();});
  cellTabsEl.appendChild(ftab);
}

function showFiles(){out.classList.add('hidden');inputArea.classList.add('hidden');fileBrowser.classList.add('active');fbNavigate('');}
function showChat(){fileBrowser.classList.remove('active');out.classList.remove('hidden');inputArea.classList.remove('hidden');}

function switchCell(cellId){
  if(cellId===currentCell)return;
  cellConvs[currentCell]=convId;cellLogs[currentCell]=chatLog;
  lsSet('water_cell_convs',cellConvs);lsSet('water_cell_logs',cellLogs);
  currentCell=cellId;lsSet('water_cell',currentCell);
  convId=cellConvs[cellId]||null;chatLog=cellLogs[cellId]||[];
  lsSet('water_conv_id',convId);lsSet('water_chatlog',chatLog);
  renderCellTabs();updateModelDisplay();
  stCtx.textContent='ctx: —';stCtx.style.color='#7a8a9e';
  restoreChatLog();
}

function restoreChatLog(){
  out.innerHTML='';
  if(!chatLog||chatLog.length===0){addSys(`${currentCell} — ready`);addSys('\u00a0');return;}
  chatLog.forEach(entry=>{
    const block=document.createElement('div');block.className='block';
    let html=`<div class="user-msg">&gt; ${escapeHtml(entry.user)}</div>`;
    if(entry.tools)entry.tools.forEach(t=>{html+=`<div class="tool-line tool-done"><span class="check">✓</span> ${escapeHtml(t)}</div>`;});
    html+=`<div class="cell-msg">${renderMarkdownStr(entry.reply||'')}</div>`;
    block.innerHTML=html;out.appendChild(block);
  });
  scroll();
}

// ── Command menu ──────────────────────────────────
function showMenu(filter){
  let html='';menuItems=[];
  if(filter.startsWith('/cell ')||filter==='/cell'||filter==='/cells'){
    html+='<div class="cmd-section">Cells</div>';
    const q=filter.replace('/cell ','').replace('/cell','').replace('/cells','').toLowerCase();
    availableCells.forEach(c=>{
      if(!q||c.id.toLowerCase().includes(q)||c.name.toLowerCase().includes(q)){
        const active=currentCell===c.id?' ★':'';
        html+=`<div class="cmd-item model-item" data-value="/cell ${c.id}"><span class="cmd-name">${c.name}${active}</span><span class="cmd-desc">${c.purpose.slice(0,50)}</span></div>`;
        menuItems.push(`/cell ${c.id}`);
      }
    });
  }else if(filter.startsWith('/model ')||filter==='/model'||filter==='/models'){
    html+='<div class="cmd-section">Models</div>';
    const q=filter.replace('/model ','').replace('/model','').replace('/models','').toLowerCase();
    MODELS.forEach(m=>{
      if(!q||m.name.toLowerCase().includes(q)||m.id.toLowerCase().includes(q)){
        const active=(currentModel||MODELS[0].id)===m.id?' ★':'';
        html+=`<div class="cmd-item model-item" data-value="/model ${m.id}"><span class="cmd-name">${m.name}${active}</span><span class="cmd-desc">${m.ctx} ctx</span></div>`;
        menuItems.push(`/model ${m.id}`);
      }
    });
  }else{
    html+='<div class="cmd-section">Commands</div>';
    const q=filter.slice(1).toLowerCase();
    COMMANDS.forEach(c=>{
      if(!q||c.cmd.toLowerCase().includes(q)){
        html+=`<div class="cmd-item" data-value="${c.cmd}"><span class="cmd-name">${c.cmd}</span><span class="cmd-desc">${c.desc}</span></div>`;
        menuItems.push(c.cmd);
      }
    });
  }
  if(menuItems.length===0){cmdMenu.style.display='none';return;}
  cmdMenu.innerHTML=html;cmdMenu.style.display='block';menuIdx=-1;
  cmdMenu.querySelectorAll('.cmd-item').forEach((el,i)=>{
    el.addEventListener('click',()=>{selectMenuItem(i);});
    el.addEventListener('mouseenter',()=>{cmdMenu.querySelectorAll('.cmd-item').forEach(e=>e.classList.remove('active'));el.classList.add('active');menuIdx=i;});
  });
}
function hideMenu(){cmdMenu.style.display='none';menuItems=[];menuIdx=-1;}
function selectMenuItem(idx){
  if(idx>=0&&idx<menuItems.length){
    const val=menuItems[idx];
    if(val.startsWith('/model ')&&val.split(' ').length>1&&val!=='/model'){inp.value=val;hideMenu();send();}
    else{inp.value=val+' ';hideMenu();inp.focus();}
  }
}
function highlightMenu(){cmdMenu.querySelectorAll('.cmd-item').forEach((el,i)=>{el.classList.toggle('active',i===menuIdx);});}

// ── File browser ──────────────────────────────────
async function fbNavigate(path){
  fbCurrentPath=path;fbSelectedFile=null;fbFocusIdx=-1;
  fbPreviewEl.innerHTML='<div class="fb-preview-empty">&#9783;</div>';
  const parts=path?path.split('/'):[];
  let bc='<span onclick="fbNavigate(\'\')">workspace</span>';
  let cumPath='';
  parts.forEach((p,i)=>{cumPath+=(i>0?'/':'')+p;const cp=cumPath;bc+=`<span class="sep">/</span><span onclick="fbNavigate('${cp}')">${p}</span>`;});
  fbPathEl.innerHTML=bc;
  try{
    const url=path?`/ls/${path}`:'/ls';
    const r=await fetch(url);
    if(!r.ok){fbListEl.innerHTML='<div style="color:#e74c3c;padding:16px">error loading</div>';return;}
    const items=await r.json();let html='';
    if(path){const parent=path.includes('/')?path.substring(0,path.lastIndexOf('/')):'';
      html+=`<div class="fb-row fb-dir" onclick="fbNavigate('${parent}')"><span class="fb-icon" style="color:#555">&#8617;</span><span class="fb-name" style="color:#555">..</span><span class="fb-meta"></span></div>`;}
    items.forEach(item=>{
      const cls=item.is_dir?'fb-dir':'fb-file';
      const click=item.is_dir?`onclick="fbNavigate('${item.path}')"`:`onclick="fbSelect(this,'${item.path}','${item.ext||''}',${item.size})"`;
      const meta=item.is_dir?'':fbFormatSize(item.size);
      const icon=item.is_dir?'&#9656;':fbFileIcon(item.ext||'');
      html+=`<div class="fb-row ${cls}" ${click}><span class="fb-icon">${icon}</span><span class="fb-name">${escapeHtml(item.name)}</span><span class="fb-meta">${meta}</span></div>`;
    });
    if(items.length===0)html='<div style="color:#222;padding:16px;text-align:center">empty directory</div>';
    fbListEl.innerHTML=html;
  }catch(e){fbListEl.innerHTML=`<div style="color:#e74c3c;padding:16px">${e.message}</div>`;}
}

async function fbSelect(el,path,ext,size){
  fbListEl.querySelectorAll('.fb-row').forEach(r=>r.classList.remove('selected'));
  el.classList.add('selected');fbSelectedFile=path;
  const url=`/f/${path}`;const fname=path.split('/').pop();
  const imgExts=['.png','.jpg','.jpeg','.gif','.svg','.webp','.ico','.bmp'];
  const textExts=['.txt','.md','.py','.js','.html','.css','.json','.yaml','.yml','.sh','.csv','.xml','.toml','.jsonl','.log','.env'];
  const langMap={'.py':'python','.js':'javascript','.html':'markup','.css':'css','.json':'json','.sh':'bash','.yaml':'yaml','.yml':'yaml'};
  const actions=`<div class="fb-preview-header"><span class="fb-pname" title="${path}">${fname} <span style="color:#333;font-size:10px">${fbFormatSize(size)}</span></span><div class="fb-pactions"><button onclick="navigator.clipboard.writeText('/f/${path}');this.textContent='copied!';setTimeout(()=>this.textContent='path',800)">path</button><a href="${url}" target="_blank">open</a><a href="${url}" download="${fname}">dl</a></div></div>`;
  if(imgExts.includes(ext)){
    fbPreviewEl.innerHTML=`${actions}<div class="fb-preview-content" style="display:flex;align-items:center;justify-content:center;background:#080808"><img class="fb-img" src="${url}" alt="${fname}" style="max-width:100%;max-height:calc(100vh - 180px)"></div>`;
  }else if(textExts.includes(ext)){
    try{const r=await fetch(url);const text=await r.text();
      const preview=text.length>8000?text.substring(0,8000)+'\n...(truncated)':text;
      const lang=langMap[ext]||'';
      let highlighted=escapeHtml(preview);
      if(lang&&typeof Prism!=='undefined'&&Prism.languages[lang])highlighted=Prism.highlight(preview,Prism.languages[lang],lang);
      fbPreviewEl.innerHTML=`${actions}<div class="fb-preview-content"><pre style="margin:0;background:#0a0a0a;padding:12px 16px;font-size:12px;line-height:1.5;overflow-x:auto"><code class="language-${lang}">${highlighted}</code></pre></div>`;
    }catch(e){fbPreviewEl.innerHTML=`${actions}<div class="fb-preview-content" style="color:#e74c3c;padding:16px">error loading</div>`;}
  }else if(ext==='.pdf'){
    fbPreviewEl.innerHTML=`${actions}<div class="fb-preview-content"><iframe src="${url}" style="width:100%;height:100%;border:none;background:#fff"></iframe></div>`;
  }else{
    fbPreviewEl.innerHTML=`${actions}<div class="fb-preview-content" style="display:flex;align-items:center;justify-content:center;color:#333;font-size:13px;padding:32px;text-align:center">no preview<br><a href="${url}" download="${fname}" style="color:#a78bfa;margin-top:8px;display:inline-block">download</a></div>`;
  }
}

function fbFileIcon(ext){
  const m={'.py':'py','.js':'js','.html':'<>','.css':'#','.json':'{}','.md':'md','.txt':'tx','.pdf':'■','.png':'■','.jpg':'■','.yaml':'::','.yml':'::','.sh':'$','.csv':','};
  return `<span style="font-size:9px;letter-spacing:-1px">${m[ext]||'·'}</span>`;
}
function fbFormatSize(bytes){
  if(bytes<1024)return bytes+' B';
  if(bytes<1024*1024)return(bytes/1024).toFixed(1)+' KB';
  return(bytes/(1024*1024)).toFixed(1)+' MB';
}

// ── File browser keyboard nav ─────────────────────
function fbGetRows(){return Array.from(fbListEl.querySelectorAll('.fb-row'));}
function fbFocus(idx){
  const rows=fbGetRows();if(rows.length===0)return;
  fbFocusIdx=Math.max(0,Math.min(idx,rows.length-1));
  rows.forEach((r,i)=>r.classList.toggle('selected',i===fbFocusIdx));
  rows[fbFocusIdx].scrollIntoView({block:'nearest'});
}

// ── Upload ────────────────────────────────────────
fileInput.addEventListener('change',async()=>{
  for(const file of fileInput.files){
    addSys(`Uploading: ${file.name} (${(file.size/1024).toFixed(1)}KB)`);
    const form=new FormData();form.append('file',file);
    try{const r=await fetch('/upload',{method:'POST',body:form});const data=await r.json();
      if(data.path){addSys('uploaded: '+data.path);inp.value=`I uploaded a file: ${data.path} (${file.name}, ${(file.size/1024).toFixed(1)}KB). Please acknowledge it.`;send();}
      else{addSys('Upload failed: '+(data.error||'unknown'));}
    }catch(e){addSys('Upload error: '+e.message);}
  }
  fileInput.value='';
});

// ── Components ────────────────────────────────────

function formatArgs(args){
  return Object.entries(args||{}).map(([k,v])=>{
    const s=JSON.stringify(v);
    return `${k}=${s.length>80?s.slice(0,77)+'...':s}`;
  }).join(', ');
}

function renderToolLine(ev, container, cellDiv, toolTimers){
  cellDiv.classList.remove('streaming');
  const toolEl=document.createElement('div');toolEl.className='tool-line expandable';
  const toolId='tool-'+ev.index;toolEl.id=toolId;
  const label=`${ev.tool}(${formatArgs(ev.args)})`;
  toolEl.innerHTML=`<span class="spinner">${spin[0]}</span> <span class="tool-label">${escapeHtml(label)}</span> <span class="elapsed">0.0s</span>`;
  // Result area (hidden until populated)
  const resultArea=document.createElement('div');resultArea.className='tool-result hidden';resultArea.id=toolId+'-result';
  toolEl.appendChild(resultArea);
  // Click to expand/collapse
  toolEl.addEventListener('click',(e)=>{
    if(e.target.closest('.tool-result'))return;
    resultArea.classList.toggle('hidden');scroll();
  });
  container.insertBefore(toolEl,cellDiv);
  let frame=0;const start=performance.now();
  toolTimers[toolId]=setInterval(()=>{frame=(frame+1)%spin.length;const el=document.getElementById(toolId);if(!el){clearInterval(toolTimers[toolId]);return;}el.querySelector('.spinner').textContent=spin[frame];el.querySelector('.elapsed').textContent=((performance.now()-start)/1000).toFixed(1)+'s';},80);
  scroll();
  return label;
}

function renderToolDone(ev, toolTimers){
  const toolId='tool-'+ev.index;
  if(toolTimers[toolId]){clearInterval(toolTimers[toolId]);delete toolTimers[toolId];}
  const el=document.getElementById(toolId);
  if(el){el.classList.add('tool-done');el.querySelector('.spinner').innerHTML='<span class="check">✓</span>';}
}

function renderToolResult(ev){
  const toolId='tool-'+ev.index;
  const resultArea=document.getElementById(toolId+'-result');
  if(!resultArea)return;
  const preview=escapeHtml(ev.result||'').split('\n').slice(0,3).join('\n');
  const full=escapeHtml(ev.result||'');
  resultArea.innerHTML=`<pre class="tool-result-pre">${full}</pre>`;
  if(ev.truncated)resultArea.innerHTML+=`<span class="tool-result-truncated">...truncated</span>`;
}

function renderPhaseMarker(ev, container, cellDiv){
  const marker=document.createElement('div');marker.className='phase-marker';
  if(ev.phase==='pure'&&ev.count>1){
    marker.textContent=`── ${ev.count} tools (parallel) ──`;
  }else if(ev.phase==='impure'){
    marker.textContent=`── sequential ──`;
  }else return;
  container.insertBefore(marker,cellDiv);
}

function renderSubAgentStart(ev, container, cellDiv){
  const agentBlock=document.createElement('div');
  agentBlock.className='sub-agent-block';
  agentBlock.id='sub-agent-'+ev.index;
  const header=document.createElement('div');header.className='sub-agent-header';
  header.textContent=`┌─ sub-agent: ${(ev.task||'').slice(0,60)} (budget: ${ev.budget||'?'})`;
  agentBlock.appendChild(header);
  const body=document.createElement('div');body.className='sub-agent-body';
  agentBlock.appendChild(body);
  container.insertBefore(agentBlock,cellDiv);
  scroll();
}

function renderSubAgentEvent(ev){
  const agentBlock=document.getElementById('sub-agent-'+ev.index);
  if(!agentBlock)return;
  const body=agentBlock.querySelector('.sub-agent-body');
  if(!body)return;
  const inner=ev.event;
  if(inner.type==='action'){
    const line=document.createElement('div');line.className='tool-line sub-agent-tool';
    line.innerHTML=`<span class="check" style="color:#555">│</span> <span class="spinner">${spin[0]}</span> ${escapeHtml(inner.tool)}(${formatArgs(inner.args)})`;
    body.appendChild(line);
  }else if(inner.type==='tool_done'){
    const lines=body.querySelectorAll('.sub-agent-tool:not(.tool-done)');
    if(lines.length>0){const last=lines[lines.length-1];last.classList.add('tool-done');const sp=last.querySelector('.spinner');if(sp)sp.innerHTML='<span class="check">✓</span>';}
  }else if(inner.type==='token'){
    let textEl=body.querySelector('.sub-agent-text');
    if(!textEl){textEl=document.createElement('div');textEl.className='sub-agent-text';body.appendChild(textEl);}
    textEl.textContent+=inner.content;
  }
  scroll();
}

function renderSubAgentDone(ev){
  const agentBlock=document.getElementById('sub-agent-'+ev.index);
  if(!agentBlock){return;}
  const footer=document.createElement('div');footer.className='sub-agent-footer';
  footer.textContent='└──────────────────────────────────';
  agentBlock.appendChild(footer);
  // Make collapsible
  agentBlock.classList.add('sub-agent-done');
  const header=agentBlock.querySelector('.sub-agent-header');
  if(header){header.style.cursor='pointer';header.addEventListener('click',()=>{
    agentBlock.querySelector('.sub-agent-body').classList.toggle('hidden');
    agentBlock.querySelector('.sub-agent-footer').classList.toggle('hidden');
  });}
}

// ── Chat send ─────────────────────────────────────
async function send(){
  const text=inp.value.trim();if(!text)return;

  // Slash commands
  if(text==='/clear'){
    inp.value='';convId=null;chatLog=[];
    cellLogs[currentCell]=[];cellConvs[currentCell]=null;
    lsSet('water_cell_logs',cellLogs);lsSet('water_cell_convs',cellConvs);
    lsSet('water_conv_id',null);lsSet('water_chatlog',[]);
    out.innerHTML='';addSys(`${currentCell} — new conversation`);stConv.textContent='new';return;
  }
  if(text==='/compact'){inp.value='';if(chatLog.length>10){chatLog=chatLog.slice(-10);lsSet('water_chatlog',chatLog);}addSys('Compacted to last 10.');return;}
  if(text.startsWith('/model ')){inp.value='';const id=text.slice(7).trim();const f=MODELS.find(m=>m.id===id);
    if(f){currentModel=f.id;lsSet('water_model',currentModel);updateModelDisplay();addSys(`Model: ${f.name}`);}
    else addSys(`Unknown model. /models to list.`);return;}
  if(text==='/models'){inp.value='';const cur=currentModel||MODELS[0].id;addSys('Models:');MODELS.forEach(m=>{addSys(`  ${m.name} — ${m.ctx}${m.id===cur?' ★':''}`);});return;}
  if(text==='/memory'){inp.value='';inp.value='What do you remember about me? Use the recall tool.';send();return;}
  if(text.startsWith('/cell ')){inp.value='';const id=text.slice(6).trim();const f=availableCells.find(c=>c.id===id);
    if(f){currentCell=f.id;lsSet('water_cell',currentCell);convId=null;lsSet('water_conv_id',null);updateModelDisplay();addSys(`Cell: ${f.name} — ${f.purpose.slice(0,60)}`);}
    else addSys(`Unknown cell. /cells to list.`);return;}
  if(text==='/cells'){inp.value='';addSys('Cells:');availableCells.forEach(c=>{addSys(`  ${c.id}: ${c.purpose.slice(0,60)}${c.id===currentCell?' ★':''}`);});return;}

  cmdHistory.unshift(text);histIdx=-1;lsSet('water_history',cmdHistory.slice(0,50));
  inp.value='';inp.style.height='auto';inp.disabled=true;

  const block=document.createElement('div');block.className='block';
  const time=new Date().toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
  block.innerHTML=`<span class="block-time">${time}</span>`;
  const userDiv=document.createElement('div');userDiv.className='user-msg';userDiv.textContent='> '+text;block.appendChild(userDiv);
  const cellDiv=document.createElement('div');cellDiv.className='cell-msg streaming';block.appendChild(cellDiv);
  out.appendChild(block);scroll();

  let fullText='',toolTimers={},toolNames=[];
  let renderPending=false;
  const logEntry={user:text,tools:[],reply:''};

  function throttledRender(){
    if(renderPending)return;
    renderPending=true;
    requestAnimationFrame(()=>{renderMarkdown(cellDiv,fullText);scroll();renderPending=false;});
  }

  try{
    const url=`/stream?message=${encodeURIComponent(text)}${convId?'&conversation_id='+convId:''}${currentModel?'&model='+encodeURIComponent(currentModel):''}${currentCell?'&cell='+encodeURIComponent(currentCell):''}`;
    const source=new EventSource(url);
    source.onmessage=(e)=>{
      if(e.data==='[DONE]'){source.close();finish();return;}
      try{var ev=JSON.parse(e.data);}catch(err){return;}
      console.log('[sse]',performance.now().toFixed(0),ev.type,ev.index||'');
      try{
        if(ev.type==='conversation_id'){
          convId=ev.conversation_id;stConv.textContent=convId;
          lsSet('water_conv_id',convId);cellConvs[currentCell]=convId;lsSet('water_cell_convs',cellConvs);
        }
        else if(ev.type==='thinking'){
          cellDiv.classList.remove('streaming');
          let thinkEl=block.querySelector('.thinking-line');
          if(!thinkEl){thinkEl=document.createElement('div');thinkEl.className='thinking-line';block.insertBefore(thinkEl,cellDiv);}
          const preview=ev.preview||[];
          if(preview.length===0){
            thinkEl.innerHTML=`<span class="spinner">${spin[0]}</span> thinking...`;
          }else{
            const lines=preview.map(p=>{
              const name=escapeHtml(p.name||'...');
              const args=p.args?escapeHtml(p.args):'';
              return `<span class="think-tool">${name}</span>${args?'<span class="think-args">('+args+')</span>':''}`;
            }).join('<br>');
            thinkEl.innerHTML=`<span class="spinner">${spin[0]}</span> <div class="think-detail">preparing:<br>${lines}</div>`;
          }
          if(!thinkEl._timer){let f=0;thinkEl._timer=setInterval(()=>{f=(f+1)%spin.length;const s=thinkEl.querySelector('.spinner');if(s)s.textContent=spin[f];},80);}
          scroll();
        }
        else if(ev.type==='token'){
          if(!cellDiv.classList.contains('streaming'))cellDiv.classList.add('streaming');
          fullText+=ev.content;throttledRender();
        }
        else if(ev.type==='action'){
          // Remove thinking line when real actions start
          const thinkEl=block.querySelector('.thinking-line');
          if(thinkEl){if(thinkEl._timer)clearInterval(thinkEl._timer);thinkEl.remove();}

          // Inline tool rendering — exactly like old working code
          cellDiv.classList.remove('streaming');
          const toolEl=document.createElement('div');toolEl.className='tool-line';
          const toolId='tool-'+ev.index;toolEl.id=toolId;
          const argsStr=Object.entries(ev.args||{}).map(([k,v])=>`${k}=${JSON.stringify(v).slice(0,60)}`).join(', ');
          const label=`${ev.tool}(${argsStr})`;
          toolEl.innerHTML=`<span class="spinner">${spin[0]}</span> ${escapeHtml(label)} <span class="elapsed">0.0s</span>`;
          block.insertBefore(toolEl,cellDiv);toolNames.push(label);
          let frame=0;const start=performance.now();
          toolTimers[toolId]=setInterval(()=>{frame=(frame+1)%spin.length;const el=document.getElementById(toolId);if(!el){clearInterval(toolTimers[toolId]);return;}el.querySelector('.spinner').textContent=spin[frame];el.querySelector('.elapsed').textContent=((performance.now()-start)/1000).toFixed(1)+'s';},80);
          scroll();
        }
        else if(ev.type==='tool_done'){
          const toolId='tool-'+ev.index;
          if(toolTimers[toolId]){clearInterval(toolTimers[toolId]);delete toolTimers[toolId];}
          const el=document.getElementById(toolId);
          if(el){el.classList.add('tool-done');el.querySelector('.spinner').innerHTML='<span class="check">✓</span>';}
        }
        else if(ev.type==='tool_result'){
          const toolId='tool-'+ev.index;
          const el=document.getElementById(toolId);
          if(el&&ev.result){
            const preview=document.createElement('div');preview.className='tool-result-inline';
            preview.textContent=ev.result.slice(0,120).replace(/\n/g,' ')+(ev.result.length>120?'...':'');
            el.after(preview);
          }
        }
        else if(ev.type==='phase'){
          if(ev.phase==='pure'&&ev.count>1){
            const m=document.createElement('div');m.className='phase-marker';
            m.textContent=`── ${ev.count} tools (parallel) ──`;
            block.insertBefore(m,cellDiv);
          }else if(ev.phase==='impure'){
            const m=document.createElement('div');m.className='phase-marker';
            m.textContent=`── sequential ──`;
            block.insertBefore(m,cellDiv);
          }
        }
        else if(ev.type==='sub_agent_start'){
          renderSubAgentStart(ev,block,cellDiv);
        }
        else if(ev.type==='sub_agent_event'){
          renderSubAgentEvent(ev);
        }
        else if(ev.type==='context'){updateCtx(ev);}
        else if(ev.type==='done'){source.close();finish();}
        else if(ev.type==='error'){source.close();fullText+='\nerror: '+ev.content;renderMarkdown(cellDiv,fullText);finish();}
      }catch(renderErr){
        console.error('SSE event error:',ev.type,renderErr);
        addSys('⚠ UI error: '+renderErr.message+' (event: '+ev.type+')');
      }
    };
    source.onerror=()=>{source.close();if(fullText)fullText+='\n\n[connection lost]';else cellDiv.textContent='(connection error)';finish();};
  }catch(e){cellDiv.textContent='error: '+e.message;finish();}

  function finish(){
    for(const[id,timer]of Object.entries(toolTimers)){clearInterval(timer);const el=document.getElementById(id);if(el){el.classList.add('tool-done');el.querySelector('.spinner').innerHTML='<span class="check">✓</span>';}}
    // Close any open sub-agent blocks
    block.querySelectorAll('.sub-agent-block:not(.sub-agent-done)').forEach(ab=>{renderSubAgentDone({index:ab.id.replace('sub-agent-','')});});
    cellDiv.classList.remove('streaming');
    const actions=document.createElement('div');actions.className='block-actions';actions.innerHTML='<button onclick="copyBlock(this)">copy</button>';block.appendChild(actions);
    out.appendChild(document.createElement('div'));
    logEntry.tools=toolNames;logEntry.reply=fullText;
    chatLog.push(logEntry);if(chatLog.length>100)chatLog=chatLog.slice(-100);
    cellLogs[currentCell]=chatLog;cellConvs[currentCell]=convId;
    lsSet('water_cell_logs',cellLogs);lsSet('water_cell_convs',cellConvs);lsSet('water_chatlog',chatLog);
    inp.disabled=false;inp.focus();scroll();
  }
}

// ── Input events ──────────────────────────────────
inp.addEventListener('input',()=>{
  inp.style.height='auto';inp.style.height=Math.min(inp.scrollHeight,120)+'px';
  const v=inp.value;if(v.startsWith('/'))showMenu(v);else hideMenu();
});

inp.addEventListener('keydown',e=>{
  if(cmdMenu.style.display==='block'){
    if(e.key==='ArrowDown'){e.preventDefault();menuIdx=Math.min(menuIdx+1,menuItems.length-1);highlightMenu();return;}
    if(e.key==='ArrowUp'){e.preventDefault();menuIdx=Math.max(menuIdx-1,0);highlightMenu();return;}
    if((e.key==='Enter'||e.key==='Tab')&&menuIdx>=0){e.preventDefault();selectMenuItem(menuIdx);return;}
    if(e.key==='Escape'){e.preventDefault();hideMenu();return;}
  }
  if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();hideMenu();send();}
  else if(e.key==='ArrowUp'&&inp.value===''){e.preventDefault();if(histIdx<cmdHistory.length-1){histIdx++;inp.value=cmdHistory[histIdx];}}
  else if(e.key==='ArrowDown'&&histIdx>=0){e.preventDefault();histIdx--;inp.value=histIdx>=0?cmdHistory[histIdx]:'';}
  else if(e.key==='Escape')hideMenu();
});

// ── File browser keyboard ─────────────────────────
document.addEventListener('keydown',e=>{
  if(!filesMode)return;
  const rows=fbGetRows();if(rows.length===0)return;
  if(e.key==='ArrowDown'||e.key==='j'){e.preventDefault();fbFocus(fbFocusIdx+1);}
  else if(e.key==='ArrowUp'||e.key==='k'){e.preventDefault();fbFocus(fbFocusIdx-1);}
  else if(e.key==='Enter'||e.key==='l'){e.preventDefault();const row=rows[fbFocusIdx];if(row)row.click();}
  else if(e.key==='Backspace'||e.key==='h'){e.preventDefault();if(fbCurrentPath){const parent=fbCurrentPath.includes('/')?fbCurrentPath.substring(0,fbCurrentPath.lastIndexOf('/')):'';fbNavigate(parent);fbFocusIdx=0;}}
  else if(e.key==='Escape'){e.preventDefault();filesMode=false;showChat();renderCellTabs();}
});

// ── Init ──────────────────────────────────────────
console.log('[water-ui] app.js v3 loaded');
loadCells();
updateModelDisplay();
if(convId)stConv.textContent=convId;

window.addEventListener('DOMContentLoaded',()=>{
  if(cellLogs[currentCell]){chatLog=cellLogs[currentCell];convId=cellConvs[currentCell]||convId;}
  updateModelDisplay();restoreChatLog();
});
