'use strict';
const $=id=>document.getElementById(id);
const states=['PENDING','FAILED','VERIFIED','APPROVED','CUTOVER','ROLLED_BACK'];
let token, view;
function el(tag,text,cls){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e;}
async function request(url,opts){const res=await fetch(url,opts);const doc=await res.json();if(!res.ok)throw Error(doc.error||'Request failed');return doc;}
function render(){
 $('stats').replaceChildren(...states.map(s=>{const e=el('div',undefined,'stat');e.append(el('small',s),el('strong',view.counts[s],s));return e;}));
 $('jobs').replaceChildren(...view.jobs.filter(j=>!$('filter').value||j.status===$('filter').value).map(j=>{
  const row=el('div',undefined,'job'),left=el('div'),right=el('div',undefined,'right');
  left.append(el('b',j.name+' · '+j.id),el('small','SHA-256 '+j.source_hash.slice(0,18)+'…'),el('p',(j.dependency?'Depends on '+j.dependency:'Root dependency')+' · '+j.attempts+' attempts · '+j.active_target));
  if(j.error)left.append(el('small',j.error,'FAILED'));
  right.append(el('span',j.status,'state '+j.status));
  const action={PENDING:'stage',FAILED:'stage',ROLLED_BACK:'stage',VERIFIED:'approve',APPROVED:'cutover',CUTOVER:'rollback'}[j.status];
  const button=el('button',j.status==='FAILED'?'Retry':action.charAt(0).toUpperCase()+action.slice(1));button.addEventListener('click',()=>command(action,j.id));right.append(button);row.append(left,right);return row;
 }));
 $('chain').textContent=(view.audit_verified?'✓ Hash chain valid':'⚠ Hash chain invalid')+' · '+view.audit_events+' recorded events';
 $('audit').replaceChildren(...view.audit.map(a=>{const e=el('div',undefined,'event');e.append(el('span','#'+a.seq+'  '+a.hash.slice(0,12)),el('b',a.action.replaceAll('_',' ')),el('p',(a.job||'fleet')+' · '+a.actor+' · '+(a.after||'')));return e;}));
}
let busy=false;
async function command(action,job){
 if(busy)return;busy=true;document.querySelectorAll('button').forEach(b=>b.disabled=true);
 try{
  const key=crypto.randomUUID();
  const r=await request('/api/commands',{method:'POST',headers:{'Content-Type':'application/json','X-CloudShift-Token':token,'Idempotency-Key':key},body:JSON.stringify({action,actor:$('actor').value,job:job||null})});
  $('message').textContent=action==='stage_batch'?r.count+' jobs processed (including failures)':'Updated '+r.id+' → '+r.status;
 }catch(err){$('message').textContent=err.message;}
 try{view=await request('/api/snapshot');render();}catch(err){$('message').textContent=err.message;}
 finally{busy=false;document.querySelectorAll('button').forEach(b=>b.disabled=false);}
}
$('filter').append(...states.map(s=>{const e=el('option',s);e.value=s;return e;}));$('filter').addEventListener('change',()=>{if(view)render();});$('stage').addEventListener('click',()=>command('stage_batch'));
(async()=>{try{token=(await request('/api/session')).token;view=await request('/api/snapshot');render();}catch(err){$('message').textContent=err.message;}})();
