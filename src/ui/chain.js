'use strict'
let selection={exchange:'NFO',root:'NIFTY'},panel='Overview',template='Bull call spread',gap=1,
    pivot='',scope='All',lastView='',builderKey='',lastLegs='',strategyName='Custom basket',focusedRow=0
const presets={
 'Bull call spread':[['CE',0,1],['CE',1,-1]],
 'Bear put spread':[['PE',0,1],['PE',-1,-1]],
 'Bull put spread':[['PE',-1,-1],['PE',-2,1]],
 'Bear call spread':[['CE',1,-1],['CE',2,1]],
 'Long straddle':[['CE',0,1],['PE',0,1]],
 'Short straddle':[['CE',0,-1],['PE',0,-1]],
 'Long strangle':[['PE',-1,1],['CE',1,1]],
 'Short strangle':[['PE',-1,-1],['CE',1,-1]],
 'Iron condor':[['PE',-2,1],['PE',-1,-1],['CE',1,-1],['CE',2,1]],
 'Reverse iron condor':[['PE',-2,-1],['PE',-1,1],['CE',1,1],['CE',2,-1]],
 'Iron butterfly':[['PE',-1,1],['PE',0,-1],['CE',0,-1],['CE',1,1]],
 'Call butterfly':[['CE',-1,1],['CE',0,-2],['CE',1,1]],
 'Put butterfly':[['PE',-1,1],['PE',0,-2],['PE',1,1]],
 'Synthetic long':[['CE',0,1],['PE',0,-1]],
 'Synthetic short':[['CE',0,-1],['PE',0,1]],
 'Call ratio spread':[['CE',0,1],['CE',1,-2]],
 'Put ratio spread':[['PE',0,1],['PE',-1,-2]]
}
function selectBox(id,list,current,title){
 return `<select id="${id}" aria-label="${title}" title="${title}">${list.map(v=>`<option value="${esc(v)}" ${String(v)===String(current)?'selected':''}>${esc(v)}</option>`).join('')}</select>`
}
const fo=(act,txt,cl='',v='',title='')=>button('fo-'+act,txt,cl,v,title)
const fmtK=p=>num(p,5,0)
const quotePx=(p,c)=>num(p,c.exchange==='CDS'?4:2)
function chainHeader(c){
 const m=c.stats
 const sums=[['Underlying',quotePx(c.underlying,c)],['OI PCR',num(m.pcr,3)+(m.oiCount<m.total?' *':'')],['Volume PCR',num(m.volumePcr,3)+(m.volCount<m.total?' *':'')],['Max pain',fmtK(m.pain)],['ATM straddle',quotePx(m.straddle,c)]]
 $('summary').innerHTML=sums.map(([k,v])=>`<div class="sum"><span>${k}</span><div>${v}</div></div>`).join('')
 const label=c.source?esc(c.source)+' · '+stamp(m.last):'Awaiting quotes'
 $('context').innerHTML=`<span>${c.spot?'Spot':'Reference'} <b>${quotePx(c.underlying,c)}</b></span><span>Future <b>${quotePx(c.future,c)}</b></span><span>Top call OI <b>${fmtK(m.callWall)}</b></span><span>Top put OI <b>${fmtK(m.putWall)}</b></span><span class="spacer"></span><span class="${m.fresh?'up':'amberText'}">${label}</span>`
 renderLive($('coverage'),`<div>OI ${m.oiCount}/${m.total} · Volume ${m.volCount}/${m.total} · Fresh ${m.fresh}/${m.total} ${m.volCount<m.total||m.oiCount<m.total?' · * Partial PCR':''}</div>${modelButton()}${fo('help',icon('info',14)+' Method','text')}`)
}
function legButtons(i){
 if(!i)return '—'
 if(!i.mult)return '<small>View</small>'
 return `<div class="legBtns">${fo('buy','B','buyLeg',i.key,'Buy '+i.sym)}${fo('sell','S','sellLeg',i.key,'Sell '+i.sym)}</div>`
}
function chainTable(c,center){
 const m=c.stats,sc=$('chainScroll')
 let html='',rows=null
 if(panel==='Futures'){
   html=table(['Contract','Expiry','Multiplier','Price','OI','Volume','Basket'],c.futures.map(f=>[button('pick',withLogo({ex:c.exchange,root:c.root},esc(f.sym)),'link',f.key,f.sym),f.expiry,f.mult||'—',quotePx(f.q.p,c),compact(f.q.oi),compact(f.q.volume),legButtons(f)]),['No futures listed','Choose another underlying.'])
 }else if(!c.rows.length){
   html='<div class="empty">No options on this underlying. Check the Futures tab.</div>'
 }else{
   const opts=panel==='Overview'?['Trade','OI','Volume','IV %','Price']:panel==='Greeks'?['Trade','Vega','Theta','Gamma','Delta','IV %']:['Trade','Δ OI','Change','Bid','Ask','Price']
   const maxOI=Math.max(1,...c.rows.flatMap(r=>[r.CE?.q.oi||0,r.PE?.q.oi||0]))
   function cells(i,cp){
     const q=i?.q||{},g=i?.greeks||{}
     const change=q.p&&q.prev?q.p/q.prev-1:null
     const map={'Trade':legButtons(i),OI:compact(q.oi),Volume:compact(q.volume),'IV %':num(g.iv,1),Price:i?button('pick',quotePx(q.p,c),'link',i.key,i.sym):'—',
       Delta:num(g.delta,3),Gamma:num(g.gamma,5),Theta:num(g.theta,2),Vega:num(g.vega,2),
       'Δ OI':compact(q.oiChange),Change:pct(change,true),Bid:quotePx(q.bid,c),Ask:quotePx(q.ask,c)}
     return (cp==='CE'?opts:opts.slice().reverse()).map(v=>{
        const cl=v==='Change'?sign(change):v==='Δ OI'?sign(q.oiChange):v==='OI'?'oi':v==='Price'?'ltp':''
        return `<td class="${cl}" ${v==='OI'?`style="--bar:${100*(q.oi||0)/maxOI}%"`:''} title="${esc(i?.sym)} · ${v==='OI'?fmtK(q.oi):v==='Volume'?fmtK(q.volume):stamp(q.ts)}">${map[v]}</td>`
     }).join('')
   }
   const base=Number(pivot)||c.atm
   const idx=Math.max(0,c.rows.findIndex(r=>r.k===base))
   const subset=scope==='All'?c.rows:c.rows.slice(Math.max(0,idx-Number(scope)),idx+Number(scope)+1)
   html=`<table class="matrix"><thead><tr><th colspan="${opts.length}">CALLS <small>${m.oiCount?compact(m.callOI):'—'} OI</small></th><th>Strike</th><th colspan="${opts.length}">PUTS <small>${m.oiCount?compact(m.putOI):'—'} OI</small></th></tr>
   <tr>${[...opts,'Center',...opts.slice().reverse()].map(v=>'<th>'+v+'</th>').join('')}</tr></thead><tbody>`
   rows=subset.map(r=>`<tr class="${r.k===base?'focusRow':''} ${r.k===c.atm?'atm':''}">${cells(r.CE,'CE')}<td class="strike">${fo('strike',fmtK(r.k),'',r.k,r.k===c.atm?'At the money':'Use as strategy center')}</td>${cells(r.PE,'PE')}</tr>`)
 }
 const top=sc.scrollTop,left=sc.scrollLeft
 const body=rows&&sc.querySelector('.matrix tbody')
 if(body&&sc._rows?.length===rows.length&&body.rows.length===rows.length){
   if(sc._header!==html)body.parentElement.tHead.innerHTML=html.split('<thead>')[1].split('</thead>')[0]
   rows.forEach((markup,j)=>{
     if(markup!==sc._rows[j])renderLiveRow(body.rows[j],markup)
   })
 }else if(rows||html!==sc._header){
   renderLive(sc,rows?html+rows.join('')+'</tbody></table>':html)
 }
 sc._header=html;sc._rows=rows
 const t=sc.querySelector('tr.focusRow')
 sc.scrollTop=center&&t?t.offsetTop-sc.clientHeight/2:top
 sc.scrollLeft=left
}
function chooser(c){
 $('selectors').innerHTML=selectBox('seg',['NFO','BFO','MCX','CDS','NCO','NCDEX'],c.exchange,'Exchange')+
 fo('underlyings',withLogo({ex:c.exchange,root:c.root},esc(c.root))+icon('chevron-down',13),'underlying','','Choose underlying')+selectBox('expiry',c.expiries.length?c.expiries:['Futures only'],c.expiry,'Expiry')+
 `<span class="spacer"></span>${button('export',icon('download',14),'square','chain','Export full option chain CSV')}${button('feeds',c.connected?icon('radio',15)+' Angel One':'Connect feed','secondary')}`
 for(let [name,prop] of [['seg','exchange'],['expiry','expiry']]){
  $(name).onchange=e=>{
     selection={exchange:c.exchange,root:c.root,expiry:c.expiry,[prop]:e.target.value}
     if(prop!=='expiry')selection.expiry=''
     if(prop==='exchange')selection.root=''
     pivot='';lastView='';panel='Overview';sync().catch(e=>toast(e.message,true))
  }
 }
}
function switcher(){
 renderLive($('chainTabs'),items('fo-panel',['Overview','Greeks','Depth & OI','Futures'].map(k=>[k,k]),panel)+
 `<span class="spacer"></span>${fo('scope',scope==='All'?'± 10 strikes':'All strikes','text')}${fo('atm','ATM','secondary')}`)
}
function buildTools(c){
 const key=[c.exchange,c.root,c.expiry,c.saved.join(' '),S.noted.includes('template:'+template),pivot,c.rows.length].join('/')
 if(key===builderKey)return
 builderKey=key
 $('builder').innerHTML=`<div class="bar"><h2>Strategy basket</h2><span class="spacer"></span>${fo('library',icon('book-open',15)+' Saved ('+c.saved.length+')','text')}</div>
 <div class="presets">${selectBox('template',Object.keys(presets),template,'Strategy template')}<span id="templateNote">${noteBtn('template:'+template,template,'')}</span>${fo('apply','Build','secondary')}</div>
 <div class="centerSelect"><label>Center ${selectBox('pivot',pivot?c.rows.map(r=>r.k):['ATM',...c.rows.map(r=>r.k)],pivot||'ATM','Center strike')}</label>
 <label>Steps ${selectBox('gap',[1,2,3,4,5,6,8,10,15,20],gap,'Strike spacing')}</label></div>`
 $('template').onchange=e=>{template=e.target.value;$('templateNote').innerHTML=noteBtn('template:'+template,template,'')}
 $('pivot').onchange=e=>setPivot(e.target.value==='ATM'?'':e.target.value)
 $('gap').onchange=e=>gap=Number(e.target.value)
}
function setPivot(v){
 pivot=v;builderKey=''
 buildTools(S.chain);chainTable(S.chain,true)
}
function basketView(c){
 const b=c.basket,rows=b.rows
 const hash=JSON.stringify([c.draftId,S.noted.includes(c.draftId),strategyName,rows.map(r=>[r.key,r.side,r.qty])])
 if(hash!==lastLegs){
   lastLegs=hash
   renderLive($('legs'),`<div class="basketTitle"><b>${rows.length} / 12 legs</b><span class="spacer"></span>${rows.length?noteBtn(c.draftId,strategyName==='Custom basket'?'Basket · '+rows[0].sym:strategyName):''}${fo('save','Save','text')}${fo('clear','Clear','text')}</div>`+
    (rows.length?rows.map((r,j)=>`<div class="leg" data-key="${esc(r.key)}">
    ${fo('flip',r.side[0],r.side==='Buy'?'buyLeg':'sellLeg',j,'Switch side')}${logo(r,true)}<div><b title="${esc(r.sym)}">${esc(r.sym)}</b><small id="legPrice${j}"></small></div>
    <input aria-label="Leg ${j+1} quantity" data-leg="${j}" value="${r.qty}" inputmode="decimal">
    ${fo('remove',icon('x',14),'tiny',r.key,'Remove leg')}</div>`).join(''):`<div class="guide">${icon('layers',24)}<b>Start with a template</b><span>Choose Build, or use B and S on the chain to add individual legs.</span></div>`))
   document.querySelectorAll('[data-leg]').forEach(el=>el.onchange=async()=>{
     let legs=rawLegs(),j=+el.dataset.leg,old=legs[j].qty
     legs[j].qty=Number(el.value)
     try{await basketOp('set',{legs})}catch(e){el.value=old;toast(e.message,true)}
   })
 }
 rows.forEach((r,j)=>$('legPrice'+j).textContent=(r.reason?'':'Live · ')+unit(r)+num(r.p,6,2)+' × '+(r.mult||'—')+(r.reason?' · '+r.reason:''))
 const pf=b.payoff
 $('outlook').innerHTML=rows.length?`<div class="strategyLabel">${esc(strategyName)}</div>
 ${pair(b.premium<0?'Net credit':'Net debit',b.premium==null?'—':money(Math.abs(b.premium)))}
 ${pf?`<canvas id="payoff"></canvas>${pair('Max profit',pf.high==null?'Unbounded':money(pf.high),'up')}${pair('Max loss',pf.low==null?'Unbounded':money(Math.min(0,pf.low)),'down')}${pair('Breakevens',pf.roots.map(x=>num(x,4,2)).join(' / ')||'—')}`:'<p>Expiry payoff needs priced legs on one underlying and expiry, including an option.</p>'}
 ${b.risk?`<div class="netRisk">${['delta','gamma','theta','vega'].map(k=>`<div>${k}<b>${num(b.risk[k],k==='gamma'?4:2)}</b></div>`).join('')}</div>`:''}
 <p class="fine">Estimates use available bid or ask, otherwise the last price. Expiry values exclude fees, taxes and slippage.</p>`:''
 renderLive($('basketActions'),rows.length?`<button class="primary" data-act="fo-review" ${b.ready?'':'disabled'}>${b.ready?'Review paper basket':'Waiting for fresh quotes'}</button>`:'')
 payChart()
}
function payChart(){
 if(!$('payoff')||!S?.chain?.basket.payoff)return
 const [c,w,h]=surface($('payoff'));if(!c)return
 const points=S.chain.basket.payoff.curve,ys=points.map(p=>p[1])
 const lo=Math.min(0,...ys),hi=Math.max(0,...ys)
 const X=x=>10+(w-20)*(x-points[0][0])/(points.at(-1)[0]-points[0][0]||1)
 const Y=y=>9+(hi-y)/(hi-lo||1)*(h-37)
 line(c,5,Y(0),w-5,Y(0),muted)
 points.slice(1).forEach(([x,y],j)=>line(c,X(points[j][0]),Y(points[j][1]),X(x),Y(y),(points[j][1]+y)>=0?teal:red,2))
 c.fillStyle=muted;c.fillText(num(points[0][0],2,0),5,h-11);c.textAlign='right';c.fillText(num(points.at(-1)[0],2,0),w-5,h-11)
 c.textAlign='center';c.fillText('Expiry P&L',w/2,h-11)
}
function renderChain(){
 const c=S.chain
 selection={exchange:c.exchange,root:c.root,expiry:c.expiry}
 const id=[c.exchange,c.root,c.expiry].join('|')
 const reset=lastView!==id
 if(reset){chooser(c);switcher();lastView=id}
 chainHeader(c);chainTable(c,reset||(!focusedRow&&!!c.atm));focusedRow=c.atm
 buildTools(c);basketView(c)
}
function rawLegs(){return S.chain.basket.rows.map(({key,side,qty})=>({key,side,qty}))}
async function basketOp(action,args={}){
 const res=await api('basket',{action,...args})
 await sync()
 return res
}
function presetLegs(){
 const c=S.chain,base=Number(pivot)||c.atm
 if(!base)throw new Error('Select a center strike in the chain first.')
 const j=c.rows.findIndex(r=>r.k===base)
 const widths=[c.rows[j+1]?.k-base,base-c.rows[j-1]?.k].filter(v=>v>0)
 const spacing=Math.min(...widths)*gap
 return presets[template].map(([cp,offset,weight])=>{
    let r=c.rows.find(r=>Math.abs(r.k-base-offset*spacing)<1e-7)
    if(!r?.[cp])throw new Error('A required strike is missing. Try another center or step size.')
    return {key:r[cp].key,side:weight>0?'Buy':'Sell',qty:Math.abs(weight)}
 })
}
let reviewed=null
async function chainAction(action,v,btn){
 if(action==='ticket'){
   await api('basket',{action:'append',key:active,side,qty:fields.qty})
   strategyName='Custom basket'
   const i=selected()
   if(i.root&&['Future','Option'].includes(i.form)){selection={exchange:i.ex,root:i.root,expiry:i.expiry};pivot=''}
   tab='chain';await sync();return
 }
 const c=S.chain,b=c.basket
 switch(action){
 case 'underlyings':{
   dialog('underlyings','Choose underlying',`<div class="lookup">${icon('search',18)}<input id="rootsQuery" placeholder="Search ${esc(c.exchange)} symbols" autocomplete="off" spellcheck="false"></div><div id="rootsList"></div>`)
   const input=$('rootsQuery')
   input.oninput=()=>{
     const q=input.value.trim().toUpperCase()
     $('rootsList').innerHTML=c.roots.filter(r=>r&&r.toUpperCase().includes(q)).map(r=>
       fo('root',logo({ex:c.exchange,root:r})+esc(r)+(r===c.root?icon('circle-check',16):''),'rootOption'+(r===c.root?' current':''),r)
     ).join('')||'<p>No matching underlyings.</p>'
   }
   input.oninput();input.focus()
   input.onkeydown=e=>{
     if(e.key==='Enter'){$('rootsList').querySelector('button')?.click();e.preventDefault()}
     if(e.key==='ArrowDown'){$('rootsList').querySelector('button')?.focus();e.preventDefault()}
   }
   return
 }
 case 'root':
   closeDialog()
   if(c.root===v)return
   selection={exchange:c.exchange,root:v,expiry:''};pivot='';lastView='';panel='Overview'
   await sync();return
 case 'panel':panel=v;switcher();chainTable(c,true);return
 case 'scope':scope=scope==='All'?'10':'All';switcher();chainTable(c,true);return
 case 'atm':if(!c.atm)throw new Error('A reference price is needed to locate ATM.');setPivot('');return
 case 'strike':setPivot(v);return
 case 'buy':case 'sell':
    strategyName='Custom basket'
    await basketOp('append',{key:v,side:action==='buy'?'Buy':'Sell'});return
 case 'apply':{
    const legs=presetLegs()
    if(b.rows.length){
      dialog('prefs','Replace the draft?',`<p>Load ${esc(template)} in place of the current draft. Saved strategies and positions are unchanged.</p>${fo('replace','Replace draft','primary')}`)
      return
    }
    strategyName=template;await basketOp('set',{legs,newStrategy:true});return
 }
 case 'replace':strategyName=template;await basketOp('set',{legs:presetLegs(),newStrategy:true});closeDialog();return
 case 'clear':strategyName='Custom basket';await basketOp('set',{legs:[]});return
 case 'flip':{
   let legs=rawLegs()
   legs[v].side=legs[v].side==='Buy'?'Sell':'Buy'
   strategyName='Custom basket';await basketOp('set',{legs});return
 }
 case 'remove':strategyName='Custom basket';await basketOp('remove',{key:v});return
 case 'save':if(!b.rows.length)throw new Error('Add a leg first.')
   dialog('prefs',logoStack(b.rows.map(r=>r.key))+'Save strategy',`<p>Stores the exact instruments, sides and quantities locally. Dated contracts keep their original expiries.</p><input id="strategy" maxlength="60" value="${esc(strategyName)}">${fo('store','Save strategy','primary')}`)
   $('strategy').select();return
 case 'store':{
    let name=$('strategy').value.trim()
    if(!name)throw new Error('Enter a name.')
    await basketOp('save',{name});strategyName=name;closeDialog();toast('Saved locally');return
 }
 case 'library':dialog('prefs','Saved strategies',`<p>Load replaces the current draft. Save any changes before loading.</p>${c.saved.map(k=>`<div class="result saved">${logoStack(c.savedKeys[k])}${esc(k)}<span class="spacer"></span>${noteBtn(c.strategyIds[k],k)}${fo('load','Load','secondary',k)}${fo('forget',icon('x'),'square',k,'Remove saved strategy')}</div>`).join('')||'<p>Save a basket to reuse it here.</p>'}`);return
 case 'load':strategyName=v;await basketOp('load',{name:v});closeDialog();return
 case 'forget':dialog('prefs',logoStack(c.savedKeys[v])+'Remove saved strategy?',`<p>${esc(v)}</p>${fo('delete','Remove','secondary',v)}`);return
 case 'delete':await basketOp('delete',{name:v});closeDialog();return
 case 'review':{
   if(!b.ready)throw new Error('All legs require a fresh quote.')
   reviewed=rawLegs()
   dialog('prefs','Review paper basket',`<p>Immediate simulated market orders. All legs fill together or the entire basket is rejected. Collateral is checked in leg order without spread offsets.</p>
    ${b.rows.map(r=>pair(withLogo(r,esc(r.side+' '+r.qty+' × '+r.sym)),nativePx(r.p,r))).join('')}
    ${pair('Gross order value',money(b.gross))}${pair('Est. fees + slippage',money(b.costs))}${pair('Available cash',money(S.account.free))}
    <p>Prices can change before submission. Short options can cause losses beyond posted collateral.</p>${fo('execute','Simulate '+b.rows.length+' orders','primary')}`);return
 }
 case 'execute':{
    btn.disabled=true
    try{
       const done=await basketOp('execute',{name:strategyName,legs:reviewed})
       toast('Paper basket #'+done.basket+' filled · '+done.count+' legs')
       strategyName='Custom basket';closeDialog()
    }finally{btn.disabled=false}
    return
 }
 case 'help':dialog('prefs','Reading the chain',`<p>Loaded ${num(c.options,0)} options and ${num(c.futureCount,0)} futures from Angel One. The selected expiry is scanned in batches. Prices, OI and volume can have different update times.</p>
 <p>Put–call ratios divide put totals by call totals for the entire selected expiry, even with a strike filter. An asterisk means incomplete coverage. Max pain minimizes total intrinsic payout using observed open interest. Top OI marks the largest strike concentration.</p>
 <p>Open interest and volume show feed quantities. NSE closing volume is converted from lots to units. Δ OI compares with the previous available close where supported.</p>
 <p>Model IV and Greeks use Black–Scholes or a futures model with ${num(c.rf)}% annual interest, no dividend and estimated expiry times. Vega is per volatility point and theta per day. Undefined results appear as dashes.</p>
 <p>Press B or S next to a contract to add a lot. Choose a strike as the strategy center or choose ATM. Preset steps use local strike spacing. The basket is simulated only while quotes are fresh.</p>`);return
 }
}
