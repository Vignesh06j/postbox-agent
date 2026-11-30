const csrf = document.querySelector('meta[name="csrf-token"]').content;
const $ = id => document.getElementById(id);
let selected = null, currentSignature = '', view = 'inbox', agentEnabled = true;
const emptyDetail = $('detail').firstElementChild.cloneNode(true);
const labels = {queued:'Queued',processing:'Processing',awaiting_review:'Approval needed',completed_local:'Handled',filed_newsletter:'Filed',quarantined:'Quarantined',needs_human:'Needs clarification',failed:'Failed',already_processed:'Already handled',reminder_acknowledged_local:'Reminder acknowledged',conflict_at_commit:'Slot changed',rejected:'Rejected'};
function el(tag, text, cls) { const e=document.createElement(tag); if(text!==undefined)e.textContent=text; if(cls)e.className=cls; return e; }
function badge(status) { return el('span',labels[status]||status,'badge '+(status==='awaiting_review'?'review':['failed','needs_human','conflict_at_commit'].includes(status)?'error':'')); }
async function api(url, options={}) { const r=await fetch(url,{...options,headers:{'X-CSRF-Token':csrf,...options.headers}}); if(r.status===204)return; const data=await r.json(); if(!r.ok)throw new Error(data.error||'Request failed'); return data; }
function choose(id) { selected=id; currentSignature=''; refresh(); }
async function refresh() {
  try {
    const health=await api('/health'); agentEnabled=health.agent_enabled; $('agent-toggle').disabled=false; $('agent-toggle').textContent=agentEnabled?'Stop agent':'Resume agent'; $('agent-toggle').classList.toggle('kill',agentEnabled); $('agent-state').textContent=agentEnabled?'Agent is on · New arrivals are processed automatically.':'Agent paused · New mail is saved and queued. An active model call may finish; processing stops at the next graph boundary.';
    const {messages}=await api('/api/messages'); $('mail-count').textContent=messages.length;
    $('messages').replaceChildren();
    if(!messages.length)$('messages').append(el('p','Your next arrival starts here.','blank-list'));
    for(const m of messages){const b=el('button',undefined,'message'+(m.id===selected?' selected':''));b.append(el('div',m.sender,'sender'),el('div',m.subject,'subject'));const meta=el('div',undefined,'meta');meta.append(badge(m.status),el('span',new Date(m.received_at).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'})));b.append(meta);b.onclick=()=>choose(m.id);$('messages').append(b);}
    if(selected && view==='inbox' && messages.some(message=>message.id===selected)){const id=selected;const m=await api('/api/messages/'+id);if(selected!==id)return;const sig=JSON.stringify(m);if(sig!==currentSignature){currentSignature=sig;renderMessage(m);}}
    if(view==='replies')await renderOverview();if(view==='calendar' && window.refreshCalendar)await window.refreshCalendar();
    $('connection').textContent='Updated '+new Date().toLocaleTimeString()+'. Replies remain in the local outbox.';
  }catch(e){$('connection').textContent=e.message;}
}
function renderMessage(m){
  const root=$('detail');root.replaceChildren(el('h2',m.subject),el('div',m.sender+' · '+new Date(m.received_at).toLocaleString(),'from'));
  const remove = el('button', 'Remove from inbox', 'quiet');
  remove.type = 'button';
  remove.disabled = m.status === 'processing';
  remove.onclick = async () => {
    remove.disabled = true;
    try {
      await api('/api/messages/' + m.id, {method: 'DELETE'});
      if (selected === m.id) {
        selected = null;
        currentSignature = '';
        root.replaceChildren(emptyDetail.cloneNode(true));
      }
      await refresh();
    } catch (error) {
      $('connection').textContent = error.message;
      remove.disabled = false;
    }
  };
  root.append(remove);
  root.append(badge(m.status));
  if (m.state?.decision?.priority === 'high') root.append(el('span', 'High priority', 'badge review'));
  const text=m.parts.filter(p=>p.type==='text/plain').map(p=>p.text).join('\n');
  root.append(el('div',text||'This email has no plain-text alternative. Its source is available below.','body-text'));
  const raw=el('details');raw.append(el('summary','View MIME source (HTML is never rendered)'),el('pre',m.parts.map(p=>p.type+'\n'+p.text).join('\n\n')));root.append(raw);
  const panel=el('section',undefined,'run-panel');panel.append(el('h3','AGENT ACTIVITY'),el('p',m.progress||'Queued','step'));
  const state=m.state||{};const decision=state.decision||{};if(decision.summary)panel.append(el('p',decision.summary,'body-text'));
  const inspection=state.inspection||{};for(const f of inspection.assessment?.findings||[])panel.append(el('div',f.behavior.replaceAll('_',' ')+': '+f.explanation,'finding'));
  for(const warning of inspection.header_warnings||[])panel.append(el('p',warning,'step'));
  for(const issue of decision.issues||[])panel.append(el('p',issue,'finding'));
  if(m.error)panel.append(el('p',m.error,'error'));
  const proposal=state.proposal||{};
  if(proposal.event){panel.append(el('h3',state.booking_result?.booked?'LOCAL BOOKING':'PROPOSED MEETING'),el('div',proposal.event.title+'\n'+proposal.event.start+' → '+proposal.event.end,'proposal'));}
  if(proposal.reply){panel.append(el('h3',state.result?.outbox_queued?'LOCAL OUTBOX REPLY':'PROPOSED REPLY'),renderReply(proposal.reply, 'proposal'));}
  if(m.status==='awaiting_review'){const buttons=el('div',undefined,'actions');for(const action of ['approve','reject']){const b=el('button',action==='approve'?'Approve local actions':'Reject',action==='approve'?'primary':'quiet');b.onclick=()=>takeAction(m.id,'decision',{decision:action},b);buttons.append(b);}panel.append(buttons,el('p','Approval applies to this displayed local plan. No email is sent to an external provider.','hint'));}
  if(m.status==='failed'){const b=el('button','Retry from checkpoint','quiet');b.onclick=()=>takeAction(m.id,'retry',{},b);panel.append(b);}
  if (m.traces?.length) {
    const history = el('ul');
    const labels = {run: 'Initial run', resume: 'Approval resume', continue: 'Retry'};
    for (const trace of m.traces) {
      const item = el('li');
      const link = el('a', 'Open in LangSmith', 'quiet trace-link');
      link.href = '/api/messages/' + encodeURIComponent(m.id) + '/traces/' + encodeURIComponent(trace.run_id);
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      const started = new Date(trace.started_at).toLocaleString();
      item.append(link, el('span', ' ' + (labels[trace.operation] || 'Run') + ' · ' + started, 'hint'));
      history.append(item);
    }
    panel.append(el('h3', 'Run traces'), history);
  }
  const audit=el('details');audit.append(el('summary','View handoffs and saved state'),el('pre',JSON.stringify({audit:state.audit||[],result:state.result||{}},null,2)));panel.append(audit);root.append(panel);
}
async function takeAction(id,path,body,button){button.disabled=true;try{await api('/api/messages/'+id+'/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});currentSignature='';await refresh();}catch(e){$('connection').textContent=e.message;button.disabled=false;}}
function renderReply(reply, className) {
  const card = el('div', undefined, className);
  card.append(el('strong', 'To: ' + reply.to, 'reply-recipient'));
  if (reply.subject && className === 'overview-item') card.append(el('div', reply.subject));
  card.append(el('div', reply.body));
  return card;
}

async function renderOverview() {
  const {local_outbox, followups} = await api('/api/overview');
  const outbox = $('outbox');
  outbox.replaceChildren(...local_outbox.map(reply => renderReply(reply, 'overview-item')));
  if (!local_outbox.length) outbox.append(el('p', 'Nothing here yet.', 'hint'));

  const followupList = $('followups');
  followupList.replaceChildren(...followups.map(item =>
    el('div', item.subject + '\nDue: ' + item.due, 'overview-item')));
  if (!followups.length) followupList.append(el('p', 'Nothing here yet.', 'hint'));
}
$('new-mail').onclick=()=>{$('form-error').textContent='';$('receive-dialog').showModal();};$('close-dialog').onclick=()=>$('receive-dialog').close();
$('receive-form').onsubmit=async e=>{e.preventDefault();const button=e.submitter;button.disabled=true;try{const data=Object.fromEntries(new FormData(e.target));const r=await api('/api/messages',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});$('receive-dialog').close();e.target.reset();choose(r.id);}catch(err){$('form-error').textContent=err.message;}finally{button.disabled=false;}};
$('email-file').onchange = async event => {
  const input = event.currentTarget;
  const files = Array.from(input.files);
  if (!files.length) return;
  const summary = $('upload-summary');
  const results = $('upload-results');
  results.replaceChildren();
  results.hidden = true;
  $('form-error').textContent = '';
  if (files.length > 20) {
    summary.textContent = 'Choose up to 20 .eml files at a time.';
    input.value = '';
    return;
  }
  const body = new FormData();
  for (const file of files) body.append('email', file);
  input.disabled = true;
  summary.textContent = 'Uploading ' + files.length + ' file(s)…';
  try {
    const response = await api('/api/messages/bulk', {method: 'POST', body});
    const totals = {queued: 0, rejected: 0};
    for (const result of response.results) {
      totals[result.status]++;
      const status = {queued: 'Queued', rejected: result.error}[result.status];
      const item = el('li', result.filename + ' — ' + status);
      if (result.id) {
        const open = el('button', 'View email', 'quiet');
        open.type = 'button';
        open.onclick = () => {
          $('receive-dialog').close();
          changeView('inbox');
          choose(result.id);
        };
        item.append(' ', open);
      }
      results.append(item);
    }
    results.hidden = false;
    summary.textContent = totals.queued + ' queued · ' + totals.rejected + ' rejected';
    refresh();
  } catch (error) {
    summary.textContent = error.message;
  } finally {
    input.disabled = false;
    input.value = '';
  }
};
function changeView(name){
  view=name;
  const titles={inbox:'Inbox',calendar:'Calendar',replies:'Replies & follow-ups',settings:'Settings',profile:'Profile'};
  document.querySelector('header h1').textContent=titles[name];
  document.querySelector('header .eyebrow').textContent='Workspace / '+titles[name];
  for(const key of Object.keys(titles)){
    $(key+'-view').hidden=key!==name;
    $(key+'-tab').classList.toggle('active',key===name);
    $(key+'-tab').setAttribute('aria-pressed',String(key===name));
  }
  if(name==='profile')loadProfile();
  if(name==='settings' && window.loadCalendarSettings)window.loadCalendarSettings();
  refresh();
}
for(const name of ['inbox','calendar','replies','settings','profile'])$(name+'-tab').onclick=()=>changeView(name);
$('sign-out').onclick=async()=>{try{await api('/api/signout',{method:'POST'});window.location.assign('/');}catch(e){$('connection').textContent=e.message;}};
refresh();setInterval(refresh,2000);

$('agent-toggle').onclick=async()=>{const b=$('agent-toggle');b.disabled=true;try{await api('/api/agent/control',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:!agentEnabled})});await refresh();}catch(e){$('connection').textContent=e.message;}finally{b.disabled=false;}};


async function loadProfile() {
  const form = $('profile-form');
  const save = form.querySelector('button[type="submit"]');
  save.disabled = true;
  try {
    const profile = await api('/api/profile');
    for (const field of ['name', 'closing', 'about_me']) form.elements.namedItem(field).value = profile[field];
    $('profile-feedback').textContent = '';
    save.disabled = false;
  } catch (error) {
    $('profile-feedback').textContent = error.message;
  }
}

$('profile-form').onsubmit = async event => {
  event.preventDefault();
  const fields = new FormData(event.currentTarget);
  const button = event.submitter;
  button.disabled = true;
  try {
    await api('/api/profile', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({name: fields.get('name'), closing: fields.get('closing'), about_me: fields.get('about_me')}),
    });
    $('profile-feedback').textContent = 'Profile saved.';
  } catch (error) {
    $('profile-feedback').textContent = error.message;
  } finally {
    button.disabled = false;
  }
};
