'use strict';
const ic=n=>'<svg class="i" aria-hidden="true"><use href="#i-'+n+'"/></svg>';
// BountyPilot owns Mission truth. UI requests and stream handlers are scoped to a selection generation.
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const EVENT_LIMIT = 1200, TIMELINE_LIMIT = 120;
const views = {overview:'Overview',coverage:'Watchfloor',governance:'Authorization & scope',missions:'Missions',execution:'Execution','work-packages':'Work Packages',tasks:'Tasks',operations:'Decisions & activity',evidence:'Evidence',findings:'Findings',assurance:'Verification',reports:'Reports',control:'Operator chat',projects:'Program history','ai-tools':'Models & tools'};
let currentNavKey = 'coverage';
const activeStates = new Set(['BOOT','PREFLIGHT','SCOPE_VALIDATION','PLANNING','EXECUTING','EVIDENCE_PROCESSING','VERIFYING','REPLANNING']);
let mid = null, data = null, events = [], programs = [], newMode = true, currentView = 'coverage';
let ws = null, wsGeneration = 0, selectionGeneration = 0, viewGeneration = 0;
let wsReconnectTimer = null, wsWatchdog = null, reconnectAttempt = 0, lastWsMessageAt = 0;
let streamState = 'offline', eventCursor = 0, eventTotal = 0, renderQueued = false;
let runBusy = false, stopBusy = false, terminalBusy = false, indicatorBusy = null, programListBusy = null;
let systemCache = null, systemCacheMid = null, indicatorCache = null, indicatorCacheTs = 0;
let runtimeTimer = null, runtimeCache = null, historyReady = false, historyApplying = false;
let snapshotTimer = null, snapshotBusy = false, modalReturnFocus = null, modalType = null;
let assuranceCache = null, assuranceTab = 'investigations', timelineFilter = 'all';
// Pre-existing bug: used throughout renderConnectionPopover/showConnections
// (as a default-parameter read and as a direct argument) but never declared,
// so the very first click on the header Connections button threw
// "ReferenceError: connectionTab is not defined" before the popover could be
// un-hidden - every click silently did nothing.
let connectionTab = 'models';
let terminalResult=null, terminalDraft='';
// The terminal defaults to a read-only live feed of what BountyPilot itself
// is executing - that is the actual day-to-day use of this panel. Manual
// command entry (a real capability: it runs directly on the Kali host) stays
// available but off by default, behind one explicit click, so it is there
// for the moments it is actually needed (e.g. a mission stuck waiting on the
// model) without inviting accidental use the rest of the time. Persisted per
// browser, not per mission, since it is an operator preference.
let terminalManualMode=localStorage.getItem('bp-terminal-manual')==='1';
let historyCursor = 0, historyMid = null, liveModelPhase = null;
const pendingActions = new Set();
const operatorDefaults = {name:'Manivel R', role:'Operator'};

