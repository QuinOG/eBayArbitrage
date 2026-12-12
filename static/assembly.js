'use strict';
const $=id=>document.getElementById(id);
const paths={
 scan:'M8 3H3v5m13-5h5v5M3 16v5h5m8 0h5v-5M12 5v2m0 10v2M5 12h2m10 0h2M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0',
 box:'M12 2 2 7v10l10 5 10-5V7L12 2ZM2 7l10 5 10-5M12 12v10',
 layers:'m12 2 10 5-10 5L2 7zM2 12l10 5 10-5M2 17l10 5 10-5',
 calc:'M4 2h16v20H4zM8 7h8M8 12h.2M12 12h.2M16 12h.2M8 17h.2M12 17h.2M16 17h.2',
 settings:'M3 6h5m4 0h9M3 18h10m4 0h4M8 3h4v6H8zM13 15h4v6h-4z',
 refresh:'M21 11a9 9 0 1 0-2 7M21 4v7h-7',down:'m6 9 6 6 6-6', out:'M7 17 20 4M11 4h9v9M6 5H3v16h16v-4'
};
function icon(k){return '<svg aria-hidden="true" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[k]+'"/></svg>'}
document.querySelectorAll('[data-icon]').forEach(e=>e.insertAdjacentHTML('afterbegin',icon(e.dataset.icon)));
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';');
const money=n=>n==null?'—':n.toLocaleString('en-US',{style:'currency',currency:'USD',minimumFractionDigits:Number.isInteger(n)?0:2});
const names={gpu:'Graphics card',cpu:'Processor',mobo:'Motherboard',ram:'Memory'};
const demo=[
 ['gpu','RTX 3060 Ti',160,200,12],['cpu','Ryzen 5 5600',72,90,24],['mobo','MSI B550-A PRO',68,80,15],
 ['gpu','RX 6700 XT',176,220,18],['cpu','Ryzen 7 5700X',102,120,16],['gpu','RTX 3070',187,220,22],
 ['mobo','ASUS TUF B550-Plus',90,100,13],['ram','Corsair 32 GB DDR4',36,40,11],['cpu','Ryzen 5 7600',120,160,21]
].map(([slot,name,price,market,count],id)=>({id:String(id),slot,name,price,market,count,created:100-id,source:'listing'}));
const baseline={sale:650,kit:50,extras:155};
let costs={...baseline}, chosen={}, open=null, filter='', api=null, planIndex=0, generation=0, timer;
const live=()=>$('mode').value==='live';
const threshold=()=>Number($('threshold').value);
const safeUrl=(url,domain)=>{try{let u=new URL(url);if(u.protocol==='https:'&&(u.hostname===domain||u.hostname.endsWith('.'+domain)))return u.href}catch{}return ''};
function collect(){
 if(!live()){
  const listings=demo.filter(p=>100*p.price<=(100-threshold())*p.market);
  const slots=Object.keys(names).map(slot=>{
   if(slot==='ram')return {slot,name:'32 GB DDR4',source:'owned',qty:2};
   const pool=listings.filter(p=>p.slot===slot&&p.name!=='Ryzen 5 7600');
   return pool.find(p=>p.id===chosen[slot])||pool[0]||{slot,name:names[slot],source:'missing'};
  });
  return {slots,listings};
 }
 const listings=(api?.listings||[]).filter(l=>l.deal_decision?.eligible&&Date.parse(l.deal_decision.expires_at)>Date.now()).map(l=>{
  const d=l.deal_decision;
  return {slot:d.part,id:String(l.item_id||l.listing_url||l.title),name:d.variant||l.title,price:d.delivered_cents/100,market:d.market_cents/100,count:d.sample_count,source:'listing',url:l.listing_url,image:l.image_url,title:l.title,evidence:d.condition_evidence,bestOffer:!!l.best_offer,asking:l.price??null,created:Date.parse(l.created)||0,expires:d.expires_at};
 });
 const plans=[api?.plan?.recommendation,...(api?.plan?.alternatives||[])].filter(Boolean);
 const plan=plans[planIndex];
 const slots=plan?Object.keys(names).map(slot=>{
  const p=plan.slots[slot];
  if(p.source==='listing')return listings.find(l=>l.id===p.listing_id)||{slot,source:'missing',name:names[slot]};
  const kit=slot==='ram'&&p.ram_gb&&p.ddr;
  return {...p,name:kit?p.ram_gb+' GB '+p.ddr+' · '+p.sticks+' sticks':p.name||p.target||names[slot]};
 }):[];
 return {slots,listings,plan,plans};
}
const previewOrder=['0','1','2','3','5','4','6','7','8'];
const photoRegions={
 '0':[390,494,166,75],'3':[390,573,166,72],'1':[390,650,166,69],
 '5':[390,723,166,70],'4':[390,798,166,72],'2':[390,875,166,80]
};
function photo(p,large=false){
 const src=safeUrl(p.image,'ebayimg.com');
 if(src)return '<img class="listing-image" alt="" referrerpolicy="no-referrer" src="'+esc(src)+'">';
 if(live())return '<span class="no-image">'+esc(names[p.slot]||'Part')+'</span>';
 if(large&&p.id==='0')return '<i class="gpu-art"></i>';
 const region=photoRegions[p.id]||photoRegions[{gpu:'0',cpu:'1',mobo:'2'}[p.slot]];
 if(!region)return '<span class="no-image">'+esc(names[p.slot])+'</span>';
 const [x,y,w,h]=region;
 return '<i class="cutout" style="aspect-ratio:'+w+'/'+h+';background-size:'+158600/w+'% auto;background-position:'+x*100/(1586-w)+'% '+y*100/(992-h)+'%"></i>';
}
function cashFor(slots){return slots.reduce((a,b)=>a+(b.price||0),0)}
function profitFor(ctx){
 if(ctx.slots.some(s=>s.source==='missing'))return 'Missing parts';
 const profit=live()?ctx.plan?.economics.profit:Math.round((costs.sale-costs.kit-costs.extras-cashFor(ctx.slots))*100)/100;
 return profit==null?'Unpriced':(profit>0?'+':'')+money(profit);
}
function selectedSlot(p,ctx){return ctx.slots.find(s=>s.source==='listing'&&s.id===p.id)}
function offerTargets(p){
 if(!p||!p.market||p.market<=0)return [];
 const cap=p.asking!=null?p.asking:p.price;
 const mktSteps=[30,25,20].map(pct=>({label:pct+'% off mkt',amount:Math.floor(p.market*(1-pct/100))}))
  .filter(s=>s.amount>=1&&(cap==null||s.amount<cap));
 const raw=mktSteps.length?mktSteps:(cap!=null?[15,10,5].map(pct=>({label:pct+'% off ask',amount:Math.floor(cap*(1-pct/100))})).filter(s=>s.amount>=1&&s.amount<cap):[]);
 const seen=new Set();
 return raw.filter(s=>{if(seen.has(s.amount))return false;seen.add(s.amount);return true});
}
function action(p,matched){
 if(live()){
  const url=safeUrl(p.url,'ebay.com');
  if(url){
   const targets=p.bestOffer?offerTargets(p):[];
   const offerBtn=targets.length
    ?'<button type="button" class="offer-action" data-offer="'+targets[0].amount+'" data-url="'+esc(url)+'" title="Copy offer amount and open eBay to submit Best Offer">Offer $'+targets[0].amount+' ('+targets[0].label+')</button>'
    :'';
   return '<span class="hero-actions"><a class="orange-action" target="_blank" rel="noopener noreferrer" href="'+esc(url)+'">View on eBay '+icon('out')+'</a>'+offerBtn+'</span>';
  }
  return '<a class="orange-action" href="/evaluate">Evaluate</a>';
 }
 if(matched)return '<button type="button" class="orange-action" data-edit>Build costs '+icon('settings')+'</button>';
 if(p.slot==='ram'||p.id==='8')return '<button type="button" class="orange-action" data-plan>Review build</button>';
 return '<button type="button" class="orange-action" data-swap="'+p.id+'">Use in this build</button>';
}
function offerStepsBar(p){
 if(!live()||!p.bestOffer)return '';
 const targets=offerTargets(p);
 if(targets.length<2)return '';
 const url=safeUrl(p.url,'ebay.com');
 const backups=targets.slice(1).map(s=>'<button type="button" class="offer-step" data-copy-offer="'+s.amount+'" data-url="'+esc(url)+'">$'+s.amount+' ('+s.label+')</button>').join('');
 return '<div class="offer-steps" aria-label="Fallback offer amounts"><span>Auto-declined? Copy backup:</span>'+backups+'<span class="offer-toast" aria-live="polite"></span></div>';
}
function hero(p,ctx){
 const matched=selectedSlot(p,ctx);
 const platform=ctx.plan?.platform||(live()?'next':'AM4');
 const complete=ctx.plan?.fit.verified&&ctx.plan?.status==='complete'&&ctx.plan.purchase_slots.length===1&&!ctx.plan.fit.provisional.length;
 let info=matched?(complete?'Completes your ':'For your ')+platform+' build':names[p.slot]||'Component';
 if(!live()&&!matched)info=p.id==='8'?'Requires AM5 and DDR5. It cannot use the owned DDR4 kit.':p.slot==='ram'?'Your 32 GB DDR4 kit covers this slot.':'Alternative for your AM4 build';
 const amount=matched?profitFor(ctx):money(p.market-p.price);
 return '<section class="inspect" aria-label="Selected listing"><div class="hero-copy">'+
 '<div class="kicker"><span aria-hidden="true">✓</span>'+(matched?'Suggested buy':'Market deal')+'</div>'+
 '<h2>'+esc(p.name)+'</h2><button class="build-note" data-plan>'+esc(info)+'</button>'+
 '<div class="decision"><span>'+esc(p.count)+' sold comps</span><button class="total" data-plan><small>'+(matched?'Est. build profit':'Savings')+'</small><b>'+amount+'</b></button>'+action(p,matched)+'</div>'+offerStepsBar(p)+'</div>'+
 '<div class="hero-photo">'+photo(p,true)+'</div></section>';
}
function row(p,ctx){
 const key=selectedSlot(p,ctx)?p.slot:'list'+p.id;
 return '<button class="scan-row" aria-pressed="'+(p.id===open)+'" data-open="'+esc(key)+'" data-id="'+esc(p.id)+'">'+
 '<span class="deal-name"><span class="scan-thumb">'+photo(p)+'</span>'+esc(p.name)+'</span>'+
 '<strong>'+money(p.price)+'</strong><span>'+money(p.market)+'</span><strong class="saving">'+Math.floor((1-p.price/p.market)*100+1e-8)+'%</strong></button>';
}
function buildPanel(ctx){
 const {slots,plans,plan}=ctx;
 if(!slots.length)return '';
 const options=plans?.length>1?'<select id="plan" aria-label="Build options">'+plans.map((b,i)=>'<option value="'+i+'" '+(i===planIndex?'selected':'')+'>'+esc(b.platform)+' · '+money(b.economics.cash_for_listings)+'</option>').join('')+'</select>':'';
 const checks=live()?plan.fit.provisional.map(c=>c.reason):['Check BIOS support, graphics card clearance and power connectors. Test the DDR4 kit before assembly.'];
 const list=slots.map(s=>'<div class="plan-line" '+(s.source!=='listing'?'data-open="'+s.slot+'"':'')+'><span>'+names[s.slot]+'</span><b>'+esc(s.name)+'</b>'+
 (s.source==='listing'?'<button data-jump="'+esc(s.id)+'">'+money(s.price)+' '+icon('out')+'</button>':s.source==='owned'?'<a href="/inventory">Owned</a>':'<span>Needed</span>')+'</div>').join('');
 const missing=slots.filter(s=>s.source==='missing').length;
 const status=missing?missing+' still needed':money(cashFor(slots))+' to buy';
 return '<details id="build-plan" '+(!ctx.listings.length?'open':'')+'><summary>'+esc(plan?.platform||(live()?'Suggested':'AM4'))+' build <span>'+status+'</span></summary>'+options+list+
 (checks.length?'<h3>Fit checks before buying</h3>'+checks.map(t=>'<p>'+esc(t)+'</p>').join(''):'')+
 (plan?.economics.profit==null&&live()?'<p>Profit requires a complete build, known costs and a supported local sale price.</p>':'')+'</details>';
}
function render(){
 const ctx=collect();
 const rows=ctx.listings.filter(p=>!filter||p.slot===filter);
 const sort=$('order').value;
 if(sort==='price')rows.sort((a,b)=>a.price-b.price);
 else if(sort==='discount')rows.sort((a,b)=>a.price/a.market-b.price/b.market);
 else if(sort==='new')rows.sort((a,b)=>b.created-a.created);
 else if(!live())rows.sort((a,b)=>previewOrder.indexOf(a.id)-previewOrder.indexOf(b.id));
 if(sort==='match')rows.sort((a,b)=>Number(!!selectedSlot(b,ctx))-Number(!!selectedSlot(a,ctx)));
 const suggested=sort==='match' && rows.find(p=>selectedSlot(p,ctx));
 const current=rows.find(p=>p.id===open)||suggested||rows[0];
 open=current?.id;
 const expanded=$('build-plan')?.open;
 const table='<div class="scan-row captions"><span>Part</span><span>All-in</span><span>Market</span><span>Below</span></div>';
 const empty=live()&&api?.pricing?.credible===0?'Recent sold prices needed':'No matching deals';
 const message=live()&&api?.pricing?.credible===0?'The scanner needs recent sales to verify discounts. You can still review your inventory and missing parts.':'Try a different part or discount filter.';
 document.querySelector('.scanner-work').classList.toggle('no-deals',!current);
 $('results').innerHTML=(current?hero(current,ctx)+table+rows.map(p=>row(p,ctx)).join(''):
 '<section class="inspect"><div class="hero-copy"><h2>'+empty+'</h2><p>'+message+'</p><button class="orange-action" data-empty>'+(live()?'Try sample deals':'Reset filters')+'</button></div><i class="gpu-art"></i></section>')+buildPanel(ctx);
 if(expanded&&$('build-plan'))$('build-plan').open=true;
 if(live()&&current){
  const evidence=current.evidence?.working?.[0]?.text;
  $('results').insertAdjacentHTML('beforeend','<details class="proof"><summary>Listing evidence</summary><p>'+esc(current.title)+'</p><p>'+esc(evidence||'Seller reports working')+'</p><p>Seller claims are unverified. Check the exact model before buying.</p></details>');
 }
 updateAge();
}
function updateAge(){
 const age=api?.scanned_at?Math.max(0,Math.floor(Date.now()/1000-api.scanned_at)):null;
 $('updated').textContent=!live()?'Sample deals':age===null?'No scan yet':'Updated '+(age<60?age+'s':age<3600?Math.floor(age/60)+'m':Math.floor(age/3600)+'h')+' ago';
}
setInterval(updateAge,10000);
function edit(){
 for(const key of Object.keys(costs))$(key).value=costs[key];
 $('costs').showModal();
}
$('costForm').onsubmit=e=>{e.preventDefault();for(const key of Object.keys(costs))costs[key]=Number($(key).value);$('costs').close();render()};
$('cancel').onclick=()=>$('costs').close();
function resetFilters(){
 $('order').value='match';$('threshold').value='10';$('filter').value=filter='';open=null;
}
function focusHero(){
 const hero=document.querySelector('.inspect');
 if(hero?.getBoundingClientRect().top<0)hero.scrollIntoView({block:'start'});
}
$('results').onclick=e=>{
 const b=e.target.closest('button');if(!b)return;
 const d=b.dataset;
 if('offer' in d||'copyOffer' in d){
  const amt=d.offer||d.copyOffer;
  const url=safeUrl(d.url,'ebay.com');
  if(navigator.clipboard?.writeText)navigator.clipboard.writeText(String(amt)).catch(()=>{});
  const toast=document.querySelector('.offer-toast');
  if(toast)toast.textContent='Copied $'+amt;
  if('offer' in d&&url)window.open(url,'_blank','noopener,noreferrer');
  return;
 }
 if('edit' in d)return edit();
 if('empty' in d){
  if(live()){$('mode').value='sample';$('mode').onchange()}
  else {resetFilters();render()}
  return;
 }
 if('plan' in d){
  if(!$('build-plan')){const proof=document.querySelector('.proof');if(proof){proof.open=true;proof.scrollIntoView({block:'nearest'})}return;}
  $('build-plan').open=true;$('build-plan').scrollIntoView({block:'nearest'});return;
 }
 if('swap' in d){chosen[demo[d.swap].slot]=d.swap;open=d.swap}
 else if('jump' in d){$('filter').value=filter='';open=d.jump}
 else if('id' in d)open=d.id;
 else return;
 render();
 const target=[...document.querySelectorAll('[data-id]')].find(el=>el.dataset.id===open);
 target?.focus({preventScroll:true});focusHero();
};
$('results').onchange=e=>{if(e.target.id==='plan'){planIndex=Number(e.target.value);open=null;render();focusHero()}};
$('filter').onchange=e=>{filter=e.target.value;open=null;render()};
$('order').onchange=()=>{open=null;render()};
document.addEventListener('sample-build',e=>{
 if(live())return;
 resetFilters();
 chosen=e.detail?{gpu:'5',cpu:'4',mobo:'6'}:{};
 costs=e.detail?{sale:780,kit:50,extras:170}:{...baseline};
 open=chosen.gpu||'0';render();focusHero();
});
function scanStatus(data){
 const monitoring={ok:'Monitoring active',degraded:'Monitoring degraded',stale:'Worker overdue',never_ran:'Monitoring not started'};
 const summary=[monitoring[data.monitoring?.status]||'Monitoring status unknown'];
 if(data.scanned_at){
  summary.push('Last scan '+new Date(data.scanned_at*1000).toLocaleString());
  if(data.diagnostics)summary.push(data.diagnostics.scanned+' scanned',data.listings.length+' matched');
 }
 const issues=[
  data.pricing?.credible===0?'Recent sold prices needed. Scanning eBay refreshes listings only.':'',
  data.feed?.message,
  data.errors?.length?'Some searches or build checks failed.':'',
  data.plan?.search?.truncated?'Build search limits reached.':''
 ].filter(Boolean);
 $('message').innerHTML='<div class="scan-status">'+summary.map(s=>'<span>'+esc(s)+'</span>').join('')+'</div>'+
  (issues.length?'<p>'+esc(issues.join(' '))+'</p>':'');
}
async function load(refresh=false,background=false){
 const session=++generation;
 clearTimeout(timer);
 const previous=background?collect():null;
 if(!background){api=null;planIndex=0;open=null}
 $('refresh').innerHTML=icon('refresh')+(live()?'Scan now':'Reset demo');
 if(!background)$('message').textContent='';
 $('refresh').disabled=false;
 if(!live()){render();return}
 if(!background){
  $('results').innerHTML='';
  $('message').textContent=refresh?'Checking eBay listings…':'Reading the last scan…';
 }
 $('refresh').disabled=true;
 try{
  const response=await fetch('/api/assembly?discount='+threshold()+'&refresh='+(refresh?1:0),{cache:'no-store'});
  if(!response.ok)throw Error('Could not load scanner results. Try again.');
  const data=await response.json();
  if(session!==generation)return;
  api=data;
  if(!background)open=null;
  else {
   const choices=[data.plan?.recommendation,...(data.plan?.alternatives||[])].filter(Boolean);
   const signature=b=>JSON.stringify([b?.listing_ids,b?.owned_item_ids,b?.platform]);
   planIndex=Math.max(0,choices.findIndex(b=>signature(b)===signature(previous.plan)));
  }
  scanStatus(data);
  const expanded=$('results').querySelector('details')?.open;
  render();
  const checks=$('results').querySelector('details');
  if(expanded&&checks)checks.open=true;
  const expiry=Math.min(...data.listings.map(l=>Date.parse(l.deal_decision.expires_at)));
  timer=setTimeout(()=>load(false,true),Math.max(1000,Math.min(120000,expiry-Date.now()+500)));
 }catch(e){
  if(session!==generation)return;
  api=null;
  $('results').innerHTML='';
  $('message').textContent='Scanner unavailable. Retrying in 30 seconds.';
  timer=setTimeout(()=>load(false,true),30000);
 }
 finally{if(session===generation)$('refresh').disabled=false}
}

$('mode').value=location.pathname==='/assembly'?'sample':'live';
$('mode').onchange=()=>{
 resetFilters();
 document.dispatchEvent(new CustomEvent('build-source',{detail:!live()}));
 load();
};
$('threshold').onchange=()=>load();
$('refresh').onclick=()=>{if(!live()){chosen={};costs={...baseline};resetFilters()}load(true)};
load(live()&&new URLSearchParams(location.search).get('refresh')==='1');