function fmtTime(value) { if (!value) return '—'; return new Date(typeof value === 'number' ? value * 1000 : value).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'}); }
function fmtDate(value) { if (!value) return 'Not recorded'; return new Date(typeof value === 'number' ? value * 1000 : value).toLocaleString(); }
function fmtDuration(value) {
  if (!value) return '—';
  const start = new Date(typeof value === 'number' ? value * 1000 : value).getTime();
  if (!Number.isFinite(start)) return '—';
  const seconds = Math.max(0, Math.floor((Date.now() - start) / 1000));
  const hours = Math.floor(seconds / 3600), minutes = Math.floor((seconds % 3600) / 60);
  return hours ? hours + 'h ' + minutes + 'm' : minutes + 'm';
}
function stateLabel(value) { return ({WAITING_FOR_OPERATOR:'OPERATOR ACTION',WAITING_FOR_MASTER:'WAITING FOR MODEL',EVIDENCE_PROCESSING:'ANALYZING EVIDENCE',SCOPE_VALIDATION:'VALIDATING SCOPE',PREFLIGHT:'PREFLIGHT',PLANNING:'PLANNING',EXECUTING:'EXECUTING',VERIFYING:'VERIFYING',REPLANNING:'REPLANNING',COMPLETED:'COMPLETED',FAILED:'FAILED',CANCELLED:'CANCELLED',BOOT:'READY TO START'}[value] || String(value || 'Unknown').replaceAll('_',' ')); }
function badge(status, label) { const key=String(status||'unknown').toLowerCase().replace(/[^a-z_]/g,''); return '<span class="status-badge '+esc(key)+'">'+esc(label || String(status||'unknown').replaceAll('_',' '))+'</span>'; }
function pageTitle(title, subtitle='', action='') { return '<div class="page-title-row"><div><h2 class="page-title">'+esc(title)+'</h2><p class="muted">'+esc(subtitle)+'</p></div>'+action+'</div>'; }
function empty(text) { return '<div class="empty">'+esc(text)+'</div>'; }
function loading(text='Loading workspace…') { return '<div class="system-loading" role="status"><span class="spinner" aria-hidden="true"></span><span>'+esc(text)+'</span></div>'; }
function safeDetails(value) {
  if (Array.isArray(value)) return value.map(safeDetails);
  if (!value || typeof value !== 'object') return value;
  const result = {};
  for (const [key,item] of Object.entries(value)) {
    if (/^(reasoning|reasoning_content|chain_of_thought|thinking|scratchpad|analysis|raw_response|response_body|api_key|authorization|password|secret|access_token|refresh_token)$/i.test(key)) continue;
    result[key] = safeDetails(item);
  }
  return result;
}
function details(value) { return esc(JSON.stringify(safeDetails(value),null,2)); }
async function api(url, options={}) {
  const response = await fetch(url,options);
  let result;
  try { result = await response.json(); } catch { throw new Error('The server returned an unreadable response (HTTP '+response.status+').'); }
  if (!response.ok || (result?.error && result?.ok !== true)) throw new Error(typeof result?.detail==='string'?result.detail:result?.error || 'HTTP '+response.status);
  return result;
}
function post(url, body) { return api(url,{method:'POST',headers:{'content-type':'application/json'},...(body === undefined ? {} : {body:JSON.stringify(body)})}); }
function toast(message, kind='') { const node=$('toast'); node.textContent=message; node.className='toast '+kind; clearTimeout(window.__toast); window.__toast=setTimeout(()=>node.classList.add('hidden'),6000); }
function errorView(panel, error) { panel.innerHTML='<div class="notice bad" role="alert"><div><b>Could not load this view</b>'+esc(error.message)+'</div><button onclick="setNav(currentView)">Retry</button></div>'; }
function selectionValid(runId,generation) { return mid === runId && selectionGeneration === generation; }
function closeSidebar() { $('sidebar').classList.remove('open'); $('sidebar-backdrop').classList.add('hidden'); $('menu-toggle').setAttribute('aria-expanded','false'); }
function setBreadcrumbs(items) { $('breadcrumbs').innerHTML=items.map((item,index)=>'<span class="'+(index===items.length-1?'crumb current':'crumb')+'">'+esc(item)+'</span>').join('<span class="crumb-sep">/</span>'); }
function updateHeader() {
  const platform = ['projects','ai-tools'].includes(currentView);
  const missionLayout = !!data && !!mid && !platform && !newMode;
  document.querySelector('main')?.classList.toggle('mission-layout', missionLayout);
  if (newMode && !platform) { $('title').textContent='New Program'; $('subtitle').textContent='Define authorization and start a persistent assessment workspace.'; setBreadcrumbs(['BountyPilot','Programs','New Program']); return; }
  if (missionLayout) {
    const mission=data.mission||{};
    const programName=data.program?.name||'Program';
    const missionName=mission.name||'Mission';
    $('title').textContent=missionName;
    $('subtitle').textContent='Program: '+programName+' · '+stateLabel(mission.state);
    const missionRef=mission.code||mission.display_id||mission.key||'';
    setBreadcrumbs(missionRef && missionRef!==missionName?['Programs',programName,missionRef]:['Programs',programName]);
    return;
  }
  $('title').textContent=views[currentView] || 'Assessment workspace';
  $('subtitle').textContent=platform?'BountyPilot platform workspace':data?.program?.name || data?.mission?.name || 'Select a Program';
  setBreadcrumbs(platform?['BountyPilot','Platform',views[currentView]]:['Programs',data?.program?.name || data?.mission?.name || 'Program',views[currentView]]);
}
async function refreshProgramList() {
  if (programListBusy) return programListBusy;
  programListBusy=(async()=>{
    try {
      programs=await api('/api/programs');
      $('program-list').innerHTML=programs.map(program=>'<div class="program-item '+(data?.program?.id===program.id?'active':'')+'"><button class="program-open" data-run="'+esc(program.active_run_id||'')+'"><span class="program-dot"></span><span>'+esc(program.name)+'</span><small>'+esc(stateLabel(program.active_run?.state||program.state))+'</small></button><button class="program-pin" data-pin="'+esc(program.id)+'" aria-label="'+(program.pinned?'Unpin ':'Pin ')+esc(program.name)+'">'+(program.pinned?ic('star-fill'):ic('star'))+'</button></div>').join('') || '<div class="empty mini-empty">Your Programs appear here.</div>';
      $('program-list').querySelectorAll('[data-run]').forEach(button=>button.onclick=()=>openProgram(button.dataset.run));
      $('program-list').querySelectorAll('[data-pin]').forEach(button=>button.onclick=()=>toggleProgramPin(button.dataset.pin));
    } catch(error) { $('program-list').innerHTML='<div class="empty mini-empty">Programs unavailable. <button class="text-button" onclick="refreshProgramList()">Retry</button></div>'; }
    finally { programListBusy=null; }
  })();
  return programListBusy;
}
async function toggleProgramPin(id) {
  if(pendingActions.has(id)) return; pendingActions.add(id);
  try { await post('/api/programs/'+encodeURIComponent(id)+'/pin',{pinned:!programs.find(p=>p.id===id)?.pinned}); await refreshProgramList(); }
  catch(error) { toast(error.message,'bad'); } finally { pendingActions.delete(id); }
}
const PALETTE_VIEWS=[
  {view:'overview',label:'Overview',icon:'layout-grid',group:'Program'},
  {view:'governance',label:'Authorization & scope',icon:'lock-keyhole',group:'Program'},
  {view:'missions',label:'Missions',icon:'file-text',group:'Program'},
  {view:'projects',label:'Program history',icon:'history',group:'Program'},
  {view:'coverage',label:'Watchfloor',icon:'radar',group:'Current mission'},
  {view:'work-packages',label:'Work Packages',icon:'package',group:'Current mission'},
  {view:'tasks',label:'Tasks',icon:'list-checks',group:'Current mission'},
  {view:'operations',label:'Decisions & activity',icon:'clipboard-list',group:'Current mission'},
  {view:'evidence',label:'Evidence',icon:'shield-check',group:'Current mission'},
  {view:'findings',label:'Findings',icon:'flag',group:'Current mission'},
  {view:'assurance',label:'Verification',icon:'check',group:'Current mission'},
  {view:'reports',label:'Reports',icon:'list',group:'Current mission'},
  {view:'control',label:'Operator chat',icon:'messages-square',group:'Current mission'},
  {view:'ai-tools',label:'Models & tools',icon:'cpu',group:'Platform'},
];
let paletteIndex=0, paletteItems=[];
function paletteCommands(query){
  const q=(query||'').trim().toLowerCase();
  const viewCmds=PALETTE_VIEWS.map(v=>({kind:'view',id:v.view,label:v.label,group:v.group,icon:v.icon}));
  const programCmds=(programs||[]).map(p=>({kind:'program',id:p.active_run_id||'',label:p.name,group:'Jump to program',icon:'target',disabled:!p.active_run_id}));
  const all=[...viewCmds,...programCmds];
  if(!q) return all;
  return all.filter(c=>c.label.toLowerCase().includes(q)||c.group.toLowerCase().includes(q));
}
function renderPalette(){
  paletteItems=paletteCommands($('command-palette-input')?.value||'');
  if(paletteIndex>=paletteItems.length) paletteIndex=Math.max(0,paletteItems.length-1);
  const groups=[...new Set(paletteItems.map(c=>c.group))];
  const html=groups.map(g=>'<div class="palette-group-label">'+esc(g)+'</div>'+paletteItems.map((c,i)=>c.group===g?'<button type="button" class="palette-item'+(i===paletteIndex?' active':'')+(c.disabled?' disabled':'')+'" data-i="'+i+'" role="option"><svg class="i"><use href="#i-'+c.icon+'"/></svg><span>'+esc(c.label)+'</span>'+(c.disabled?'<small>no active mission</small>':'')+'</button>':'').join('')).join('');
  $('command-palette-results').innerHTML=html||'<div class="empty mini-empty">No matches.</div>';
  $('command-palette-results').querySelectorAll('.palette-item').forEach(btn=>btn.onclick=()=>runPaletteItem(+btn.dataset.i));
}
function openPalette(){
  const el=$('command-palette'); if(!el) return;
  el.classList.remove('hidden'); paletteIndex=0;
  const input=$('command-palette-input'); input.value=''; renderPalette();
  setTimeout(()=>input.focus(),10);
}
function closePalette(){ $('command-palette')?.classList.add('hidden'); }
function runPaletteItem(i){
  const item=paletteItems[i]; if(!item||item.disabled) return;
  closePalette();
  if(item.kind==='view') setNav(item.id);
  else if(item.kind==='program') openProgram(item.id);
}
document.addEventListener('keydown',event=>{
  if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k'){ event.preventDefault(); const el=$('command-palette'); if(el.classList.contains('hidden')) openPalette(); else closePalette(); return; }
  const palette=$('command-palette'); if(!palette||palette.classList.contains('hidden')) return;
  if(event.key==='Escape'){ closePalette(); return; }
  if(event.key==='ArrowDown'){ event.preventDefault(); paletteIndex=Math.min(paletteItems.length-1,paletteIndex+1); renderPalette(); return; }
  if(event.key==='ArrowUp'){ event.preventDefault(); paletteIndex=Math.max(0,paletteIndex-1); renderPalette(); return; }
  if(event.key==='Enter'){ event.preventDefault(); runPaletteItem(paletteIndex); return; }
});
function setNav(view, options={}) {
  if (!views[view]) return;
  const push = options.push !== false;
  if (push && historyReady && !historyApplying && view === currentView && (options.nav||view)===currentNavKey) return;
  currentView=view; currentNavKey=options.nav||view; viewGeneration++;
  closeSidebar();
  document.querySelectorAll('.nav-item').forEach(button=>{
    const key=button.dataset.nav||button.dataset.view;
    const matchesView=button.dataset.view===view;
    const duplicates=[...document.querySelectorAll('.nav-item')].filter(item=>item.dataset.view===view).length>1;
    const selected=matchesView && (!duplicates || key===currentNavKey);
    button.classList.toggle('active',selected);
    selected?button.setAttribute('aria-current','page'):button.removeAttribute('aria-current');
  });
  const intake=newMode && !['projects','ai-tools'].includes(view);
  $('new-view').classList.toggle('hidden',!intake);
  $('program-shell').classList.toggle('hidden',intake);
  $('view-control').classList.toggle('hidden',view!=='control'||!mid);
  $('view-other').classList.toggle('hidden',view==='control'&&!!mid);
  $('mission-context').classList.toggle('hidden',!data||['projects','ai-tools'].includes(view));
  document.querySelector('.stats').classList.toggle('hidden',!data||['projects','ai-tools'].includes(view));
  if(push && historyReady && !historyApplying){
    history.pushState({mid:mid||null,view,newMode},'',location.pathname+location.search);
  }
  if(!intake) renderPage(view);
  updateHeader();
}
function lifecycle() { return data?.lifecycle || {}; }
function pendingDecisions() { return (data?.authorization_decisions||[]).filter(decision=>['requires_operator','pending_operator','pending'].includes(decision.status)); }
function renderRunStats() {
  if(!data) { $('run').disabled=true; $('stop').disabled=true; $('autopilot-toggle').disabled=true; $('autopilot-state').textContent='—'; $('autopilot-toggle').setAttribute('aria-pressed','false'); return; }
  const mission=data.mission, life=lifecycle(), stopping=life.stop_status==='stopping'||life.stopping;
  const uncertain=life.stop_status==='unknown', legacyResumable=!!data.legacy_resumable;
  const active=activeStates.has(mission.state)&&mission.state!=='BOOT';
  const blocked=pendingDecisions().length>0||(data.tool_install_requests||[]).some(x=>x.status==='pending');
  $('state').textContent=stopping?'STOPPING':uncertain?'OUTCOME UNKNOWN':stateLabel(mission.state);
  const side=$('sidebar-mission');if(side){side.classList.remove('hidden');$('sidebar-mission-name').textContent=mission.name||mid||'Mission';$('sidebar-mission-state').textContent=stateLabel(mission.state);$('sidebar-mission-state').style.color=mission.state==='FAILED'?'#ff6670':mission.state==='COMPLETED'?'#65cfff':'#19dc7d';}const ec=$('nav-evidence-count'),fc=$('nav-findings-count');if(ec)ec.textContent=data.evidence.length||'';if(fc)fc.textContent=data.findings.length||'';
  $('cycle').textContent=Number(data.cycle||0);
  $('evidence').textContent=data.evidence.length; $('findings').textContent=data.findings.length;
  $('run').disabled=runBusy||stopBusy||stopping||uncertain||blocked||active||['FAILED','COMPLETED'].includes(mission.state)||(mission.state==='CANCELLED'&&!legacyResumable)||(life.can_resume===false);
  $('run').querySelectorAll('span')[1].textContent=runBusy?'RESUMING…':'CONTINUE';
  $('stop').disabled=stopBusy||stopping||['COMPLETED','FAILED','CANCELLED'].includes(mission.state)||life.stop_status==='stopped';
  $('stop').querySelectorAll('span')[1].textContent=stopBusy||stopping?'STOPPING…':'STOP';
  const autopilotEnabled=!!data.config?.autopilot;
  $('autopilot-state').textContent=autopilotEnabled?'ON':'OFF';
  $('autopilot-toggle').disabled=!mid||['COMPLETED','FAILED','CANCELLED'].includes(String(data.mission?.state||'').toUpperCase());
  $('autopilot-toggle').setAttribute('aria-pressed',autopilotEnabled?'true':'false');
  $('autopilot-toggle').classList.toggle('off',!autopilotEnabled);
  $('autopilot-toggle').title=autopilotEnabled?'Autopilot is ON. Turn off to pause after the current Work Package.':'Autopilot is OFF. Turn on, then Continue to resume saved state.';
  $('mission-context').innerHTML='<span>PROGRAM</span> <b>'+esc(data.program?.name||'Program')+'</b><span>·</span><span>MISSION</span> <b>'+esc(mission.name||'Mission')+'</b>';
  const banner=$('operator-banner');
  banner.innerHTML=stopping?'<div class="notice warn"><div><b>STOP requested · cancellation in progress</b>New dispatch is stopped. Waiting for active work to acknowledge cancellation.</div></div>':uncertain?'<div class="notice warn"><div><b>Execution outcome needs reconciliation</b>Review unresolved attempts before continuing.</div><button onclick="setNav(\'assurance\')">Review attempts</button></div>':blocked?'<div class="notice warn"><div><b>Operator decision required</b>Review the proposed action and authorization before continuing.</div><button onclick="setNav(\'governance\')">Review decisions</button></div>':life.stop_requested?'<div class="notice"><div><b>Mission stopped by operator</b>Saved tasks, decisions and evidence are preserved. Continue explicitly when ready.</div></div>':'';
  updateExecutionIndicator();
}
function updateExecutionIndicator() {
  const state=data?.mission?.state;
  let kind='idle', label='EXECUTION · IDLE';
  if(lifecycle().stop_status==='stopping'||stopBusy) {kind='waiting';label='EXECUTION · STOPPING';}
  else if(lifecycle().stop_status==='unknown'){kind='waiting';label='EXECUTION · OUTCOME UNKNOWN';}
  else if(state==='FAILED'){kind='error';label='EXECUTION · FAILED';}
  else if(state==='COMPLETED'){kind='done';label='EXECUTION · COMPLETE';}
  else if(state==='WAITING_FOR_OPERATOR'){kind='waiting';label='EXECUTION · OPERATOR ACTION';}
  else if(state==='WAITING_FOR_MASTER'){kind='waiting';label='EXECUTION · WAITING FOR MODEL';}
  else if(state==='CANCELLED'){kind='waiting';label='EXECUTION · CANCELLED';}
  else if(activeStates.has(state)&&state!=='BOOT'){kind='working';label='EXECUTION · WORKING';}
  $('execution-status').className='execution-status '+kind; $('execution-status').textContent=label;
}
// STREAM · CONNECTED
function setStreamState(state) {
  streamState=state;
  $('stream-status').className='stream-status '+state;
  $('stream-status').textContent=({live:'STREAM '+String.fromCharCode(0xB7)+' CONNECTED',connecting:'STREAM · CONNECTING…',reconnecting:'STREAM · RECONNECTING…',offline:'STREAM · OFFLINE'}[state]||state);
}
function bpHideModal() { const modal=$('bp-modal');if(modal)modal.classList.add('hidden'); }
async function refreshSystemIndicators(force=false, verify=false, always=false) {
  const node=$('system-indicators'),foot=$('bp-connection-state');if(!node)return;
  if(force){node.innerHTML='<span class="indicator">Checking connections…</span>';if(foot)foot.textContent='Checking…';}
  try {
    const result=await api('/api/system/health'+(force?'?force=true':''));indicatorCache=result;
    const entries=[['MASTER',result.models?.router],['QWEN',result.models?.local],['BURP',result.integrations?.burp_mcp],['HEXSTRIKE',result.integrations?.hexstrike_mcp]];
    node.innerHTML=entries.map(([label,item])=>{if(!item)return '';const state=item.state||(item.inference_verified?'ready':item.reachable?'reachable':item.configured?'configured':'offline');return '<span class="indicator '+esc(state)+'" title="'+esc(label+': '+state)+'">'+esc(label)+' · '+esc(state.replaceAll('_',' '))+'</span>';}).join('');
    const checked=entries.filter(([,item])=>item).length,ready=entries.filter(([,item])=>item&&(item.inference_verified||item.usable)).length;
    if(foot)foot.textContent=ready+' ready · '+checked+' checked';
    // Inference verification (an actual completion, not just a reachability
    // GET) only runs on two triggers: once right after app start (unverified
    // providers only), and once per explicit refresh click (every configured
    // provider, even an already-verified one, since pressing refresh is a
    // deliberate "check this again now") - never on a background timer or a
    // repeated retry loop.
    if(verify && !window.__verifyInFlight){
      window.__verifyInFlight=true;
      const targets=[['local',result.models?.local],['router',result.models?.router]].filter(([,item])=>item&&item.configured&&(always||!item.inference_verified));
      Promise.all(targets.map(([name])=>post('/api/models/test?provider='+name).catch(()=>null)))
        .then(()=>{if(targets.length){indicatorCache=null;return refreshSystemIndicators(false,false);}})
        .finally(()=>{window.__verifyInFlight=false;});
    }
  } catch {node.innerHTML='<span class="indicator offline" title="Connection check failed">Connections unavailable</span>';if(foot)foot.textContent='Check failed';}
}
async function refreshRuntimeStatus(){
  try{runtimeCache=await api('/api/runtime/status');}
  catch{runtimeCache={state:'unavailable'};}
  if(data&&currentView==='coverage')queueRender();
}

function stopSocket() {
  wsGeneration++; clearTimeout(wsReconnectTimer); clearInterval(wsWatchdog);
  if(ws){ws.onclose=null;ws.close();ws=null;} setStreamState('offline');
}
async function openProgram(runId, options={}) {
  if(!runId) return;
  const pushHistory = options.push !== false;
  stopSocket(); selectionGeneration++; const generation=selectionGeneration;
  clearTimeout(snapshotTimer); snapshotBusy=false; data=null; events=[]; eventCursor=0; eventTotal=0;
  mid=runId; newMode=false; runBusy=false; stopBusy=false; terminalBusy=false; terminalResult=null; terminalDraft='';
  assuranceCache=null; systemCache=null; systemCacheMid=null; timelineFilter='all'; liveModelPhase=null;
  $('live-model-phase').classList.add('hidden'); $('operator-banner').innerHTML='';
  $('chat-input').value=''; $('chat-log').innerHTML=''; $('snapshot').innerHTML='';
  bpHideModal();
  if(pushHistory && historyReady && !historyApplying){ history.pushState({mid:runId,view:'coverage',newMode:false},'',location.pathname+location.search); }
  setNav('coverage',{push:false}); $('page-panel').innerHTML=loading('Opening Mission…');
  renderRunStats();
  try {
    const snapshot=await api('/api/missions/'+encodeURIComponent(runId)+'?event_limit='+EVENT_LIMIT);
    if(!selectionValid(runId,generation)) return;
    applySnapshot(snapshot);
    setNav('coverage',{push:false}); connect(); void refreshProgramList(); void refreshSystemIndicators(false);  // reachability only; see boot/refresh for verify triggers
  } catch(error) { if(selectionValid(runId,generation)) errorView($('page-panel'),error); }
}
function applySnapshot(snapshot) {
  data=snapshot; data.tasks ||= []; data.work_packages ||= []; data.evidence ||= []; data.findings ||= [];
  const snapshotEvents=snapshot.events||[];
  const merged=new Map([...snapshotEvents,...events].map(event=>[Number(event.seq),event]));
  events=[...merged.values()].sort((a,b)=>a.seq-b.seq).slice(-EVENT_LIMIT);
  eventCursor=Math.max(eventCursor,...events.map(event=>Number(event.seq)||0),0);
  eventTotal=Math.max(eventTotal,Number(snapshot.event_total||snapshot.events_total||snapshotEvents.length));
  // A stream event may arrive while the snapshot request is in flight.
  const snapshotLast=Number(snapshotEvents.at(-1)?.seq||0);
  events.filter(event=>Number(event.seq)>snapshotLast).forEach(applyEventToData);
  renderRunStats();
}
async function load() {
  const runId=mid,generation=selectionGeneration; if(!runId)return;
  const snapshot=await api('/api/missions/'+encodeURIComponent(runId)+'?event_limit='+EVENT_LIMIT);
  if(!selectionValid(runId,generation)) return false;
  applySnapshot(snapshot); return true;
}
function scheduleSnapshot() {
  if(snapshotTimer||snapshotBusy||!mid)return;
  const runId=mid,generation=selectionGeneration;
  snapshotTimer=setTimeout(async()=>{
    snapshotTimer=null; if(!selectionValid(runId,generation))return; snapshotBusy=true;
    try { if(await load()){assuranceCache=null;queueRender();} }
    catch(error){ if(selectionValid(runId,generation))toast('Mission refresh failed: '+error.message,'bad'); }
    finally { if(selectionValid(runId,generation))snapshotBusy=false; }
  },500);
}
function applyEventToData(event) {
  if(!data)return;
  const payload=event.data||{};
  if(['state.changed','run.idle'].includes(event.type)&&payload.state)data.mission.state=payload.state;
  if(event.type==='run.idle'){runBusy=false;stopBusy=false;scheduleSnapshot();}
  if(event.type==='cycle.completed'&&payload.cycle)data.cycle=Number(payload.cycle);
  if(event.type==='model.start')liveModelPhase={request_id:payload.request_id,provider:payload.provider,model:payload.model,role:payload.role};
  if(['model.finish','model.error','model.cancelled'].includes(event.type)&&liveModelPhase?.request_id===payload.request_id)liveModelPhase=null;
  if(event.type==='state.changed'&&!activeStates.has(payload.state))liveModelPhase=null;
  $('live-model-phase').classList.toggle('hidden',!liveModelPhase);
  $('live-model-phase').textContent=liveModelPhase?String(liveModelPhase.model||liveModelPhase.provider||'Inference'):'';
  if(/^(evidence\.|finding\.|task\.|authorization\.|tool\.install|run\.stop|run\.cancel|execution\.|attempt\.)/.test(event.type)) scheduleSnapshot();
}
function mergeLiveEvent(event,live=false) {
  if(!event||event.type?.startsWith('stream.'))return false;
  const sequence=Number(event.seq||0);
  if(!sequence||events.some(item=>Number(item.seq)===sequence))return false;
  if(events.length===EVENT_LIMIT&&sequence<Number(events[0].seq))return false;
  events.push(event);events.sort((a,b)=>a.seq-b.seq);
  if(events.length>EVENT_LIMIT)events.splice(0,events.length-EVENT_LIMIT);
  eventCursor=Math.max(eventCursor,sequence);eventTotal++;applyEventToData(event);
  if(live)appendLiveEvent(event);
  return true;
}
function appendLiveEvent(event) { queueRender(); }
async function syncLiveEvents() {
  const runId=mid,generation=selectionGeneration; if(!runId||document.hidden)return;
  try {
    const batch=await api('/api/missions/'+encodeURIComponent(runId)+'/events?after='+eventCursor+'&limit='+EVENT_LIMIT);
    if(!selectionValid(runId,generation))return;
    let changed=false;for(const event of (Array.isArray(batch)?batch:batch.events||[]))changed=mergeLiveEvent(event,true)||changed;
    return changed;
  } catch { return false; }
}
function connect() {
  if(!mid)return;
  const generation=++wsGeneration,runId=mid,selection=selectionGeneration;
  clearTimeout(wsReconnectTimer);clearInterval(wsWatchdog);
  if(ws){ws.onclose=null;ws.close();}
  const valid=()=>generation===wsGeneration&&selectionValid(runId,selection)&&!newMode;
  setStreamState(reconnectAttempt?'reconnecting':'connecting');
  const socket=new WebSocket((location.protocol==='https:'?'wss':'ws')+'://'+location.host+'/ws/'+encodeURIComponent(runId)+'?after='+eventCursor);
  ws=socket;lastWsMessageAt=Date.now();
  socket.onopen=()=>{if(!valid())return;reconnectAttempt=0;lastWsMessageAt=Date.now();setStreamState('live');void syncLiveEvents();};
  socket.onmessage=message=>{
    if(!valid())return;
    lastWsMessageAt=Date.now();
    try { const event=JSON.parse(message.data); if(event.data?.mission_id&&event.data.mission_id!==runId)return;
      if(event.type==='stream.connected'){setStreamState('live');return;}
      if(event.type==='stream.heartbeat')return;
      mergeLiveEvent(event,true);
    } catch { setStreamState('reconnecting'); }
  };
  socket.onerror=()=>{if(valid())setStreamState('reconnecting');};
  socket.onclose=()=>{if(!valid())return;setStreamState('reconnecting');const delay=Math.min(15000,700*2**reconnectAttempt++);wsReconnectTimer=setTimeout(()=>{if(valid())connect();},delay);};
  wsWatchdog=setInterval(()=>{if(valid()&&!document.hidden&&Date.now()-lastWsMessageAt>40000)socket.close(4000,'heartbeat timeout');},10000);
}
function queueRender() {
  if(renderQueued)return;renderQueued=true;
  requestAnimationFrame(()=>{renderQueued=false;if(!data)return;renderRunStats();if(['control','operations','coverage','overview'].includes(currentView)||(currentView==='execution'&&!terminalBusy))renderPage(currentView);});
}
function catchUpAfterAction() { void syncLiveEvents(); scheduleSnapshot(); }
function clearForm(options={}) {
  stopSocket(); selectionGeneration++;viewGeneration++;clearTimeout(snapshotTimer);snapshotTimer=null;
  mid=null;data=null;events=[];eventCursor=0;eventTotal=0;newMode=true;runBusy=false;stopBusy=false;
  assuranceCache=null;systemCache=null;liveModelPhase=null;bpHideModal();
  $('operator-banner').innerHTML='';$('mission-context').innerHTML='';$('chat-input').value='';
  $('live-model-phase').classList.add('hidden');$('program_details').value='';$('program_target').value='';$('autopilot').checked=true;
  renderRunStats();updateExecutionIndicator();
  if(options.push !== false && historyReady && !historyApplying){ history.pushState({mid:null,view:'coverage',newMode:true},'',location.pathname+location.search); }
  setNav(options.view||'coverage',{push:false});void refreshProgramList();
}
function renderPage(view) {
  const panel=$('page-panel');
  if(view==='projects')return renderHistory(panel);
  if(view==='ai-tools')return renderAITools(panel);
  if(!data){panel.innerHTML=empty('Select a Program to open its Mission workspace.');return;}
  if(view==='coverage'||view==='overview')return renderCoverage(panel);
  if(view==='execution')return renderExecution(panel);
  if(view==='work-packages')return renderWorkPackages(panel);
  if(view==='tasks')return renderTasks(panel);
  if(view==='operations')return renderOperations(panel);
  if(view==='evidence')return renderEvidence(panel);
  if(view==='findings')return renderFindings(panel);
  if(view==='governance')return renderGovernance(panel);
  if(view==='reports')return renderReports(panel);
  if(view==='missions')return renderMissions(panel);
  if(view==='assurance')return renderAssurance(panel);
  if(view==='control'){renderChat();renderSnapshot();}
}
function taskHTML(task,index) {
  const status=String(task.status||'queued').toLowerCase();
  const result=task.result||task.attempt_result||{};
  const attempt=task.attempt_id||task.attempt||result.attempt_id||'—';
  // The badge already shows `status`; only show the extra line above it when
  // the result carries a more specific outcome than that same word restated
  // (this was previously always shown, so "failed" rendered twice on every
  // row with no result.status of its own).
  const outcome=result.status||result.outcome||'';
  const outcomeLine=(outcome && outcome.toLowerCase()!==status)?'<span>'+esc(outcome)+'</span>':'';
  return '<article class="task-row task-record"><span class="task-order">'+String(index+1).padStart(2,'0')+'</span><div><b>'+esc(task.title||task.kind||'Task')+'</b><small>'+esc(task.target||task.objective||'No target recorded')+'</small><small>'+esc(task.id||'')+' · '+esc(task.kind||'')+' · attempt '+esc(attempt)+'</small></div><div class="task-result-meta">'+outcomeLine+badge(status)+'</div></article>';
}
function workPackageHTML(pkg,index) {
  const state=String(pkg.state||'proposed').toLowerCase();
  const contract=pkg.contract||{};
  const tasks=Array.isArray(contract.tasks)?contract.tasks:[];
  const result=pkg.result||{};
  const taskCount=Number(result.task_count||tasks.length||0);
  const evidenceCount=Array.isArray(result.evidence_ids)?result.evidence_ids.length:Number(result.evidence_count||0);
  const objective=pkg.objective||contract.objective||contract.goal||'Bounded execution contract';
  const worker=contract.worker||'Qwen3-14B';
  const auth=pkg.authorization_revision||pkg.scope_revision_id||'not recorded';
  return '<button type="button" class="task-row work-package-row" data-work-package="'+esc(pkg.package_id||'')+'"><span class="task-order">WP-'+esc(String(pkg.cycle??index+1).padStart(2,'0'))+'</span><div><b>'+esc(objective)+'</b><small>'+esc(pkg.package_id||'')+' · Cycle '+esc(pkg.cycle??'—')+' · Worker '+esc(worker)+'</small><small>Authorization '+esc(auth)+' · '+taskCount+' task'+(taskCount===1?'':'s')+' · '+evidenceCount+' evidence</small></div>'+badge(state)+'</button>';
}
function openWorkPackageDossier(packageId) {
  const pkg=(data?.work_packages||[]).find(item=>String(item.package_id)===String(packageId));
  if(!pkg)return;
  const contract=pkg.contract||{}, result=pkg.result||{}, tasks=Array.isArray(contract.tasks)?contract.tasks:[];
  const steps=[['Proposal',true],['Admission',['admitted','executing','completed','partial','blocked','failed','unknown'].includes(String(pkg.state||'').toLowerCase())],['Execution',['executing','completed','partial','blocked','failed','unknown'].includes(String(pkg.state||'').toLowerCase())],['Result',['completed','partial','blocked','failed','unknown'].includes(String(pkg.state||'').toLowerCase())],['Evidence',Array.isArray(result.evidence_ids)&&result.evidence_ids.length>0]];
  const content=$('bp-modal-content');
  content.innerHTML='<h2 id="bp-modal-title" class="bp-modal-title">'+esc(pkg.package_id||'Work Package')+'</h2><p class="bp-modal-subtitle">Bounded Master → Worker contract · Cycle '+esc(pkg.cycle??'—')+'</p><div class="dossier-grid"><div><span>Objective</span><b>'+esc(pkg.objective||contract.objective||contract.goal||'—')+'</b></div><div><span>State</span>'+badge(pkg.state||'unknown')+'</div><div><span>Authorization revision</span><b>'+esc(pkg.authorization_revision||pkg.scope_revision_id||'not recorded')+'</b></div><div><span>Worker</span><b>'+esc(contract.worker||'Qwen3-14B')+'</b></div><div><span>Contract hash</span><b class="mono-value">'+esc(pkg.contract_sha256||'not recorded')+'</b></div><div><span>Task count</span><b>'+tasks.length+'</b></div></div><div class="dossier-stepper">'+steps.map(([label,done])=>'<span class="'+(done?'done':'')+'"><i>'+(done?ic('check'):'·')+'</i>'+label+'</span>').join('')+'</div><h3 class="section-heading">Tasks in this package</h3>'+(tasks.length?'<div class="dossier-task-list">'+tasks.map(task=>'<div><b>'+esc(task.title||task.kind||task.id||'Task')+'</b><small>'+esc(task.target||task.objective||'No target recorded')+'</small></div>').join('')+'</div>':empty('No task records are attached to this package contract.'))+'<h3 class="section-heading">Result / evidence</h3><pre class="dossier-result">'+details(result)+'</pre>';
  $('bp-modal').classList.remove('hidden');
  $('bp-modal-close').focus();
}
// Approved Watchfloor keeps the exact visual hierarchy: Current Work Package → live execution → evidence.

let chatDockOpen=false, activityFilter='all', coveragePanel=null;
function toggleChatDock(){chatDockOpen=!chatDockOpen;const d=$('mc-chat');if(d)d.hidden=!chatDockOpen;const b=document.querySelector('.mc-chat-fab');if(b)b.setAttribute('aria-expanded',String(chatDockOpen));if(chatDockOpen&&d)d.querySelector('button')?.focus();else b?.focus();}
function setActivityFilter(kind){activityFilter=kind;if(coveragePanel)renderCoverage(coveragePanel);}
function renderCoverage(panel) {
  coveragePanel=panel;
  const mission=data.mission||{}, tasks=data.tasks||[], workPackages=data.work_packages||[], evidence=data.evidence||[], findings=data.findings||[];
  const completed=tasks.filter(task=>['done','completed','succeeded'].includes(String(task.status||'').toLowerCase())).length;
  const progress=tasks.length?Math.round(completed/tasks.length*100):0;
  const workPackageCount=workPackages.length;
  const pending=pendingDecisions();
  const recent=events.filter(e=>!['user.message','chat.message','assistant.message','program.briefing_received'].includes(e.type)).slice(-5).reverse();
  const currentPackage=workPackages.find(p=>['executing','admitted','running','active'].includes(String(p.state||'').toLowerCase())) || workPackages.at(-1) || {};
  const currentTask=tasks.find(t=>['running','executing','in_progress','active'].includes(String(t.status||'').toLowerCase())) || tasks.find(t=>!['done','completed','succeeded'].includes(String(t.status||'').toLowerCase())) || tasks.at(-1) || {};
  const target=currentTask.target||data.config?.network_scope||data.config?.code_scope||'Authorized target';
  const attempt=recent.find(e=>e.type==='execution.attempt_started'||e.type==='execution.attempt_finished'||e.type==='tool.start'||e.type==='tool.finish')?.data||{};
  const commandEvent=recent.find(e=>e.data?.command||e.data?.input?.command);
  const command=commandEvent?.data?.command||commandEvent?.data?.input?.command||'Waiting for the next authorized command…';
  const outputEvent=events.slice().reverse().find(e=>e.data?.stdout||e.data?.output||e.data?.result?.stdout||e.data?.result?.output);
  const output=outputEvent?.data?.stdout||outputEvent?.data?.output||outputEvent?.data?.result?.stdout||outputEvent?.data?.result?.output||'Waiting for live Kali output…';
  const wpName=currentPackage.objective||currentPackage.contract?.objective||currentPackage.contract?.goal||currentPackage.package_id||currentTask.title||currentTask.kind||'Reconnaissance and target analysis';
  const wpId=currentPackage.package_id||currentTask.work_package_id||currentTask.wp_id||currentTask.id||'WP-01';
  const wpState=String(currentPackage.state||currentTask.status||mission.state||'queued').toLowerCase();
  const wpWorker=currentPackage.contract?.worker||'Qwen3-14B';
  const wpAuth=currentPackage.authorization_revision||currentPackage.scope_revision_id||'not recorded';
  const wpCycle=currentPackage.cycle??'—';
  const wpSteps=['proposal','admission','execution','result','evidence'];
  const wpStepIndex=wpState.includes('execut')||wpState.includes('admit')?2:wpState.includes('completed')||wpState.includes('partial')||wpState.includes('failed')||wpState.includes('blocked')?3:wpState.includes('evidence')?4:1;
  const wpStepper=wpSteps.map((step,index)=>'<span class="wp-step '+(index<wpStepIndex?'done ':'')+(index===wpStepIndex?'current':'')+'"><i>'+(index<wpStepIndex?ic('check'):String(index+1))+'</i>'+esc(step)+'</span>').join('');
  const missionState=stateLabel(mission.state);
  const running=activeStates.has(mission.state)&&mission.state!=='BOOT';
  const coverage=Math.min(100,Math.round(evidence.length/Math.max(1,tasks.length*3)*100));
  const verified=findings.filter(f=>String(f.status||f.verification_status).toLowerCase().includes('verif')).length;
  const provider=(indicatorCache?.models)||{};
  const pState=(key,fallback)=>{const x=provider[key];return x?.state||(x?.inference_verified?'ready':x?.reachable?'reachable':x?.configured?'configured':'offline')||fallback;};
  const routerState=pState('router','ready'), qwenState=pState('local','offline');
  const latency=item=>item?.latency_ms==null?'—':String(item.latency_ms)+' ms';
  const stateTone=value=>/ready|running|healthy|usable/i.test(String(value))?'ready':/reachable|configured|degraded|checking/i.test(String(value))?'degraded':'offline';
  const eventRows=recent.length?recent.map(e=>'<div class="recent-item"><i class="recent-dot '+(eventKind(e)==='error'?'bad':eventKind(e)==='waiting'?'warn':'')+'"></i><span>'+esc(eventTitle(e))+'</span><time>'+fmtTime(e.ts)+'</time></div>').join(''):'<div class="muted">No recent events recorded.</div>';
  const wpRows=workPackages.slice().reverse().slice(0,8).map((p,i)=>{const st=String(p.state||'proposed').toLowerCase();const active=p.package_id===currentPackage.package_id;const done=['completed','partial','blocked','failed','unknown'].includes(st);const contract=p.contract||{};const count=Array.isArray(contract.tasks)?contract.tasks.length:Number(p.result?.task_count||0);return '<div class="wp-row '+(active?'active ':'')+(done?'done ':st.includes('execut')||st.includes('admit')?'running ':'')+'"><i class="wp-state-dot">'+(done?ic('check'):st.includes('execut')?'<b class="dot" style="margin:0"></b>':ic('circle'))+'</i><div><b>'+esc(p.objective||p.contract?.objective||p.contract?.goal||p.package_id||'Work Package '+(i+1))+'</b><small>'+esc(p.package_id||'')+' · '+esc(st.replaceAll('_',' '))+'</small></div><em>'+count+' task'+(count===1?'':'s')+'</em></div>';}).join('') || '<div class="empty">Work Packages will appear here.</div>';
  const evidenceRows=evidence.slice(-5).reverse().map(item=>'<div class="evidence-row"><i></i><span>'+esc(item.name||item.tool||item.id||'Evidence artifact')+'</span><small>'+fmtTime(item.created_at||item.ts)+'</small></div>').join('')||'<div class="muted">No evidence yet.</div>';
  const findingRows=findings.slice(-4).reverse().map(item=>{const sev=String(item.severity||item.status||'candidate');const sevClass=/high|critical/i.test(sev)?'high':/low|info|verif/i.test(sev)?'low':'';return '<div class="finding-row"><i></i><span>'+esc(item.title||item.name||'Finding')+'</span><small class="severity '+sevClass+'">'+esc(sev)+'</small></div>';}).join('')||'<div class="muted">No findings yet.</div>';
  const chatMessages=events.filter(e=>['user.message','chat.message','assistant.message','run.summary_ready'].includes(e.type)).slice(-2);
  const chatPreview=chatMessages.length?chatMessages.map(e=>{const user=e.type==='user.message'&&e.data?.kind!=='program_briefing';const text=e.data?.message||e.data?.text||e.data?.summary||'Mission update recorded.';return '<div class="chat-mini"><div class="chat-mini-avatar">'+(user?'U':ic('messages-square'))+'</div><div><b>'+(user?'You':'BountyPilot assistant')+'</b><p>'+esc(String(text).slice(0,180))+'</p></div></div>';}).join(''):'<div class="chat-mini"><div class="chat-mini-avatar">'+ic('messages-square')+'</div><div><b>BountyPilot assistant</b><p>Ask about status, evidence, or the next operator decision for this Mission.</p></div></div>';
  const missionCode=esc(mission.code||mission.key||mission.display_id||'MISSION');
  const terminalState=terminalStatus(terminalResult,terminalBusy);
  const health=[
    {name:'Model Router',role:'Master',state:routerState,detail:latency(provider.router),logo:'/static/assets/azure-model-router.png',crit:true},
    {name:'Qwen3-14B',role:'Worker',state:qwenState,detail:latency(provider.local),logo:'/static/assets/qwen.png',crit:true},
    {name:'Kali',role:'Executor',state:runtimeCache?.state||'unknown',detail:runtimeCache?.host_ip||'—',logo:'/static/assets/provider/kali.png'},
    {name:'Burp MCP',role:'Integration',state:indicatorCache?.integrations?.burp_mcp?.state||'offline',detail:latency(indicatorCache?.integrations?.burp_mcp),logo:'/static/assets/provider/burp.png'},
    {name:'HexStrike',role:'Integration',state:indicatorCache?.integrations?.hexstrike_mcp?.state||'offline',detail:latency(indicatorCache?.integrations?.hexstrike_mcp),logo:'/static/assets/provider/hexstrike.png'}
  ];
  const healthChips=health.map(x=>'<li class="mc-h '+stateTone(x.state)+'" title="'+esc(x.name+' · '+x.role+' · '+String(x.state).replaceAll('_',' ')+' · '+x.detail)+'"><span class="mc-h-logo"><img src="'+x.logo+'" alt="" loading="lazy" onerror="this.hidden=true"></span><span class="mc-h-text"><b>'+esc(x.name)+'</b><small><i class="dot"></i>'+esc(String(x.state).replaceAll('_',' '))+'</small></span></li>').join('');
  const terminalMission=['COMPLETED','FAILED','STOPPED','CANCELLED'].includes(String(mission.state||'').toUpperCase());
  const down=health.filter(x=>x.crit&&stateTone(x.state)!=='ready');
  let banner='';
  if(pending.length){
    banner='<div class="mc-banner warn" role="status"><span class="mc-banner-ic">'+ic('alert')+'</span><div><b>'+esc(pending[0].title||'Operator decision required')+'</b><p>'+esc(pending[0].reason||pending[0].target||'An operator decision is required before the Mission can continue.')+'</p></div><div class="mc-banner-actions"><button class="primary" onclick="setNav(\'operations\')">Review decision</button><button onclick="setNav(\'governance\')">Authorization</button></div></div>';
  }else if(down.length&&!terminalMission){
    banner='<div class="mc-banner bad" role="status"><span class="mc-banner-ic">'+ic('alert')+'</span><div><b>'+esc(down.map(x=>x.role).join(' and '))+' model unavailable</b><p>'+esc(down.map(x=>x.name+' is '+String(x.state).replaceAll('_',' ')).join(' · '))+'. The Mission waits and continues once the provider is ready.</p></div><div class="mc-banner-actions"><button class="primary" onclick="setNav(\'ai-tools\')">Open Models &amp; tools</button></div></div>';
  }
  const chatTypes=['user.message','chat.message','assistant.message','program.briefing_received'];
  const cmdOf=e=>e.data?.command||e.data?.input?.command||'';
  const activity=events.filter(e=>!chatTypes.includes(e.type)).slice(-40).reverse().filter(e=>activityFilter==='all'||(activityFilter==='commands'?(!!cmdOf(e)||/^(tool|execution)\./.test(e.type)):['error','waiting'].includes(eventKind(e)))).slice(0,14);
  const kindLabel=e=>({error:'Error',waiting:'Waiting'}[eventKind(e)]||'');
  const activityRows=activity.length?activity.map(e=>'<li class="mc-act '+esc(eventKind(e))+'"><i class="mc-act-dot" aria-hidden="true"></i><span class="mc-act-t">'+(kindLabel(e)?'<em class="sr-only">'+kindLabel(e)+': </em>':'')+esc(cmdOf(e)||eventTitle(e))+'</span><time>'+fmtTime(e.ts)+'</time></li>').join(''):'<li class="mc-empty">'+(activityFilter==='all'?'No activity yet.':'Nothing matches this filter.')+'</li>';
  const filt=(k,l)=>'<button type="button" class="mc-chip'+(activityFilter===k?' on':'')+'" aria-pressed="'+(activityFilter===k)+'" onclick="setActivityFilter(\''+k+'\')">'+l+'</button>';
  const live=streamState==='live';
  const kpi=(view,icon,label,value,sub,bar)=>'<button type="button" class="mc-kpi" onclick="setNav(\''+view+'\')"><span class="mc-kpi-l">'+ic(icon)+label+'</span><b>'+value+'</b><small>'+sub+'</small>'+(bar==null?'':'<i class="mc-meter" style="--v:'+bar+'%"></i>')+'</button>';
  const chatBody=chatPreview;
  panel.innerHTML='<div class="mc">'+
    '<header class="mc-bar"><div class="mc-id"><div class="mc-title"><span class="mc-code">'+missionCode+'</span><h2 title="'+esc(mission.name||'Mission')+'">'+esc(mission.name||'Mission')+'</h2><span class="mc-state"><i class="dot"></i>'+esc(missionState)+'</span></div><p class="mc-meta"><span>'+esc(data.program?.name||'Program')+'</span><span>Started '+fmtDate(mission.created||mission.created_at)+'</span><span>Duration '+esc(fmtDuration(mission.created||mission.created_at||mission.started_at))+'</span></p></div>'+
      '<ul class="mc-health" aria-label="Provider and integration health">'+healthChips+'</ul>'+
      '<div class="mc-actions"><span class="mc-auto" title="Autonomous continuation">Autopilot <b>'+(data.config?.autopilot?'ON':'OFF')+'</b></span><button type="button" class="mc-btn" onclick="document.getElementById(\''+(running?'stop':'run')+'\').click()">'+ic(running?'pause':'play')+(running?'Pause':'Continue')+'</button><button type="button" class="mc-btn danger" onclick="document.getElementById(\'stop\').click()">'+ic('square')+'Stop</button></div></header>'+
    banner+
    '<div class="mc-grid">'+
      '<section class="mc-stage" aria-label="Current work and live execution">'+
        '<div class="mc-now"><div class="mc-now-top"><div><span class="eyebrow">CURRENT WORK PACKAGE</span><h3 title="'+esc(wpName)+'">'+esc(wpName)+'</h3><small>'+esc(wpId)+' · Cycle '+esc(wpCycle)+'</small></div><span class="mc-wp-state"><i class="dot"></i>'+esc(wpState.replaceAll('_',' '))+'</span></div><div class="wf-stepper">'+wpStepper+'</div><dl class="mc-facts"><div><dt>Target</dt><dd title="'+esc(String(target))+'">'+esc(String(target).slice(0,60))+'</dd></div><div><dt>Authorization</dt><dd>'+esc(wpAuth)+'</dd></div><div><dt>Worker</dt><dd>'+esc(wpWorker)+'</dd></div><div><dt>Attempt</dt><dd>'+esc(attempt.attempt_id||attempt.id||'—')+'</dd></div></dl></div>'+
        '<div class="mc-term"><div class="terminal-head mc-term-head"><div class="mc-tabs" role="group" aria-label="Execution views"><button type="button" class="on" aria-current="true">Live</button><button type="button" onclick="setNav(\'execution\')">Events</button><button type="button" onclick="setNav(\'evidence\')">Output files</button><button type="button" onclick="setNav(\'assurance\')">Observations</button></div><span class="terminal-result-state '+esc(terminalState.tone)+'">'+esc(terminalState.label)+'</span><button id="terminal-manual-toggle" class="terminal-manual-toggle" type="button" aria-pressed="'+(terminalManualMode?'true':'false')+'">'+(terminalManualMode?'Manual override: ON':'Manual override')+'</button></div>'+
        '<div class="terminal-screen"><div class="terminal-output">'+(terminalResult?.error==='DIRECT_RUNTIME_UNAVAILABLE'?'<div class="terminal-warning"><b>Direct Kali terminal is unavailable</b><span>BountyPilot could not start /bin/bash on the current Kali environment. No alternate container runtime is used.</span></div>':'')+'<span class="prompt">$ '+esc(terminalResult?.command||command)+'</span>\n'+esc(terminalResult ? (terminalResult.stdout||terminalResult.output||terminalResult.stderr||terminalResult.error||'Command completed with no output.') : (typeof output==='string'?output:JSON.stringify(safeDetails(output),null,2)))+'\n<span class="good">$</span></div>'+(terminalManualMode?'<div class="terminal-input-row"><span>$</span><textarea id="terminal-command-input" aria-label="Kali shell command" placeholder="Enter a Kali command…"></textarea><button id="terminal-run">RUN</button></div>':'')+'</div></div>'+
      '</section>'+
      '<aside class="mc-rail" aria-label="Activity and Work Packages">'+
        '<section class="mc-sec"><div class="mc-sec-h"><h3>Activity</h3><span class="mc-live'+(live?' on':'')+'"><i class="dot"></i>'+(live?'Live':'Saved')+'</span></div><div class="mc-chips" role="group" aria-label="Filter activity">'+filt('all','All')+filt('commands','Commands')+filt('errors','Issues')+'</div><ul class="mc-acts">'+activityRows+'</ul></section>'+
        '<section class="mc-sec"><div class="mc-sec-h"><h3>Work Packages</h3><button type="button" class="mc-link" onclick="setNav(\'work-packages\')">View all '+ic('arrow-right')+'</button></div><div class="wp-list mc-wps">'+wpRows+'</div></section>'+
      '</aside>'+
    '</div>'+
    '<div class="mc-kpis">'+
      kpi('work-packages','package','Work Packages',workPackageCount,completed+' / '+tasks.length+' tasks done',progress)+
      kpi('evidence','file-json','Evidence',evidence.length,coverage+'% coverage',coverage)+
      kpi('findings','flag','Findings',findings.length,verified+' verified',null)+
      kpi('assurance','shield-check','Verification',findings.length?'In progress':'Pending',verified+' verified',null)+
      kpi('operations','clipboard-list','Decisions',pending.length,pending.length?'awaiting you':'none pending',null)+
    '</div>'+
    '<button type="button" class="mc-chat-fab" aria-expanded="'+chatDockOpen+'" aria-controls="mc-chat" onclick="toggleChatDock()">'+ic('messages-square')+'Operator chat</button>'+
    '<aside id="mc-chat" class="mc-chat" aria-label="Operator chat"'+(chatDockOpen?'':' hidden')+'><div class="mc-chat-h"><b>Operator chat</b><button type="button" class="icon-button" aria-label="Close chat" onclick="toggleChatDock()">'+ic('x')+'</button></div><div class="mc-chat-b">'+chatBody+'</div><div class="mc-chat-f"><button type="button" class="primary" onclick="setNav(\'control\')">Open full chat</button></div></aside>'+
  '</div>';
  bindTerminal();
  const input=$('terminal-command-input'); if(input) input.value=terminalDraft;
}

function stateStats(items,getState,order){
  const counts={}; (items||[]).forEach(item=>{const s=String(getState(item)||'unknown').toLowerCase();counts[s]=(counts[s]||0)+1;});
  const keys=order?order.filter(k=>counts[k]):Object.keys(counts);
  Object.keys(counts).forEach(k=>{if(!keys.includes(k))keys.push(k);});
  return keys.map(k=>({label:k.replaceAll('_',' '),count:counts[k]||0,key:k}));
}
function statSummaryCard(title,stats,total){
  const colorFor=k=>({completed:'var(--good)',done:'var(--good)',ready:'var(--good)',verified:'var(--good)',approved:'var(--good)',low:'var(--good)',
    executing:'var(--accent)',running:'var(--accent)',admitted:'var(--accent)',in_progress:'var(--accent)',
    queued:'var(--muted)',proposed:'var(--muted)',pending:'var(--warn)',waiting:'var(--warn)',partial:'var(--warn)',medium:'var(--warn)',
    blocked:'var(--danger)',failed:'var(--danger)',rejected:'var(--danger)',error:'var(--danger)',high:'var(--danger)',critical:'var(--danger)'}[k]||'var(--faint)');
  // A single-category breakdown is just one 100% bar - it restates the total
  // without adding information, so it's left out rather than padding the
  // card with a bar that says nothing a count doesn't already say.
  const max=Math.max(1,...stats.map(s=>s.count));
  const showBars=stats.filter(s=>s.count>0).length>1;
  const bars=showBars?stats.map(s=>'<div class="stat-bar-row"><span class="stat-bar-label">'+esc(s.label)+'</span><div class="stat-bar-track"><i style="width:'+Math.round(s.count/max*100)+'%;background:'+colorFor(s.key)+'"></i></div><b>'+s.count+'</b></div>').join(''):'';
  return '<article class="wf-panel system-card stat-summary-card'+(showBars?'':' stat-summary-compact')+'"><div class="stat-summary-head"><div class="donut" style="--progress:100%;width:56px;height:56px;background:conic-gradient(var(--accent) 0 100%)"><b style="font-size:14px">'+total+'</b></div><div><b>'+esc(title)+'</b><small>'+total+' total'+(showBars?'':' · all '+esc(stats.find(s=>s.count>0)?.label||''))+'</small></div></div>'+(bars?'<div class="stat-bars">'+bars+'</div>':'')+'</article>';
}
function renderWorkPackages(panel) {
  const list=data.work_packages||[];
  const rows=list.map((pkg,index)=>workPackageHTML(pkg,index)).join('');
  const summary=list.length?statSummaryCard('Work packages by state',stateStats(list,p=>p.state,['proposed','admitted','executing','completed','partial','blocked','failed']),list.length):'';
  panel.innerHTML=pageTitle('Work Packages','Bounded Master → Worker execution contracts persisted by BountyPilot.','<span class="record-count">'+list.length+' package'+(list.length===1?'':'s')+'</span>')+summary+'<div class="record-list">'+(rows||empty('No Work Packages are persisted for this Mission.'))+'</div>';
  panel.querySelectorAll('[data-work-package]').forEach(button=>button.onclick=()=>openWorkPackageDossier(button.dataset.workPackage));
}
function renderTasks(panel) {
  const list=data.tasks||[];
  const rows=list.map((task,index)=>taskHTML(task,index)).join('');
  const summary=list.length?statSummaryCard('Tasks by status',stateStats(list,t=>t.status,['completed','executing','queued','blocked','failed']),list.length):'';
  panel.innerHTML=pageTitle('Tasks','Individual durable execution tasks generated inside Work Packages.','<span class="record-count">'+list.length+' task'+(list.length===1?'':'s')+'</span>')+summary+'<div class="record-list">'+(rows||empty('No Tasks are persisted for this Mission.'))+'</div>';
}
function renderTokenUsageGraph(daily){
  const rows=(daily||[]).slice(-14);
  if(!rows.length)return empty('No token usage has been recorded yet.');
  const max=Math.max(1,...rows.map(r=>Number(r.total_tokens||0)));
  const w=760,h=210,p=28,iw=w-p*2,ih=135;
  const pts=rows.map((r,i)=>{const x=p+(rows.length===1?iw/2:i*iw/(rows.length-1));const y=p+ih-(Number(r.total_tokens||0)/max)*ih;return [x,y,r];});
  const path=pts.map((q,i)=>(i?'L':'M')+q[0].toFixed(1)+' '+q[1].toFixed(1)).join(' ');
  const dots=pts.map(q=>'<circle cx="'+q[0].toFixed(1)+'" cy="'+q[1].toFixed(1)+'" r="3.5"><title>'+esc(q[2].date)+' · '+Number(q[2].total_tokens||0).toLocaleString()+' tokens</title></circle>').join('');
  const labels=pts.map(q=>'<text x="'+q[0].toFixed(1)+'" y="190" text-anchor="middle">'+esc(String(q[2].date||'').slice(5))+'</text>').join('');
  return '<div class="token-chart-wrap"><svg class="token-chart" viewBox="0 0 '+w+' '+h+'" role="img" aria-label="Daily total token usage"><g class="token-grid"><line x1="'+p+'" y1="'+p+'" x2="'+(w-p)+'" y2="'+p+'"/><line x1="'+p+'" y1="'+(p+ih/2)+'" x2="'+(w-p)+'" y2="'+(p+ih/2)+'"/><line x1="'+p+'" y1="'+(p+ih)+'" x2="'+(w-p)+'" y2="'+(p+ih)+'"/></g><path d="'+path+'" class="token-line" fill="none"/><g class="token-points">'+dots+'</g><g class="token-labels">'+labels+'</g></svg><div class="token-chart-legend"><span><i></i> Total tokens</span><b>'+Number(rows.at(-1).total_tokens||0).toLocaleString()+'</b><small>latest day</small></div></div>';
}

function renderModelRequestTrace(requests) {
  return (requests||[]).map(item=>'<article class="request-card"><div class="request-head"><div><b>'+esc(item.provider||'provider')+' · '+esc(item.model||'model')+'</b><span>'+esc(item.role||'request')+' · '+fmtDate(item.started_at)+'</span></div>'+badge(item.status||'unknown')+'</div><div class="request-metrics"><span>'+Number(item.total_tokens||0)+' tokens</span><span>'+Number(item.latency_ms||0)+' ms</span><span>'+Number(item.tool_count||0)+' tool calls</span></div></article>').join('') || empty('No model requests recorded for this Mission.');
}

function renderSnapshot() { $('snapshot').innerHTML=[['Mission',mid],['State',stateLabel(data.mission.state)],['Cycle',data.cycle||0],['Evidence',data.evidence.length],['Findings',data.findings.length]].map(([name,value])=>'<div class="snapshot-row"><span>'+esc(name)+'</span><b>'+esc(value)+'</b></div>').join(''); }
function renderChat() {
  const log=$('chat-log'),nearBottom=log.scrollHeight-log.scrollTop-log.clientHeight<100;
  const messages=events.filter(event=>['user.message','chat.message','assistant.message','master.unavailable','run.summary_ready'].includes(event.type)).slice(-150);
  log.innerHTML=messages.map(event=>{
    const payload=event.data||{},user=event.type==='user.message'&&payload.kind!=='program_briefing';
    const text=payload.kind==='program_briefing'?'Program briefing stored. The original text is available under Authorization & scope.':payload.message||payload.text||payload.summary||payload.reason||'Mission summary recorded.';
    return '<article class="chat-msg '+(user?'user':'system')+'"><div class="avatar">'+(user?'U':'<img src="/static/bountypilot-mark.png" alt="BountyPilot">')+'</div><div class="chat-body"><div class="who"><span>'+(user?'YOU':'BOUNTYPILOT')+'</span><time>'+fmtTime(event.ts)+'</time></div>'+esc(typeof text==='string'?text:JSON.stringify(safeDetails(text)))+'</div></article>';
  }).join('')||empty('Ask about the Mission, provide operator guidance, or discuss evidence.');
  if(nearBottom)log.scrollTop=log.scrollHeight;
}

function eventTitle(event) {
  const titles={
    'state.changed':'Mission state changed','run.requested':'Continue requested','run.idle':'Mission is idle',
    'cycle.started':'Decision cycle started','cycle.completed':'Decision cycle completed','master.decision':'Master decision',
    'worker.decision_required':'Worker requested operator review','model.start':'Model request started','model.finish':'Model request finished',
    'model.error':'Model request failed','model.cancelled':'Model request cancelled','task.created':'Task created','task.updated':'Task updated',
    'tool.start':'Tool started','tool.output':'Tool output','tool.finish':'Tool finished','tool.error':'Tool failed',
    'evidence.added':'Evidence saved','finding.added':'Finding recorded','authorization.required':'Authorization review required',
    'authorization.resolved':'Authorization decision resolved','execution.attempt_started':'Execution attempt started',
    'execution.attempt_finished':'Execution attempt finished','run.stop_requested':'STOP requested','run.cancelled':'Cancellation observed',
    'run.summary_ready':'Mission summary'
  };
  return titles[event.type] || String(event.type||'Mission event').replaceAll('.',' ').replaceAll('_',' ');
}
function eventSummary(event) {
  const d=event.data||{};
  return String(d.decision_summary||d.summary||d.message||d.objective||d.command||d.target||d.reason||d.error||d.state||'Recorded event');
}
function eventKind(event) {
  const type=String(event.type||'');
  if(type.includes('error')||type.includes('failed'))return 'error';
  if(type.includes('authorization')||type.includes('operator')||type.includes('stop'))return 'waiting';
  if(type.includes('evidence')||type.includes('finding')||type.includes('verified'))return 'evidence';
  if(type.includes('tool')||type.includes('execution')||type.includes('attempt'))return 'tool';
  if(type.includes('model')||type.includes('master')||type.includes('worker'))return 'model';
  return 'event';
}
function eventCard(event) {
  const d=event.data||{},kind=eventKind(event),target=d.target||d.host||d.url||'';
  const command=d.command||d.input?.command||'';
  const output=d.output||d.stdout||d.result?.output||d.result?.stdout||'';
  const extra={...d};
  delete extra.output; delete extra.stdout; delete extra.result;
  const iconName={error:'triangle-alert',waiting:'circle-help',evidence:'shield-check',tool:'zap',model:'target',event:'circle'}[kind]||'circle';
  return '<article class="timeline-card '+kind+'"><span class="timeline-icon" aria-hidden="true"><svg class="i"><use href="#i-'+iconName+'"/></svg></span><div><div class="timeline-head"><b class="timeline-title">'+esc(eventTitle(event))+'</b>'+badge(d.status||kind)+'</div><div class="timeline-meta"><span>'+fmtDate(event.ts)+'</span><span>#'+esc(event.seq)+'</span>'+(d.provider?'<span>'+esc(d.provider)+'</span>':'')+(target?'<span>'+esc(target)+'</span>':'')+'</div><p class="timeline-summary">'+esc(eventSummary(event))+'</p>'+(command?'<details><summary>Command</summary><code class="terminal-command">'+esc(command)+'</code></details>':'')+(output?'<details><summary>Output</summary><pre class="live-output">'+esc(typeof output==='string'?output:JSON.stringify(safeDetails(output),null,2))+'</pre></details>':'')+(Object.keys(extra).length?'<details><summary>Event details</summary><pre>'+details(extra)+'</pre></details>':'')+'</div></article>';
}
let timelineQuery='', timelineKind='all';
function renderExecution(panel) {
  // Timeline: the full recorded event history, searchable and filterable.
  const hadFocus=document.activeElement&&document.activeElement.id==='tl-q';
  const caret=hadFocus?document.activeElement.selectionStart:0;
  const chat=['user.message','chat.message','assistant.message'];
  const base=events.filter(e=>!chat.includes(e.type));
  const cmdOf=e=>e.data?.command||e.data?.input?.command||'';
  const kinds={all:()=>true,commands:e=>!!cmdOf(e)||/^(tool|execution)\./.test(e.type),decisions:e=>/decision|authorization|operator/.test(e.type),issues:e=>['error','waiting'].includes(eventKind(e))};
  const q=timelineQuery.trim().toLowerCase();
  const rows=base.filter(kinds[timelineKind]||kinds.all).filter(e=>!q||(eventTitle(e)+' '+e.type+' '+cmdOf(e)).toLowerCase().includes(q)).slice(-TIMELINE_LIMIT).reverse();
  const chip=(k,l)=>'<button type="button" class="mc-chip'+(timelineKind===k?' on':'')+'" aria-pressed="'+(timelineKind===k)+'" onclick="setTimelineKind(\''+k+'\')">'+l+'</button>';
  const live=streamState==='live';
  panel.innerHTML=pageTitle('Timeline','Every recorded Mission event. Search and filter without leaving the page.','<span class="mc-live'+(live?' on':'')+'"><i class="dot"></i>'+(live?'Live':'Saved')+'</span>')+
    '<div class="tl-bar"><label class="tl-search"><span class="sr-only">Search events</span>'+ic('search')+'<input id="tl-q" type="search" placeholder="Search events, commands, tools…" value="'+esc(timelineQuery)+'" autocomplete="off"></label><div class="mc-chips" role="group" aria-label="Filter events">'+chip('all','All')+chip('commands','Commands')+chip('decisions','Decisions')+chip('issues','Issues')+'</div><span class="tl-count" aria-live="polite">'+rows.length+' of '+base.length+' events</span></div>'+
    '<div class="execution-log">'+(rows.map(eventCard).join('')||empty(q||timelineKind!=='all'?'No events match this search or filter.':'No events have been recorded yet.'))+'</div>';
  const input=$('tl-q');
  if(input){input.oninput=()=>{timelineQuery=input.value;renderExecution(panel);};if(hadFocus){input.focus();try{input.setSelectionRange(caret,caret);}catch(e){}}}
}
function setTimelineKind(kind){timelineKind=kind;if(currentView==='execution')renderExecution($('page-panel'));}
function terminalStatus(result,busy=false) {
  if(busy) return {label:'RUNNING',tone:'running'};
  if(!result) return {label:'READY',tone:'ready'};
  const error=String(result.error||'').toUpperCase();
  if(error==='DIRECT_RUNTIME_UNAVAILABLE') return {label:'DIRECT TERMINAL UNAVAILABLE',tone:'unavailable'};
  if(error.includes('AUTHORIZATION')) return {label:'AUTHORIZATION REQUIRED',tone:'waiting'};
  if(error.includes('RUNTIME')) return {label:'RUNTIME UNAVAILABLE',tone:'unavailable'};
  if(result.ok===false) return {label:'FAILED',tone:'failed'};
  return {label:'COMPLETED',tone:'completed'};
}
function bindTerminal() {
  const toggle=$('terminal-manual-toggle');
  if(toggle) toggle.onclick=()=>{terminalManualMode=!terminalManualMode;localStorage.setItem('bp-terminal-manual',terminalManualMode?'1':'0');queueRender();};
  const button=$('terminal-run'),input=$('terminal-command-input');if(!button||!input)return;
  input.oninput=()=>{terminalDraft=input.value;};
  button.onclick=async()=>{
    const commandText=input.value.trim();
    if(terminalBusy||!commandText||!mid)return;
    terminalDraft=commandText; terminalBusy=true;button.disabled=true;button.textContent='RUNNING…';
    try {
      const response=await post('/api/missions/'+encodeURIComponent(mid)+'/terminal',{command:commandText});
      terminalResult={...response,command:commandText,ok:response.ok!==false};
      catchUpAfterAction();
    } catch(error){
      terminalResult={ok:false,command:commandText,error:error.message};
    } finally {terminalBusy=false;button.disabled=false;button.textContent='RUN';queueRender();}
  };
}
function renderOperations(panel) {
  const rows=events.filter(event=>/decision|authorization|operator|stop|cancel|error|failed|state\.changed/.test(event.type)).slice(-TIMELINE_LIMIT).reverse();
  const requests=(data.tool_install_requests||[]).filter(item=>item.status==='pending');
  panel.innerHTML=pageTitle('Decisions & activity','Recorded operator decisions and important Mission state changes.')+
    requests.map(item=>'<article class="auth-decision"><div><span class="eyebrow">INSTALLATION REQUEST</span><b>'+esc(item.package||item.tool||item.name||'Requested dependency')+'</b><p class="muted">'+esc(item.reason||'The Mission needs operator approval before installation.')+'</p></div><div class="auth-actions"><button data-install="'+esc(item.request_id||item.id||'')+'" data-action="approve">Approve</button><button data-install="'+esc(item.request_id||item.id||'')+'" data-action="reject">Reject</button></div></article>').join('')+
    '<div class="execution-log">'+(rows.map(eventCard).join('')||empty('No operator decisions or notable activity have been recorded.'))+'</div>';
  panel.querySelectorAll('[data-install]').forEach(button=>button.onclick=()=>resolveInstall(button.dataset.install,button.dataset.action));
}
function renderGovernance(panel) {
  const decisions=data.authorization_decisions||[],scope=data.config||{};
  panel.innerHTML=pageTitle('Authorization & scope','The Program briefing is the authority source. Review exclusions and operator decisions before continuing.')+
    '<div class="scope-grid"><article class="scope-card"><span>Network scope</span><pre>'+esc(scope.network_scope||'No network targets recorded.')+'</pre></article><article class="scope-card"><span>Code scope</span><pre>'+esc(scope.code_scope||'No code repositories recorded.')+'</pre></article><article class="scope-card"><span>Exclusions</span><pre>'+esc(scope.exclusions||'No exclusions recorded.')+'</pre></article><article class="scope-card"><span>Engagement rules</span><pre>'+esc(scope.rules||scope.forbidden_actions||'Review the original Program briefing for testing conditions.')+'</pre></article></div>'+
    '<article class="card"><div class="section-head"><div><b>Original Program briefing</b><span>Preserved source text; inspect it before authorizing any scope amendment.</span></div></div><pre>'+esc(scope.program_details||data.program?.briefing||'No briefing text is available.')+'</pre></article>'+
    '<h3 class="section-heading">Authorization decisions</h3>'+(decisions.slice().reverse().map(decisionCard).join('')||empty('No authorization decisions are waiting for review.'));
  panel.querySelectorAll('[data-auth]').forEach(button=>button.onclick=()=>resolveAuthorization(button.dataset.auth,button.dataset.action));
}
function decisionCard(item) {
  const pending=['requires_operator','pending','pending_operator'].includes(item.status);
  return '<article class="auth-decision '+(item.status==='operator_authorized'?'accepted':item.status?.includes('reject')?'rejected':'')+'"><div><span class="eyebrow">'+esc(item.status||'decision')+'</span><b>'+esc(item.title||item.action||'Proposed operation')+'</b><p class="muted">'+esc(item.target||'Target not recorded')+'</p><small>'+esc(item.reason||'Authorization result recorded.')+'</small></div>'+(pending?'<div class="auth-actions"><button data-auth="'+esc(item.decision_id||item.id||'')+'" data-action="authorize">Authorize target</button><button data-auth="'+esc(item.decision_id||item.id||'')+'" data-action="reject">Reject</button></div>':'')+'</article>';
}
async function resolveAuthorization(decisionId,action) {
  if(!mid||pendingActions.has(decisionId))return;pendingActions.add(decisionId);
  try{const result=await post('/api/missions/'+encodeURIComponent(mid)+'/authorization/resolve',{decision_id:decisionId,action});toast(action==='authorize'?'Authorization recorded. The Mission may continue.':'Proposed operation rejected.', 'good');await load();renderPage('governance');void refreshProgramList();}
  catch(error){toast(error.message,'bad');}finally{pendingActions.delete(decisionId);}
}
async function resolveInstall(requestId,action) {
  if(!mid||!requestId||pendingActions.has(requestId))return;pendingActions.add(requestId);
  try{await post('/api/missions/'+encodeURIComponent(mid)+'/tool-install/resolve',{request_id:requestId,action});await load();renderPage('operations');}
  catch(error){toast(error.message,'bad');}finally{pendingActions.delete(requestId);}
}
function renderEvidence(panel) {
  const list=data.evidence||[];
  const summary=list.length?statSummaryCard('Evidence by kind',stateStats(list,e=>e.kind||'artifact'),list.length):'';
  panel.innerHTML=pageTitle('Evidence','Raw artifacts are authoritative. Summaries and findings are derived views.',badge('evidence',list.length+' artifacts'))+summary+
    '<div class="record-list">'+(list.map(item=>'<article class="evidence-card"><div class="evidence-head"><div><span class="evidence-kind">'+esc(item.kind||'artifact')+'</span><b>'+esc(item.name||item.tool||item.id||'Evidence artifact')+'</b></div>'+badge(item.status||'stored')+'</div><p>'+esc(item.summary||item.description||'Stored evidence artifact.')+'</p><div class="evidence-meta">'+esc(item.id||'')+(item.sha256?' · SHA-256 '+esc(item.sha256):'')+(item.hash?' · SHA-256 '+esc(item.hash):'')+'</div><div class="evidence-links">'+(item.kind==='screenshot'?'<a target="_blank" rel="noopener" href="/api/missions/'+encodeURIComponent(mid)+'/evidence/'+encodeURIComponent(item.id)+'/file">Open screenshot</a>':'')+'</div><details><summary>Inspect stored content</summary><pre>'+esc(typeof item.content==='string'?item.content:JSON.stringify(safeDetails(item.content??item.data??item),null,2))+'</pre></details></article>').join('')||empty('Evidence artifacts saved by the Mission will appear here.'))+'</div>';
}
function renderFindings(panel) {
  const list=data.findings||[];
  const summary=list.length?statSummaryCard('Findings by severity',stateStats(list,f=>f.severity||f.confidence||'unrated',['critical','high','medium','low','unrated']),list.length):'';
  panel.innerHTML=pageTitle('Findings','Candidate claims and verified findings remain distinct.',badge('findings',list.length+' records'))+summary+
    '<div class="record-list">'+(list.map(item=>'<article class="finding-card"><div class="finding-head"><div><span class="eyebrow">'+esc(item.severity||item.confidence||'UNRATED')+'</span><h3>'+esc(item.title||item.name||'Untitled finding')+'</h3></div>'+badge(item.status||item.verification_status||'candidate')+'</div><p>'+esc(item.description||item.summary||'No description was recorded.')+'</p>'+(item.evidence_ids?.length?'<div class="evidence-links">Evidence: '+item.evidence_ids.map(esc).join(', ')+'</div>':'')+(item.verification?'<details><summary>Verification details</summary><pre>'+esc(JSON.stringify(safeDetails(item.verification),null,2))+'</pre></details>':'')+'</article>').join('')||empty('No findings have been recorded. A model proposal alone is not a verified finding.'))+'</div>';
}
async function renderAssurance(panel) {
  const runId=mid,generation=selectionGeneration;
  panel.innerHTML=loading('Loading persisted assurance records…');
  try {
    const result=assuranceCache||await api('/api/missions/'+encodeURIComponent(runId)+'/assurance');
    if(!selectionValid(runId,generation)||currentView!=='assurance')return;assuranceCache=result;
    const groups={investigations:'Investigations',coverage_items:'Coverage',authorization_records:'Authorization',execution_grants:'Execution grants',execution_attempts:'Execution attempts',observations:'Observations',assertions:'Assertions',verification_records:'Verification',decisions:'Decision records'};
    const key=groups[assuranceTab]?assuranceTab:'investigations',rows=result[key]||[];
    panel.innerHTML=pageTitle('Verification & assurance','Persisted execution and evidence-chain records for this Mission.')+'<div class="assurance-tabs" role="tablist">'+Object.entries(groups).map(([id,label])=>'<button role="tab" aria-selected="'+(id===key)+'" class="'+(id===key?'active':'')+'" data-assurance="'+id+'">'+label+' <span>'+((result[id]||[]).length)+'</span></button>').join('')+'</div>'+(rows.map(row=>'<article class="assurance-record"><div class="assurance-head"><b>'+esc(row.title||row.question||row.claim||row.action||row.id||'Record')+'</b>'+badge(row.status||row.state||'recorded')+'</div><p>'+esc(row.summary||row.reason||row.target||row.description||'Persisted assurance record.')+'</p><div class="evidence-meta">'+esc(row.id||'')+(row.created_at?' · '+fmtDate(row.created_at):'')+'</div><details><summary>Record fields</summary><pre>'+details(row)+'</pre></details></article>').join('')||empty('No '+groups[key].toLowerCase()+' records are available for this Mission.'));
    panel.querySelectorAll('[data-assurance]').forEach(button=>button.onclick=()=>{assuranceTab=button.dataset.assurance;renderAssurance(panel);});
  } catch(error){if(selectionValid(runId,generation))errorView(panel,error);}
}
async function renderReports(panel) {
  const runId=mid,generation=selectionGeneration;
  panel.innerHTML=pageTitle('Reports','Generate and inspect the Mission report artifacts.')+'<div class="report-grid"><article class="report-card"><span class="report-icon"><svg class="i"><use href="#i-file-text"/></svg></span><h3>Markdown report</h3><p>Readable report with findings and evidence references.</p><a href="/api/missions/'+encodeURIComponent(runId)+'/report/download">Download Markdown</a></article><article class="report-card"><span class="report-icon"><svg class="i"><use href="#i-layout-template"/></svg></span><h3>HTML report</h3><p>Open the formatted report in a separate tab.</p><a target="_blank" rel="noopener" href="/api/missions/'+encodeURIComponent(runId)+'/report/html">Open HTML report</a></article><article class="report-card"><span class="report-icon"><svg class="i"><use href="#i-file-json"/></svg></span><h3>JSON data</h3><p>Structured report output for downstream review.</p><a target="_blank" rel="noopener" href="/api/missions/'+encodeURIComponent(runId)+'/report/json">Open JSON report</a></article></div><article class="card report-preview"><div class="section-head"><div><b>Report preview</b><span>Loaded from the Mission report endpoint.</span></div><button id="report-refresh">Refresh</button></div><div id="report-content">'+loading('Loading report…')+'</div></article>';
  const loadReport=async()=>{const node=$('report-content');node.innerHTML=loading('Loading report…');try{const response=await fetch('/api/missions/'+encodeURIComponent(runId)+'/report');if(!response.ok)throw new Error('HTTP '+response.status);const report=await response.text();if(selectionValid(runId,generation)&&currentView==='reports')node.innerHTML='<pre>'+esc(report||'No report content has been generated yet.')+'</pre>';}catch(error){if(selectionValid(runId,generation))node.innerHTML='<div class="notice bad">'+esc(error.message)+'</div>';}};
  $('report-refresh').onclick=loadReport;await loadReport();
}
async function createMissionForProgram() {
  if(!data?.program?.id||pendingActions.has('new-mission'))return;
  pendingActions.add('new-mission');
  try {
    const result=await post('/api/programs/'+encodeURIComponent(data.program.id)+'/run',{autopilot:true});
    if(!result.created) throw new Error(result.error||'A new Mission could not be created.');
    await openProgram(result.run_id);
  } catch(error) { toast(error.message,'bad'); } finally { pendingActions.delete('new-mission'); }
}
async function renderMissions(panel) {
  const runId=mid,generation=selectionGeneration;panel.innerHTML=loading('Loading Program Missions…');
  try{const list=await api('/api/missions');if(!selectionValid(runId,generation)||currentView!=='missions')return;const runs=list.filter(item=>item.program_id===data.program?.id);
    panel.innerHTML=pageTitle('Missions','Persisted assessment runs for this Program.','<button id="new-mission-from-program" class="primary">New Mission</button>')+(runs.map(item=>'<article class="history-card"><div class="history-copy"><div class="history-title-row"><b>'+esc(item.name||item.id)+'</b>'+badge(item.state)+'</div><div class="history-meta-row"><span>'+esc(item.id)+'</span><span>Updated '+fmtDate(item.updated)+'</span></div></div><div class="history-actions"><button data-open-mission="'+esc(item.id)+'">Open Mission</button></div></article>').join('')||empty('This Program has no saved Missions.'));
    const create=$('new-mission-from-program');if(create)create.onclick=createMissionForProgram;
    panel.querySelectorAll('[data-open-mission]').forEach(button=>button.onclick=()=>openProgram(button.dataset.openMission));
  }catch(error){if(selectionValid(runId,generation))errorView(panel,error);}
}
async function renderHistory(panel) {
  const generation=selectionGeneration;panel.innerHTML=loading('Loading Programs…');
  try{const list=await api('/api/programs');if(generation!==selectionGeneration||currentView!=='projects')return;
    panel.innerHTML=pageTitle('Program history','Persistent Programs and their latest Mission state.','<button id="new-program-from-history" class="primary">New Program</button>')+(list.map(item=>'<article class="history-card"><div class="history-copy"><div class="history-title-row"><b>'+esc(item.name)+'</b>'+badge(item.active_run?.state||item.state)+'</div><p class="muted">'+esc(item.goal||'Authorized security assessment')+'</p><div class="history-meta-row"><span>'+esc(item.platform||'Generic')+'</span><span>'+Number(item.run_count||0)+' Missions</span><span>Updated '+fmtDate(item.updated)+'</span></div></div><div class="history-actions">'+(item.active_run_id?'<button data-open-mission="'+esc(item.active_run_id)+'">Open latest Mission</button>':'<button disabled>No Mission yet</button>')+'<button data-pin-program="'+esc(item.id)+'">'+(item.pinned?'Unpin':'Pin')+'</button><button class="danger-outline" data-delete-program="'+esc(item.id)+'" data-program-name="'+esc(item.name)+'">Delete</button></div></article>').join('')||empty('Programs you create will be listed here.'));
    const newButton=$('new-program-from-history'); if(newButton)newButton.onclick=()=>clearForm();
    panel.querySelectorAll('[data-open-mission]').forEach(button=>button.onclick=()=>openProgram(button.dataset.openMission));panel.querySelectorAll('[data-pin-program]').forEach(button=>button.onclick=()=>toggleProgramPin(button.dataset.pinProgram));panel.querySelectorAll('[data-delete-program]').forEach(button=>button.onclick=()=>deleteProgramFromHistory(button.dataset.deleteProgram,button.dataset.programName));
  }catch(error){if(generation===selectionGeneration)errorView(panel,error);}
}
async function deleteProgramFromHistory(pid,name){
  if(!pid)return;
  const confirmed=window.confirm('Permanently delete Program "'+name+'" and its saved Missions, tasks, evidence, events and program memory? This cannot be undone.');
  if(!confirmed)return;
  try{const result=await fetch('/api/programs/'+encodeURIComponent(pid),{method:'DELETE',headers:{'Accept':'application/json'}});const body=await result.json().catch(()=>({}));if(!result.ok||body.ok===false)throw new Error(body.error||'Program deletion failed.');if(mid&&data?.program?.id===pid){clearForm({push:true});}await refreshProgramList();if(currentView==='projects')renderPage('projects');toast('Program deleted from history.','good');}catch(error){toast(error.message,'bad');}
}

async function renderAITools(panel) {
  const generation=selectionGeneration;panel.innerHTML=loading('Checking configured providers and integrations…');
  try{const [system,integrations,db]=await Promise.all([api('/api/system/overview'+(mid?'?mid='+encodeURIComponent(mid):'')),api('/api/system/integrations'),api('/api/system/database')]);
    if(generation!==selectionGeneration||currentView!=='ai-tools')return;
    const providerEntries=Object.entries(system.providers||system.models||{});
    const modelCards=providerEntries.map(([name,item])=>{
      const summary=item.inference_verified?'Successful inference recorded.':item.reachable?'Endpoint reachable; inference is unverified.':item.configured?'Configured but unreachable.':'Not configured.';
      // The backend already returns the precise reason a provider is not ready
      // (LOCAL_MODELS_DISABLED / LOCAL_MODEL_NOT_LOADED / MULTIPLE_LOCAL_MODEL_INSTANCES,
      // an HTTP status, or a connection error) - show it instead of hiding it
      // behind a generic three-state summary, so a failed verification is
      // actionable from this screen alone.
      const reason=!item.inference_verified&&(item.error||item.instance_error)?'<p class="connection-detail diag"><b>Reason:</b> '+esc(item.error||item.instance_error)+'</p>':'';
      const instances=name==='local'&&item.loaded_instance_count!=null?'<p class="connection-detail">Loaded instances: '+esc(String(item.loaded_instance_count))+(item.model_key?' ('+esc(item.model_key)+')':'')+'</p>':'';
      return '<article class="system-card provider-system-card"><div class="system-card-head"><div class="provider-title"><div><span class="eyebrow">MODEL</span><h3>'+esc(name)+'</h3></div></div>'+badge(item.state||'unknown',String(item.state||'unknown').replaceAll('_',' '))+'</div><p class="connection-detail">'+esc(item.model||item.detail||'Provider status reported by BountyPilot.')+'</p><p class="connection-detail">'+esc(summary)+'</p>'+instances+reason+'<div class="provider-actions"><button data-test-provider="'+esc(name)+'">Test inference</button></div></article>';
    }).join('');
    const integrationRows=(integrations.integrations||integrations||[]);const integrationItems=Array.isArray(integrationRows)?integrationRows:Object.entries(integrationRows).map(([name,value])=>({name,...value}));
    const integrationHTML=integrationItems.map(item=>{
      // capability is a short always-present description; error (when set) is
      // the actual diagnostic - e.g. the captured HexStrike MCP stdio stderr
      // tail. Previously `capability||error` meant error was never shown
      // because capability is always truthy. Show both when the integration
      // is not actually usable.
      const notReady=!(item.usable||item.healthy);
      const diag=notReady&&item.error?'<p class="connection-detail diag"><b>Diagnostic:</b> '+esc(item.error)+'</p>':'';
      return '<article class="system-card integration-system-card"><div class="system-card-head"><div class="provider-title"><div><span class="eyebrow">INTEGRATION</span><h3>'+esc(item.name||item.id||'Integration')+'</h3></div></div>'+badge(item.state||'unknown',String(item.state||'unknown').replaceAll('_',' '))+'</div><p class="connection-detail">'+esc(item.capability||'Status reported by integration health check.')+'</p>'+diag+(item.tool_count!=null?'<p class="connection-detail">Tools discovered: '+esc(String(item.tool_count))+'</p>':'')+'</article>';
    }).join('');
    const toolRows=system.tools?.tools||[];const usage=system.usage?.totals||{};
    const memory=system.memory?.embedding||{};
    const memoryState=!memory.enabled?'disabled':Number(memory.pending_items||0)>0?'pending':'ready';
    const memoryHTML='<section class="platform-section"><div class="section-head"><div><h3>Memory & retrieval</h3><span>Program-isolated memory; raw evidence and the database remain authoritative.</span></div>'+badge(memoryState,memoryState==='pending'?'Embeddings pending':memoryState==='disabled'?'Embeddings disabled':'Embedding service enabled')+'</div><div class="platform-grid memory-state-grid"><article class="system-card"><div class="system-card-head"><div><span class="eyebrow">SEMANTIC INDEX</span><h3>'+esc(memory.model||'Embedding model not configured')+'</h3></div>'+badge(memory.enabled?'enabled':'disabled')+'</div><p class="connection-detail">'+esc(memory.url||'Embedding endpoint not configured')+'</p><div class="runtime-kv large"><span>Memory items <b>'+Number(memory.total_items||0)+'</b></span><span>Embedded <b>'+Number(memory.embedded_items||0)+'</b></span><span>Pending <b>'+Number(memory.pending_items||0)+'</b></span></div><p class="connection-detail">Pending records are indexed during mission context preparation. If embeddings are unavailable, BountyPilot falls back to lexical retrieval; it does not replace raw evidence.</p></article></div></section>';
    const usageHTML='<section class="usage-panel"><div class="section-head"><div><h3>Token usage</h3><span>'+(mid?'Selected Mission':'All Missions')+'</span></div><b class="usage-total">'+Number(usage.total_tokens||0).toLocaleString()+' total</b></div><div class="metric-grid">'+[['Requests',usage.requests||0],['Successful',usage.successful||0],['Input tokens',usage.input_tokens||0],['Output tokens',usage.output_tokens||0],['Errors',usage.errors||0],['Retries',usage.retries||0],['Avg latency',Number(usage.avg_latency_ms||0)+' ms'],['Context chars',usage.context_chars||0]].map(([label,value])=>'<div class="metric">'+esc(label)+'<b>'+esc(value)+'</b></div>').join('')+'</div><div class="token-chart-card"><h4>Daily token usage</h4>'+renderTokenUsageGraph(system.usage?.daily||[])+'</div></section>';
    let requestHTML='';if(mid){try{const reqs=await api('/api/missions/'+encodeURIComponent(mid)+'/model-requests?limit=120');if(generation!==selectionGeneration)return;requestHTML='<section class="usage-panel"><div class="section-head"><div><h3>Recent request trace</h3><span>Provider, outcome and usage metadata; no raw model reasoning is shown.</span></div></div>'+renderModelRequestTrace(reqs.requests)+'</section>';}catch(error){requestHTML='<section class="usage-panel"><h3>Recent request trace</h3><p class="muted">'+esc(error.message)+'</p></section>';}}
    panel.innerHTML=pageTitle('Models & tools','Platform-level configuration is separated into Models, Tools and Runtime. Live operational state remains truthful and backend-sourced.')+'<div class="notice"><div><b>Test inference can resume waiting Missions.</b>A successful provider test may automatically resume Missions waiting for that provider.</div></div><section class="platform-section"><div class="section-head"><div><h3>Models</h3><span>MASTER and WORKER provider configuration.</span></div></div><div class="platform-grid models-grid">'+(modelCards||empty('No model provider status is available.'))+'</div></section><section class="platform-section"><div class="section-head"><div><h3>Tools & integrations</h3><span>Integration health and tool inventory are separate from model state.</span></div><button id="tools-refresh">Refresh status</button></div><div class="platform-grid tools-grid">'+(integrationHTML||empty('No integration status is available.'))+'</div><div class="capability-list">'+(toolRows.map(item=>'<span class="tool-pill"><b>'+esc(item.tool||item.name||item.id||'Tool')+'</b><small>'+esc(item.status||item.state||'available')+'</small></span>').join('')||empty('No tool inventory is currently available.'))+'</div></section><section class="platform-section"><div class="section-head"><div><h3>Runtime</h3><span>Execution environment telemetry.</span></div></div><div class="platform-grid runtime-grid"><article class="system-card runtime-system-card"><div class="system-card-head"><div><span class="eyebrow">EXECUTOR</span><h3>Kali Linux</h3></div>'+badge(runtimeCache?.state||'unknown',String(runtimeCache?.state||'unknown').replaceAll('_',' '))+'</div><div class="runtime-kv large"><span>IP <b>'+esc(runtimeCache?.host_ip||'—')+'</b></span><span>CPU <b>'+esc(runtimeCache?.cpu_percent!=null?runtimeCache.cpu_percent+'%':'—')+'</b></span><span>RAM <b>'+esc(runtimeCache?.ram_percent!=null?runtimeCache.ram_percent+'%':'—')+'</b></span><span>Disk <b>'+esc(runtimeCache?.disk_percent!=null?runtimeCache.disk_percent+'%':'—')+'</b></span></div></article></div></section>'+memoryHTML+usageHTML+requestHTML+'<div class="system-footer"><span>Database: '+esc(db.journal_mode||db.status||'available')+'</span><span>Mission: '+esc(mid||'None selected')+'</span></div>';
    panel.querySelectorAll('[data-test-provider]').forEach(button=>button.onclick=()=>testProvider(button.dataset.testProvider));
    const refresh=$('tools-refresh');if(refresh)refresh.onclick=async()=>{refresh.disabled=true;refresh.textContent='Refreshing…';try{await api('/api/system/health?force=true');await api('/api/system/tools');await renderAITools(panel);}catch(error){toast(error.message,'bad');refresh.disabled=false;refresh.textContent='Refresh status';}};
  }catch(error){if(generation===selectionGeneration)errorView(panel,error);}
}
async function testProvider(provider) {
  const key='provider:'+provider;if(pendingActions.has(key))return;pendingActions.add(key);
  const button=document.querySelector('[data-test-provider="'+CSS.escape(provider)+'"]');
  // A real local/router round trip can take several seconds (model dispatch,
  // a VM NAT hop); a static "Testing…" with no feedback for that long reads
  // as hung. Count elapsed seconds so it's visibly still working.
  const t0=Date.now();let tick=null;
  if(button){button.disabled=true;button.textContent='Testing… 0s';tick=setInterval(()=>{if(button.isConnected)button.textContent='Testing… '+Math.round((Date.now()-t0)/1000)+'s';},1000);}
  try{const result=await post('/api/models/test?provider='+encodeURIComponent(provider));toast(result.ok?provider+' inference succeeded.':provider+' inference was not verified: '+(result.error||'unknown result'),result.ok?'good':'bad');indicatorCache=null;await refreshSystemIndicators(true);if(currentView==='ai-tools')renderPage('ai-tools');}
  catch(error){toast(error.message,'bad');}
  finally{pendingActions.delete(key);if(tick)clearInterval(tick);}
}
function renderTokenUsageGraph(daily){
  const rows=(daily||[]).slice(-14);
  if(!rows.length)return empty('No token usage has been recorded yet.');
  const max=Math.max(1,...rows.map(r=>Number(r.total_tokens||0)));
  const w=760,h=210,p=28,iw=w-p*2,ih=135;
  const pts=rows.map((r,i)=>{const x=p+(rows.length===1?iw/2:i*iw/(rows.length-1));const y=p+ih-(Number(r.total_tokens||0)/max)*ih;return [x,y,r];});
  const path=pts.map((q,i)=>(i?'L':'M')+q[0].toFixed(1)+' '+q[1].toFixed(1)).join(' ');
  const dots=pts.map(q=>'<circle cx="'+q[0].toFixed(1)+'" cy="'+q[1].toFixed(1)+'" r="3.5"><title>'+esc(q[2].date)+' · '+Number(q[2].total_tokens||0).toLocaleString()+' tokens</title></circle>').join('');
  const labels=pts.map(q=>'<text x="'+q[0].toFixed(1)+'" y="190" text-anchor="middle">'+esc(String(q[2].date||'').slice(5))+'</text>').join('');
  return '<div class="token-chart-wrap"><svg class="token-chart" viewBox="0 0 '+w+' '+h+'" role="img" aria-label="Daily total token usage"><g class="token-grid"><line x1="'+p+'" y1="'+p+'" x2="'+(w-p)+'" y2="'+p+'"/><line x1="'+p+'" y1="'+(p+ih/2)+'" x2="'+(w-p)+'" y2="'+(p+ih/2)+'"/><line x1="'+p+'" y1="'+(p+ih)+'" x2="'+(w-p)+'" y2="'+(p+ih)+'"/></g><path d="'+path+'" class="token-line" fill="none"/><g class="token-points">'+dots+'</g><g class="token-labels">'+labels+'</g></svg><div class="token-chart-legend"><span><i></i> Total tokens</span><b>'+Number(rows.at(-1).total_tokens||0).toLocaleString()+'</b><small>latest day</small></div></div>';
}

function renderModelRequestTrace(requests) {
  return (requests||[]).map(item=>'<article class="request-card"><div class="request-head"><div><b>'+esc(item.provider||'provider')+' · '+esc(item.model||'model')+'</b><span>'+esc(item.role||'request')+' · '+fmtDate(item.started_at)+'</span></div>'+badge(item.status||'unknown')+'</div><div class="request-metrics"><span>'+Number(item.total_tokens||0)+' tokens</span><span>'+Number(item.latency_ms||0)+' ms</span><span>'+Number(item.tool_count||0)+' tool calls</span></div></article>').join('') || empty('No model requests recorded for this Mission.');
}

function renderSnapshot() { $('snapshot').innerHTML=[['Program',data.program?.name||'—'],['Mission',data.mission.name||'—'],['State',stateLabel(data.mission.state)],['Cycle',data.cycle||0],['Evidence',data.evidence.length],['Findings',data.findings.length]].map(([name,value])=>'<div class="snapshot-row"><span>'+esc(name)+'</span><b>'+esc(value)+'</b></div>').join(''); }


function openNewProgram(){ clearForm({push:true,view:'coverage'}); $('program_details')?.focus(); }
async function createProgram() {
  const detailsValue=$('program_details').value.trim();if(!detailsValue){$('program_details').focus();toast('Enter the Program authorization briefing before creating a Program.','bad');return;}
  const button=$('create');if(button.disabled)return;button.disabled=true;button.textContent='Creating Program…';
  try{const result=await post('/api/programs',{program_details:detailsValue,target:$('program_target').value.trim(),autopilot:$('autopilot').checked});if(!result.run_id)throw new Error(result.error||'The server did not return a Mission.');await openProgram(result.run_id);void refreshProgramList();}
  catch(error){toast(error.message,'bad');}finally{button.disabled=false;button.innerHTML='Create Program <span>'+ic('arrow-right')+'</span>';}
}

async function toggleAutopilot() {
  if(!mid||!data||pendingActions.has('autopilot'))return;
  const button=$('autopilot-toggle');
  const enabled=!Boolean(data.config?.autopilot);
  pendingActions.add('autopilot');if(button)button.disabled=true;
  try {
    const result=await post('/api/missions/'+encodeURIComponent(mid)+'/autopilot',{enabled});
    if(!result.ok)throw new Error(result.error||'Autopilot setting was not saved.');
    data.config={...(data.config||{}),autopilot:enabled};
    toast(enabled?'Autopilot enabled. Press Continue if this Mission is paused.':'Autopilot disabled. The current Work Package may finish before the Mission pauses.', 'good');
    renderRunStats();
    catchUpAfterAction();
  } catch(error) { toast(error.message,'bad'); }
  finally {pendingActions.delete('autopilot');if(button)button.disabled=!mid||['COMPLETED','FAILED','CANCELLED'].includes(String(data?.mission?.state||'').toUpperCase());}
}

async function continueMission() {
  if(!mid||runBusy||$('run').disabled)return;runBusy=true;renderRunStats();
  try{const result=await post('/api/missions/'+encodeURIComponent(mid)+'/run');if(!result.started&&!result.running)throw new Error(result.error||'Mission did not start.');toast('Continue requested.');catchUpAfterAction();}
  catch(error){toast(error.message,'bad');}finally{runBusy=false;renderRunStats();}
}
async function stopMission() {
  if(!mid||stopBusy||$('stop').disabled)return;stopBusy=true;renderRunStats();
  try{const result=await post('/api/missions/'+encodeURIComponent(mid)+'/cancel');if(!result.cancelled)throw new Error(result.error||'STOP was not accepted.');toast('STOP requested. Waiting for the active work to acknowledge cancellation.');catchUpAfterAction();}
  catch(error){toast(error.message,'bad');}finally{stopBusy=false;renderRunStats();}
}
async function sendChat() {
  const input=$('chat-input'),message=input.value.trim();if(!mid||!message||pendingActions.has('chat'))return;pendingActions.add('chat');$('chat-send').disabled=true;
  try{await post('/api/missions/'+encodeURIComponent(mid)+'/chat',{message});input.value='';catchUpAfterAction();}
  catch(error){toast(error.message,'bad');}finally{pendingActions.delete('chat');$('chat-send').disabled=false;}
}
function connectionState(item){return item?.state||(item?.inference_verified?'ready':item?.reachable?'reachable':item?.configured?'configured':'offline');}
function connectionCard(name,role,item,extra=''){const state=connectionState(item);return '<article class="connection-detail-card"><div class="connection-detail-main"><b>'+esc(name)+'</b><small>'+esc(role)+'</small></div><span class="connection-state '+esc(state)+'"><i class="dot"></i>'+esc(String(state).replaceAll('_',' '))+'</span><div class="connection-detail-meta">'+esc(extra||((item?.latency_ms!=null?item.latency_ms+' ms':'No latency recorded')) )+'</div></article>'; }
function renderConnectionPopover(tab=connectionTab){
  connectionTab=tab;
  const pop=$('connection-popover'),body=$('connection-popover-body'); if(!pop||!body)return;
  document.querySelectorAll('[data-connection-tab]').forEach(btn=>{const active=btn.dataset.connectionTab===connectionTab;btn.classList.toggle('active',active);btn.setAttribute('aria-selected',active?'true':'false');});
  const models=indicatorCache?.models||{}, integrations=indicatorCache?.integrations||{};
  if(connectionTab==='models'){body.innerHTML='<div class="connection-detail-grid">'+connectionCard('Model Router','MASTER',models.router,models.router?.model||'Foundry / Router')+connectionCard('Qwen3-14B','WORKER',models.local,models.local?.model||'LM Studio local model')+'</div>';}
  else if(connectionTab==='tools'){body.innerHTML='<div class="connection-detail-grid">'+connectionCard('Burp MCP','INTEGRATION',integrations.burp_mcp,'MCP endpoint · '+(integrations.burp_mcp?.latency_ms!=null?integrations.burp_mcp.latency_ms+' ms':'not measured'))+connectionCard('HexStrike','INTEGRATION',integrations.hexstrike_mcp,'MCP endpoint · '+(integrations.hexstrike_mcp?.latency_ms!=null?integrations.hexstrike_mcp.latency_ms+' ms':'not measured'))+'</div>';}
  else {body.innerHTML='<div class="connection-detail-grid">'+connectionCard('Kali Linux','EXECUTOR',runtimeCache,runtimeCache?.host_ip||'Runtime telemetry')+'<article class="connection-detail-card runtime-summary"><div><b>Runtime telemetry</b><small>Current host state</small></div><div class="runtime-kv"><span>CPU <b>'+esc(runtimeCache?.cpu_percent!=null?runtimeCache.cpu_percent+'%':'—')+'</b></span><span>RAM <b>'+esc(runtimeCache?.ram_percent!=null?runtimeCache.ram_percent+'%':'—')+'</b></span><span>Disk <b>'+esc(runtimeCache?.disk_percent!=null?runtimeCache.disk_percent+'%':'—')+'</b></span></div></article></div>';}
  pop.classList.remove('hidden'); $('bp-connection')?.setAttribute('aria-expanded','true');
}
function showConnections(){
  const pop=$('connection-popover'); if(!pop)return;
  if(pop.classList.contains('hidden')){
    renderConnectionPopover(connectionTab); pop.classList.remove('hidden'); $('bp-connection')?.setAttribute('aria-expanded','true');
    // Opening the popover shows whatever is already known - it must not itself
    // be a refresh trigger. Only the explicit Refresh status button (and app
    // start) fetch fresh state; see refreshSystemIndicators's verify/always
    // params. The one exception is the very first open of a session, where
    // nothing has been fetched yet at all and the popover would otherwise be
    // empty.
    if(!indicatorCache) void Promise.all([refreshSystemIndicators(false,false),refreshRuntimeStatus()]).then(()=>renderConnectionPopover(connectionTab)).catch(()=>renderConnectionPopover(connectionTab));
  } else closeConnections();
}
function closeConnections(){const pop=$('connection-popover');if(pop)pop.classList.add('hidden');$('bp-connection')?.setAttribute('aria-expanded','false');}

function operatorInitials(name){const parts=String(name||'').trim().split(/\s+/).filter(Boolean);return (parts.length>=2?parts[0][0]+parts.at(-1)[0]:String(name||'OP').slice(0,2)).toUpperCase();}
function applyOperatorProfile(){const name=(localStorage.getItem('bp-operator-name')||operatorDefaults.name).trim()||operatorDefaults.name;const role=(localStorage.getItem('bp-operator-role')||operatorDefaults.role).trim()||operatorDefaults.role;const avatar=localStorage.getItem('bp-operator-avatar')||'';const nameNode=$('operator-name'),detail=$('operator-detail'),avatarNode=$('operator-avatar');if(nameNode)nameNode.textContent=name;if(detail)detail.textContent=role;if(avatarNode){avatarNode.textContent=operatorInitials(name);avatarNode.style.backgroundImage=avatar?'url("'+avatar.replace(/\"/g,'')+'")':'';avatarNode.classList.toggle('has-image',!!avatar);}}
function showOperatorProfile(){const content=$('bp-modal-content');if(!content)return;const name=(localStorage.getItem('bp-operator-name')||operatorDefaults.name);const role=(localStorage.getItem('bp-operator-role')||operatorDefaults.role);const avatar=localStorage.getItem('bp-operator-avatar')||'';content.innerHTML='<h2 id="bp-modal-title" class="bp-modal-title">Operator profile</h2><p class="bp-modal-subtitle">Change the operator identity shown in the control plane. This is a local UI profile and does not change authorization ownership.</p><section class="operator-profile-form"><div class="operator-profile-preview"><span id="operator-profile-avatar" class="operator-profile-avatar">'+esc(operatorInitials(name))+'</span><div><b>'+esc(name)+'</b><small>'+esc(role)+'</small></div></div><label>Operator name<input id="operator-profile-name" value="'+esc(name)+'" maxlength="80"></label><label>Role / label<input id="operator-profile-role" value="'+esc(role)+'" maxlength="80"></label><label>Profile picture <span class="muted">(optional)</span><input id="operator-profile-file" type="file" accept="image/*"><small class="profile-hint">Choose an image from Kali; it stays in this browser profile.</small></label><div class="operator-profile-actions"><button id="operator-profile-reset">Reset</button><button id="operator-profile-save" class="primary">Save profile</button></div></section>';if(avatar){const preview=$('operator-profile-avatar');preview.style.backgroundImage='url("'+avatar.replace(/\"/g,'')+'")';preview.textContent='';preview.classList.add('has-image');}const file=$('operator-profile-file');if(file)file.onchange=()=>{const selected=file.files?.[0];if(!selected)return;const reader=new FileReader();reader.onload=()=>{localStorage.setItem('bp-operator-avatar',String(reader.result||''));showOperatorProfile();};reader.readAsDataURL(selected);};$('operator-profile-save').onclick=()=>{localStorage.setItem('bp-operator-name',$('operator-profile-name').value.trim()||operatorDefaults.name);localStorage.setItem('bp-operator-role',$('operator-profile-role').value.trim()||operatorDefaults.role);applyOperatorProfile();hideSettings();toast('Operator profile updated.','good');};$('operator-profile-reset').onclick=()=>{localStorage.removeItem('bp-operator-name');localStorage.removeItem('bp-operator-role');localStorage.removeItem('bp-operator-avatar');applyOperatorProfile();hideSettings();toast('Operator profile reset.');};$('bp-modal').classList.remove('hidden');$('bp-operator')?.setAttribute('aria-expanded','true');}

function applyAppearance() {
  let storedBase=localStorage.getItem('bp-base-theme');
  const legacyTheme=localStorage.getItem('bp-theme');
  if(!storedBase && legacyTheme){ storedBase=legacyTheme==='light'?'light':'dark'; if(legacyTheme==='glass')localStorage.setItem('bp-glass-layer','1'); localStorage.setItem('bp-base-theme',storedBase); }
  if(storedBase==='blue') storedBase='dark';
  // v12.0 Red & White redesign: light is the default base theme now - dark
  // remains a full, deliberately-tuned alternate (not an inversion), but a
  // first-time visitor with nothing saved yet gets light.
  const base=['dark','light'].includes(storedBase)?storedBase:'light';
  if(!localStorage.getItem('bp-appearance-v2')){localStorage.setItem('bp-appearance-v2','1');if(localStorage.getItem('bp-glass-layer')===null)localStorage.setItem('bp-glass-layer','0');}
  const glass=localStorage.getItem('bp-glass-layer')==='1';
  const density=['compact','comfortable'].includes(localStorage.getItem('bp-density'))?localStorage.getItem('bp-density'):'compact';
  const reduceMotion=localStorage.getItem('bp-reduce-motion')==='1';
  const terminalSize=['small','medium','large'].includes(localStorage.getItem('bp-terminal-size'))?localStorage.getItem('bp-terminal-size'):'medium';
  const workspaceLayout=['balanced','focus','wide'].includes(localStorage.getItem('bp-workspace-layout'))?localStorage.getItem('bp-workspace-layout'):'balanced';
  const showContext=localStorage.getItem('bp-show-context')!=='0';
  const showMetrics=localStorage.getItem('bp-show-metrics')!=='0';
  const showRuntime=localStorage.getItem('bp-show-runtime')!=='0';
  const compactNav=localStorage.getItem('bp-compact-nav')==='1';
  const showDossier=localStorage.getItem('bp-show-dossier')!=='0';
  const showAttention=localStorage.getItem('bp-show-attention')!=='0';
  const showEvents=localStorage.getItem('bp-show-events')!=='0';
  const showTerminal=localStorage.getItem('bp-show-terminal')!=='0';
  const showSupport=localStorage.getItem('bp-show-support')!=='0';
  document.body.classList.remove('theme-dark','theme-light','glass-layer','density-compact','density-comfortable','reduce-motion','terminal-small','terminal-medium','terminal-large','workspace-balanced','workspace-focus','workspace-wide','hide-context','hide-metrics','hide-runtime','nav-compact','hide-wf-dossier','hide-wf-attention','hide-wf-events','hide-wf-terminal','hide-wf-support');
  document.body.classList.add('theme-'+base,'density-'+density,'terminal-'+terminalSize,'workspace-'+workspaceLayout);
  if(!showContext)document.body.classList.add('hide-context'); if(!showMetrics)document.body.classList.add('hide-metrics'); if(!showRuntime)document.body.classList.add('hide-runtime'); if(compactNav)document.body.classList.add('nav-compact');
  if(!showDossier)document.body.classList.add('hide-wf-dossier'); if(!showAttention)document.body.classList.add('hide-wf-attention'); if(!showEvents)document.body.classList.add('hide-wf-events'); if(!showTerminal)document.body.classList.add('hide-wf-terminal'); if(!showSupport)document.body.classList.add('hide-wf-support');
  if(glass) document.body.classList.add('glass-layer'); if(reduceMotion) document.body.classList.add('reduce-motion');
  const chip=$('glass-toggle'); if(chip) chip.setAttribute('aria-pressed', glass?'true':'false');
  const collapseBtn=$('sidebar-collapse-toggle');
  if(collapseBtn){
    collapseBtn.setAttribute('aria-expanded', compactNav?'false':'true');
    collapseBtn.setAttribute('aria-label', compactNav?'Expand sidebar':'Collapse sidebar');
    collapseBtn.title=compactNav?'Expand sidebar':'Collapse sidebar';
    collapseBtn.innerHTML='<svg class="i" aria-hidden="true"><use href="#i-chevrons-'+(compactNav?'right':'left')+'"/></svg>';
  }
  return {base,glass,density,reduceMotion,terminalSize,workspaceLayout,showContext,showMetrics,showRuntime,compactNav,showDossier,showAttention,showEvents,showTerminal,showSupport};
}
function toggleSidebarCollapsed(){
  const compact=localStorage.getItem('bp-compact-nav')==='1';
  localStorage.setItem('bp-compact-nav', compact?'0':'1');
  applyAppearance();
  const nav=$('nav-layout'); if(nav) nav.value=compact?'expanded':'compact';
}
function showSettings() {
  const modal=$('bp-modal'),content=$('bp-modal-content');modalReturnFocus=document.activeElement;
  content.innerHTML='<h2 id="bp-modal-title" class="bp-modal-title">Settings & appearance</h2><p class="bp-modal-subtitle">Theme, density, motion and terminal presentation are independent UI preferences. Operational behavior and authorization are unchanged.</p><section class="bp-settings-section"><div class="bp-settings-label">Base theme</div><div class="bp-theme-showcase">'+[['dark','Dark','Operational security console'],['light','White','Clean light operational workspace']].map(([value,label,desc])=>'<button class="bp-theme-card" data-theme="'+value+'"><span class="bp-theme-preview '+value+'-preview"><i></i><i></i><i></i></span><b>'+label+'</b><small>'+esc(desc)+'</small></button>').join('')+'</div></section><section class="bp-settings-section settings-grid"><label>UI density<select id="ui-density"><option value="compact">Compact</option><option value="comfortable">Comfortable</option></select></label><label>Terminal text<select id="terminal-size"><option value="small">Small</option><option value="medium">Medium</option><option value="large">Large</option></select></label></section><section class="bp-settings-section settings-options"><label class="setting-check"><input id="glass-layer-toggle" type="checkbox"><span><b>Glass layer</b><small>Optional depth effect. Off by default.</small></span></label><label class="setting-check"><input id="reduce-motion-toggle" type="checkbox"><span><b>Reduce motion</b><small>Disable non-essential transitions and pulses.</small></span></label></section><section class="bp-settings-section"><div class="bp-settings-label">Operator workspace layout</div><p class="bp-modal-subtitle">Customize your own screen. These preferences are saved in this browser and do not change mission execution, scope, or authorization.</p><div class="settings-grid"><label>Workspace preset<select id="workspace-layout"><option value="balanced">Balanced — full workbench</option><option value="focus">Focus — prioritize execution</option><option value="wide">Wide — more room for detail</option></select></label><label>Navigation rail<select id="nav-layout"><option value="expanded">Expanded labels</option><option value="compact">Compact icon rail</option></select></label></div><div class="settings-options layout-options"><label class="setting-check"><input id="show-context-toggle" type="checkbox"><span><b>Mission context</b><small>Show the program and mission context strip.</small></span></label><label class="setting-check"><input id="show-metrics-toggle" type="checkbox"><span><b>Summary metrics</b><small>Show the compact mission summary row.</small></span></label><label class="setting-check"><input id="show-runtime-toggle" type="checkbox"><span><b>Runtime indicators</b><small>Show live service indicators in the header.</small></span></label></div><div class="bp-settings-label">Watchfloor panels</div><div class="settings-options layout-options"><label class="setting-check"><input id="show-dossier-toggle" type="checkbox"><span><b>Current Work Package</b><small>Show the active bounded-work dossier.</small></span></label><label class="setting-check"><input id="show-attention-toggle" type="checkbox"><span><b>Operator attention</b><small>Show pending decisions and attention state.</small></span></label><label class="setting-check"><input id="show-events-toggle" type="checkbox"><span><b>Recent events</b><small>Show the persisted event timeline panel.</small></span></label><label class="setting-check"><input id="show-terminal-toggle" type="checkbox"><span><b>Terminal workspace</b><small>Show the Kali terminal and current output.</small></span></label><label class="setting-check"><input id="show-support-toggle" type="checkbox"><span><b>Evidence and findings summary</b><small>Show supporting evidence, findings, and assurance panels.</small></span></label></div><div class="settings-actions"><button id="workspace-reset" type="button">Reset workspace layout</button></div></section>';
  modal.classList.remove('hidden');
  const apply=()=>{
    const {base,glass,density,reduceMotion,terminalSize,workspaceLayout,showContext,showMetrics,showRuntime,compactNav,showDossier,showAttention,showEvents,showTerminal,showSupport}=applyAppearance();
    content.querySelectorAll('[data-theme]').forEach(item=>item.classList.toggle('selected',item.dataset.theme===base));
    const toggle=$('glass-layer-toggle');if(toggle)toggle.checked=glass; const densityControl=$('ui-density');if(densityControl)densityControl.value=density; const motion=$('reduce-motion-toggle');if(motion)motion.checked=reduceMotion; const term=$('terminal-size');if(term)term.value=terminalSize;const layout=$('workspace-layout');if(layout)layout.value=workspaceLayout;const nav=$('nav-layout');if(nav)nav.value=compactNav?'compact':'expanded';for(const [id,value] of [['show-context-toggle',showContext],['show-metrics-toggle',showMetrics],['show-runtime-toggle',showRuntime],['show-dossier-toggle',showDossier],['show-attention-toggle',showAttention],['show-events-toggle',showEvents],['show-terminal-toggle',showTerminal],['show-support-toggle',showSupport]]){const el=$(id);if(el)el.checked=value;}
  };
  content.querySelectorAll('[data-theme]').forEach(item=>item.onclick=()=>{localStorage.setItem('bp-base-theme',item.dataset.theme);apply();});
  const toggle=$('glass-layer-toggle'); if(toggle)toggle.onchange=()=>{localStorage.setItem('bp-glass-layer',toggle.checked?'1':'0');apply();};
  const density=$('ui-density');if(density)density.onchange=()=>{localStorage.setItem('bp-density',density.value);apply();};
  const motion=$('reduce-motion-toggle');if(motion)motion.onchange=()=>{localStorage.setItem('bp-reduce-motion',motion.checked?'1':'0');apply();};
  const term=$('terminal-size');if(term)term.onchange=()=>{localStorage.setItem('bp-terminal-size',term.value);apply();};
  const layout=$('workspace-layout');if(layout)layout.onchange=()=>{localStorage.setItem('bp-workspace-layout',layout.value);apply();};
  const nav=$('nav-layout');if(nav)nav.onchange=()=>{localStorage.setItem('bp-compact-nav',nav.value==='compact'?'1':'0');apply();};
  for(const [id,key] of [['show-context-toggle','bp-show-context'],['show-metrics-toggle','bp-show-metrics'],['show-runtime-toggle','bp-show-runtime'],['show-dossier-toggle','bp-show-dossier'],['show-attention-toggle','bp-show-attention'],['show-events-toggle','bp-show-events'],['show-terminal-toggle','bp-show-terminal'],['show-support-toggle','bp-show-support']]){const el=$(id);if(el)el.onchange=()=>{localStorage.setItem(key,el.checked?'1':'0');apply();};}
  const reset=$('workspace-reset');if(reset)reset.onclick=()=>{for(const key of ['bp-workspace-layout','bp-show-context','bp-show-metrics','bp-show-runtime','bp-compact-nav','bp-show-dossier','bp-show-attention','bp-show-events','bp-show-terminal','bp-show-support'])localStorage.removeItem(key);apply();toast('Workspace layout reset.');};
  apply();$('bp-modal-close').focus();
}
function hideSettings() {$('bp-modal').classList.add('hidden');if(modalReturnFocus?.focus)modalReturnFocus.focus();modalReturnFocus=null;}
function bindUI() {
  document.querySelectorAll('.nav-item').forEach(button=>button.onclick=()=>{ if(!button.dataset.view) return; setNav(button.dataset.view,{nav:button.dataset.nav||button.dataset.view}); });
$('all-programs').onclick=()=>setNav('projects');$('new-program-nav').onclick=openNewProgram;$('create').onclick=createProgram;$('run').onclick=continueMission;$('stop').onclick=stopMission;$('chat-send').onclick=sendChat;
  $('chat-input').addEventListener('keydown',event=>{if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();sendChat();}});
  $('program_details').addEventListener('keydown',event=>{if(event.key==='Enter'&&(event.ctrlKey||event.metaKey)){event.preventDefault();createProgram();}});
  $('menu-toggle').onclick=()=>{$('sidebar').classList.add('open');$('sidebar-backdrop').classList.remove('hidden');$('menu-toggle').setAttribute('aria-expanded','true');};$('sidebar-backdrop').onclick=closeSidebar;
  $('bp-settings').onclick=showSettings;
  $('sidebar-collapse-toggle').onclick=toggleSidebarCollapsed;
  $('command-palette-input').oninput=()=>{paletteIndex=0;renderPalette();};
  $('command-palette').onclick=event=>{if(event.target.id==='command-palette')closePalette();};
  $('autopilot-toggle').onclick=toggleAutopilot;
  $('bp-connection').onclick=showConnections;
  $('bp-operator').onclick=showOperatorProfile;
  document.querySelectorAll('[data-connection-tab]').forEach(button=>button.onclick=()=>renderConnectionPopover(button.dataset.connectionTab));
  $('connection-popover-close').onclick=closeConnections;
  $('connection-popover-open').onclick=()=>{closeConnections();setNav('ai-tools');};
  $('connection-popover-refresh').onclick=async()=>{indicatorCache=null;await refreshSystemIndicators(true,true,true);await refreshRuntimeStatus();renderConnectionPopover(connectionTab);};
  document.addEventListener('click',event=>{
    // Pre-existing bug: compared event.target to the button element with
    // strict !==, so a click on the button's own inner <span>/<small> label
    // (its target is that child, not the button) was treated as "outside"
    // and closed the popover in the same tick it had just been opened by the
    // button's own onclick - the popover could only ever stay open if you
    // clicked its few pixels of bare padding. .contains() covers the whole
    // button regardless of which descendant was actually clicked.
    const pop=$('connection-popover'),btn=$('bp-connection');if(!pop||pop.classList.contains('hidden'))return;if(!pop.contains(event.target)&&!(btn&&btn.contains(event.target)))closeConnections();
  });
$('bp-modal-close').onclick=hideSettings;$('bp-modal').addEventListener('click',event=>{if(event.target===$('bp-modal'))hideSettings();});
  if($('glass-toggle'))$('glass-toggle').onclick=()=>{localStorage.setItem('bp-glass-layer',localStorage.getItem('bp-glass-layer')==='1'?'0':'1');applyAppearance();};
  $('bp-modal').addEventListener('keydown',event=>{if(event.key!=='Tab')return;const controls=[...$('bp-modal').querySelectorAll('button:not(:disabled),a[href],input:not(:disabled),textarea:not(:disabled),select:not(:disabled)')];if(!controls.length)return;const first=controls[0],last=controls.at(-1);if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus();}else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus();}});
  $('bp-connection-refresh').onclick=()=>{indicatorCache=null;void refreshSystemIndicators(true,true,true).then(()=>renderConnectionPopover(connectionTab));};$('system-refresh').onclick=()=>{indicatorCache=null;void refreshSystemIndicators(true,true,true);};
  window.addEventListener('keydown',event=>{if(event.key==='Escape'){hideSettings();closeSidebar();closeConnections();}});
  document.addEventListener('visibilitychange',()=>{if(!document.hidden&&mid){void syncLiveEvents();scheduleSnapshot();}});
  applyAppearance();
  applyOperatorProfile();
  void refreshProgramList().then(()=>{if(mid||!programs||!programs.length)return;const pick=programs.find(p=>p.pinned&&p.active_run_id)||programs.find(p=>p.active_run_id);if(pick)return openProgram(pick.active_run_id,{push:false});}).catch(()=>{});void refreshSystemIndicators(false,true);void refreshRuntimeStatus();runtimeTimer=setInterval(refreshRuntimeStatus,5000);
  if(!history.state){history.replaceState({mid:null,view:'coverage',newMode:true},'',location.pathname+location.search);}
  historyReady=true;
  window.addEventListener('popstate',async event=>{const state=event.state||{mid:null,view:'coverage',newMode:true};historyApplying=true;try{if(state.mid&&state.mid!==mid){await openProgram(state.mid,{push:false});setNav(state.view||'coverage',{push:false});}else if(!state.mid&&mid){clearForm({push:false,view:state.view||'coverage'});}else{setNav(state.view||'coverage',{push:false});}}finally{historyApplying=false;}});
  setNav('coverage',{push:false});
}
document.addEventListener('DOMContentLoaded',bindUI);
