'use strict';
let S,tab='terminal',dock='positions',activity='orders',side='Buy',kind='Market',tif='GTC',editing=null,reduce=false,fields={},active='',modal='',group='All',searchRows=[],querySeq=0,busy=false,syncSeq=0,toastTimer
const api=(op,obj={})=>window.webkit.messageHandlers.desk.postMessage({op,...obj})
const selected=()=>S.items[S.config.selected]
const esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;')
const icon=(n,w=16)=>`<svg width="${w}" height="${w}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" aria-hidden="true">${icons[n]||''}</svg>`
const button=(act,text,cl='',val='',title='')=>`<button class="${cl}" data-act="${act}" data-val="${esc(val)}" title="${esc(title)}">${text}</button>`
const formats=new Map()
function num(n,d=2,min=d,locale='en-IN'){
 if(n==null||!Number.isFinite(+n))return '—'
 const key=locale+'|'+d+'|'+min
 if(!formats.has(key))formats.set(key,new Intl.NumberFormat(locale,{minimumFractionDigits:min,maximumFractionDigits:d}))
 return formats.get(key).format(+n)
}
const money=(n,plus=false)=>n==null?'—':(n<0?'−':plus&&n>0?'+':'')+'₹'+num(Math.abs(n))
const pct=(n,plus=false)=>n==null?'—':(plus&&n>0?'+':'')+num(n*100,n!==0&&Math.abs(n)<.0001?4:2)+'%'
const shortNumber=new Intl.NumberFormat('en-US',{notation:'compact',maximumFractionDigits:2})
const compact=n=>n==null?'—':shortNumber.format(n)
const sign=n=>n>0?'up':n<0?'down':''
const unit=i=>i.ccy==='USD'?'$':i.ccy&&i.ccy!=='INR'?esc(i.ccy)+' ':'₹'
function price(n,i,symbol=true){
 if(n==null)return '—'
 const d=Math.max(i.src==='Kraken'||i.src==='Deriv'&&i.ex==='FX'?6:i.asset==='FX'?4:2,Math.min(10,(String(i.tick||.01).split('.')[1]||'').length,10),Math.ceil(-Math.log10(i.tick||.01)))
 return (symbol?unit(i):'')+num(n,d,d,i.ccy==='USD'?'en-US':'en-IN')
}
const istDay=new Intl.DateTimeFormat('en-GB',{day:'2-digit',month:'short',timeZone:'Asia/Kolkata'})
const istTime=new Intl.DateTimeFormat('en-GB',{hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZone:'Asia/Kolkata'})
function stamp(t,type='full'){
 if(!t)return '—'
 const date=istDay.format(t*1000),hm=istTime.format(t*1000)
 return type==='date'?date:type==='hm'?hm:date+' '+hm
}
function toast(text,warning=false,instrument=null){
 $('toast').hidden=false;$('toast').className=warning?'warn':''
 $('toast').innerHTML=(instrument?logo(instrument,true):icon(warning?'info':'circle-check',18))+esc(text)
 clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,4300)
}
const pair=(label,v,cl='')=>`<div class="pair"><span>${label}</span><b class="${cl}">${v}</b></div>`
const items=(id,entries,value)=>entries.map(([v,label])=>button(id,label,value===v?'active':'',v)).join('')
const mainNav=[['terminal','chart-candlestick','Terminal'],['chain','layers','F&O'],['portfolio','briefcase-business','Portfolio'],['analytics','chart-no-axes-combined','Analytics'],['activity','scroll-text','Activity']]
function summaryView(){
 const a=S.account
 renderLive($('summary'),[
   ['Portfolio value',money(a.nav),'',button('settings',icon('settings-2',13),'tiny','','Configure capital')],
   ['Available cash',money(a.free),a.free<0?'down':''],
   ['Capital in use',money(a.used),''],
   ['Open P&L',money(a.unreal,true),sign(a.unreal)],
   ['Total P&L',money(a.pnl,true),sign(a.pnl),`<small class="${sign(a.pnl)}">${pct(a.pnl/S.config.capital,true)}</small>`]
 ].map(([k,v,c,h])=>`<div class="sum"><span>${k}${k==='Portfolio value'?h:''}</span><div class="${c}">${v}${k==='Total P&L'?h:''}</div></div>`).join(''))
}
function chrome(){
 const a=S.account
 renderLive($('nav'),items('nav',mainNav.map(([v,n,l])=>[v,icon(n,17)+l]),tab))
 const on=S.connected.includes('Angel One')
 renderLive($('feed'),`<i class="dot ${on?'green':''}"></i>${on?'Angel One':'Connect feeds'} ${icon('chevron-down',13)}`)
 if(tab!=='chain')summaryView()
 let problems=Object.keys(S.problems)
 renderLive($('footer'),button('feeds',`<i class="dot ${problems.length?'amber':'green'}"></i>${problems.length?esc(problems.join(', '))+' · Check feeds':'Paper engine online'}`)+
   `<em></em>${S.fx?'USD/INR '+num(S.fx.rate,4)+' · '+esc(S.fx.date)+' reference':'Waiting for USD/INR'}<em></em>${a.rows.some(r=>r.reason)?'<span class="amberText">Includes last known marks</span>':'Local ledger'}`)
 $('time').textContent=new Date().toLocaleTimeString('en-GB',{timeZone:'Asia/Kolkata'})+' IST'
}
function instrument(){
 const i=selected()
 renderLive($('instrument'),`<div class="selected">${logo(i)}<div>${button('search',esc(i.sym)+icon('chevron-down',15),'name')}<small>${esc(i.ex==='WORLD'?'Yahoo · Delayed futures':i.publicView?'Yahoo · View only':i.src==='Angel One'?i.ex:i.src==='Kraken'?'Kraken mid':i.src==='Deriv'?'Deriv mid':i.src==='Alpaca'?'Alpaca IEX mid':i.src)} · ${esc(i.form==='Spot'?i.asset:i.form)}</small></div>
 ${holdingNote(i)}${button('watch',icon('star',16),S.config.watch.includes(active)?'starred square':'square',active,'Toggle watchlist')}
 </div><div class="quote" id="liveQuote"></div>`)
 renderLive($('tools'),`<div>${items('period',[[60,'1m'],[300,'5m'],[900,'15m'],[3600,'1h'],[86400,'1D']],chartSec)}</div>
 <em></em>${button('mode',icon(mode==='line'?'chart-line':'chart-candlestick',16),'','','Change chart type')}
 ${button('ma','SMA 20',average?'gold':'','','Toggle 20-period average')}<span class="spacer"></span>
 ${button('attribution','TradingView','','','Lightweight Charts™ by TradingView')} ${button('expand',icon($('terminal').classList.contains('big')?'shrink':'expand',15),'','','Expand chart')}`)
 updateQuote()
}
function updateQuote(){
 const i=selected(),q=i.quote,c=q?.prev?q.p/q.prev-1:null
 const {live,label}=freshness(i)
 $('liveQuote').innerHTML=`<b>${price(q?.p,i)}</b><small class="${sign(c)}">${pct(c,true)} ${i.ex==='COIN'||i.src==='Kraken'?'24h':''}</small>`
 $('depth').innerHTML=[['Bid',q?.bid,'up'],['Ask',q?.ask,'down'],['High',q?.high],['Low',q?.low]].map(([k,v,cl])=>`<div><span>${k}</span><b class="${cl||''}">${price(v,i,false)}</b></div>`).join('')+`<div class="asof"><span><i class="dot ${live?'green':'amber'}"></i>${esc(live?label:q?.reference?q.source:i.reason)}</span><b>${stamp(q?.ts)}</b></div>`
}
function resetTicket(order=null){
 editing=order?.id||null;side=order?.side||'Buy';kind=order?.kind||'Market';reduce=!!order?.reduce
 tif=order?.tif||'GTC';const i=selected()
 fields={qty:order?.qty??(i.minQty||(i.asset==='Crypto'?Math.max(i.step,.001):i.step)),limit:order?.limit||'',stop:order?.stop||''}
 ticket()
}
function field(name,label,other='',suffix=''){
 return `<label><span>${label}${other}</span><div class="input"><input id="${name}" inputmode="decimal" autocomplete="off" placeholder="0.00" value="${esc(fields[name])}"><small>${esc(suffix)}</small></div></label>`
}
function ticket(){
 const i=selected(),lot=['Option','Future'].includes(i.form)
 $('order').innerHTML=`<div class="bar"><h2>${withLogo(i,editing?'Modify #'+editing:'Order ticket')}</h2><span class="spacer"></span>${editing?button('reset',icon('x'),'square'):button('fo-ticket',icon('layers',15)+' Basket','basketAdd','','Add this quantity and side to a basket')+button('settings',icon('sliders-horizontal',16),'square','','Trading assumptions')}</div>
 <div class="ticket"><div class="sides ${side}">${items('side',[['Buy','Buy'],['Sell','Sell']],side)}</div>
 <div class="kind">${items('kind',['Market','Limit','Stop','Stop limit'].map(k=>[k,k]),kind)}</div>
 ${field('qty',lot?'Lots':'Quantity',`<small>${lot?'× '+(i.mult||'—')+' per point':i.minQty?'Min '+i.minQty:'Step '+num(i.step,10,0)}</small>`,lot?'lots':i.ex==='COIN'||i.ex==='METAL'||i.ex==='FX'?i.sym.split('/')[0]:'units')}
 ${kind.startsWith('Stop')?field('stop','Trigger price','',i.ccy):''}
 ${kind.includes('imit')?field('limit','Limit price',button('last','Use last','text'),i.ccy):''}
 <div class="options"><label class="check"><input id="reduce" type="checkbox" ${reduce?'checked':''}>Reduce only</label>${kind!=='Market'?`<select id="tif" title="Time in force">${['GTC','DAY','IOC'].map(x=>`<option ${x===tif?'selected':''}>${x}</option>`).join('')}</select>`:'<small>Immediate</small>'}</div>
 <div id="estimate"></div>
 <div id="submit"></div>
 </div>`
 $('order').querySelectorAll('input[inputmode]').forEach(el=>el.oninput=()=>{fields[el.id]=el.value;estimate()})
 $('reduce').onchange=e=>{reduce=e.target.checked;estimate()}
 if($('tif'))$('tif').onchange=e=>{tif=e.target.value;estimate()}
 estimate()
}
function estimate(){
 const i=selected(),q=i.quote,a=S.account,s=S.config,dir=side==='Buy'?1:-1
 const market=kind==='Market',rate=i.inrRate??(i.ccy==='USD'?S.fx?.rate:i.ccy==='INR'?1:null),qty=Number(fields.qty)
 const p=Number(kind.includes('imit')?fields.limit:kind==='Stop'?fields.stop:(dir===1?q?.ask:q?.bid)||q?.p)
 const held=a.rows.find(r=>r.key===active)?.qty||0
 const value=p*rate*qty*i.mult
 const add=Math.max(0,qty-Math.max(0,-dir*held))
 const factor=i.form==='Future'?s.margin/100:i.form==='Option'&&dir<0?1+(i.strike||p)*s.margin/100/p:1
 const valid=value>0&&i.mult
 $('estimate').innerHTML=pair('Order value',valid?money(value):'—')+pair('Est. fee · '+num(s.fee,2,0)+' bps',valid?money(value*s.fee/10000):'—')+pair('New capital required',valid?money(p*rate*add*i.mult*factor):'—')+
  `<div class="note">${i.form==='Reference'?'Reference instrument only':!i.mult?'Unverified multiplier · View only':(i.ccy==='USD'?'USD · ':'')+'Slippage '+num(s.slip,2,0)+' bps'+(held?' · Holding '+num(held,10,0):'')}</div>`
 const connect=i.reason==='Connect feed'
 const block=!!i.reason&&(market||tif==='IOC'||['Expired','View only'].includes(i.reason))
 const submit=connect?button('feeds','Connect '+esc(i.src),'primary'):`<button class="place ${side}" data-act="place" ${busy||block?'disabled':''} title="${esc(i.sym)}"><span>${block?esc(i.reason):esc((editing?'Replace · ':'')+side+' '+i.sym)}</span> ${icon('arrow-right',17)}</button>`
 if($('submit').dataset.markup!==submit){$('submit').dataset.markup=submit;renderLive($('submit'),submit)}
}
function table(headers,rows,empty){
 if(!rows.length)return `<div class="empty">${icon('layers',26)}<div><b>${esc(empty[0])}</b><small>${esc(empty[1])}</small></div></div>`
 return `<table><thead><tr>${headers.map(h=>'<th>'+h+'</th>').join('')}</tr></thead><tbody>${rows.map(row=>'<tr>'+row.map(x=>'<td>'+x+'</td>').join('')+'</tr>').join('')}</tbody></table>`
}
const link=r=>button(r.manual?'manual-view':'pick',withLogo(r,esc(r.sym)),'link',r.key,r.sym)+` <small>${esc(r.ex)}</small>`
const pnl=n=>`<b class="${sign(n)}">${money(n,true)}</b>`
const nativePx=(n,r)=>n==null?'—':unit(r)+num(n,10,2,r.ccy==='USD'?'en-US':'en-IN')
function records(type,full=false,positionRows=S.account.rows){
 if(type==='positions'){
   return table(['Instrument','Quantity','Avg. price','Last',...(full?['Price status']:[]),'Exposure',...(full?['In use']:[]),'Open P&L',''],positionRows.map(r=>[
     link(r)+(r.manual?'':holdingNote(r))+(r.reason?` <span class="amberText" title="${esc(r.reason)} · ${stamp(r.ts)}">•</span>`:''),
     num(r.qty,10,0),nativePx(r.avg,r),nativePx(r.price,r),...(full?[r.manual?manualStatus(r):esc(S.items[r.key]?.publicView?'Last known':freshness(S.items[r.key]).label)]:[]),money(r.value),...(full?[money(r.used)]:[]),pnl(r.pnl),
     r.manual?manualButtons(r):noteBtn(r.positionId,r.sym+' · '+r.ex+' · '+(r.qty>0?'Long':'Short'))+' '+(r.reason==='Expired'?button('settle','Settle','secondary',r.key):button('protect','Exits','secondary',r.key,'Link a stop and target')+' '+button('closePosition','Close','secondary',r.key))]),
     ['No open positions','Your filled paper orders will appear here.'])
 }
 if(type==='manual')return manualHistory()
 if(type==='fills'){
   return table(['Filled · IST','Instrument','Side','Quantity','Fill price',...(full?['FX','Multiplier']:[]),'Value','Fee','Closed P&L'],S.fills.map(f=>[
     stamp(f.time),link(f)+holdingNote(f)+(f.basket?noteBtn('basket:'+f.basket,f.strategy+' · #'+f.basket,'Strategy'):''),`<span class="${f.side}">${f.side}</span>`,num(f.qty,10,0),nativePx(f.price,f),...(full?[num(f.fx,4,0),f.mult]:[]),money(f.value),money(f.fee),f.closed?pnl(f.net):'—']),['No fills yet','Filled orders and execution costs appear here.'])
 }
 const orders=type==='pending'?S.pending:S.orders
 return table(['Order','Instrument','Side','Type','Quantity','Limit / Stop','Status',''],orders.map(o=>[
    '#'+o.id+' <small>'+stamp(o.time)+'</small>',link(o),`<span class="${o.side}">${o.side}</span>`,o.kind+' '+(o.tif||'')+(o.basket?' · '+esc(o.strategy)+' #'+o.basket+noteBtn('basket:'+o.basket,o.strategy+' · #'+o.basket,''):'')+(o.peer?' · OCO #'+o.peer:''),num(o.qty,10,0),[o.limit,o.stop].filter(Boolean).map(p=>nativePx(p,o)).join(' / ')||'—',
    `<span class="${o.status==='Filled'?'up':o.status==='Rejected'?'down':''}">${o.triggered&&o.status==='Open'?'Triggered':o.status}</span>`,
    o.status==='Open'?(o.peer?'':button('edit',icon('pencil',14),'tiny',o.id,'Modify'))+button('cancel',icon('x',15),'tiny',o.id,'Cancel'):esc(o.reason||nativePx(o.price,o))]),['No '+(type==='pending'?'open ':'')+'orders','Submitted paper orders appear here.'])
}
function dockView(){
 renderLive($('dockhead'),items('dock',[['positions','Positions <small>'+S.account.rows.length+'</small>'],['pending','Open orders <small>'+S.pending.length+'</small>'],['fills','Fills']],dock)+`<span class="spacer"></span>${button('nav','View activity '+icon('arrow-up-right',14),'text','activity')}`)
 renderLive($('dockrows'),records(dock))
}
function pageHead(label,sub,action){
 return `<div class="pagehead"><div><h1>${label}</h1><p>${sub}</p></div>${action}</div>`
}
const exportBtn=k=>button('export',icon('download',15)+' Export CSV','secondary',k)
const colors=['#3dd6b1','#7797fa','#fdbe68','#b398fa','#ff818a','#51bfd9','#99c873']
function pageView(){
 const page=$('page'),sections=[...page.querySelectorAll('.scroll,#exposures')]
 const offsets=sections.map(el=>[el.scrollLeft,el.scrollTop])
 const focus=document.activeElement?.id
 renderPage()
 page.querySelectorAll('.scroll,#exposures').forEach((el,j)=>{
    if(!offsets[j])return
    ;[el.scrollLeft,el.scrollTop]=offsets[j]
 })
 if(focus&&['curve','fan','distribution','dailyHist','draw'].includes(focus))$(focus)?.focus({preventScroll:true})
}
function renderPage(){
 const a=S.account,s=S.config,m=S.stats,r=$('page')
 if(tab==='activity'){
   renderLive(r,pageHead('Activity','Showing the latest 250 records per tab. Exports include the full ledger.',exportBtn(activity))+
   `<section class="pane"><div class="tabs">${items('activity',[['orders','Orders'],['fills','Fills'],['manual','Manual holdings']],activity)}</div><div class="scroll">${records(activity,true)}</div></section>`)
   return
 }
 if(!m)return
 const subtitle='Since '+stamp(s.started)+' IST · Starting capital '+money(s.capital)
 if(tab==='portfolio'){
   renderLive(r,portfolioView(subtitle))
 }else{
   const groupCard=(title,entries)=>`<div class="pane metrics"><h2>${title}</h2>${entries.map(([name,key,f=num])=>pair(name,f(m[key]))).join('')}</div>`
   const header=pageHead('Analytics',subtitle,`<div class="reportActions">${segments('risk',['Overview','Monte Carlo','Risk lab','Ratios'],riskTab)}${exportBtn('report')}</div>`)
   const ratios=`    <div class="cards">
    ${groupCard('Return & risk',[['CAGR','cagr',pct],['Mean daily return','dailyAvg',pct],['Annualized volatility','vol',pct],['Downside deviation','downside',pct],['Sharpe ratio','sharpe'],['Sortino ratio','sortino'],['Calmar ratio','calmar'],['Omega ratio','omega']])}
    ${groupCard('Downside & distribution',[['Max. observed drawdown','markDD',pct],['Daily max. drawdown','maxDD',pct],['Longest drawdown · observations','underwater',String],['Ulcer index','ulcer',pct],['Historical VaR · 95%','var95',pct],['Expected shortfall · 95%','es95',pct],['Skewness','skew'],['Excess kurtosis','kurtosis'],['Positive days','positive',pct]])}
    ${groupCard(withLogo({ex:'NSE',root:'NIFTY'},'Nifty 50 comparison'),[['Annualized Jensen’s alpha','alpha',pct],['Beta','beta'],['Correlation','correlation'],['R²','r2'],['Tracking error','tracking',pct],['Information ratio','information'],['Treynor ratio','treynor'],['Risk-free assumption','rf',()=>num(s.rf)+'%']])}
    ${groupCard('Closed trades',[['Closing fills','closed',String],['Wins / losses','wins',()=>m.wins+' / '+m.losses],['Win rate','winRate',pct],['Profit factor','profitFactor'],['Expectancy','expectancy',money],['Payoff ratio','payoff'],['Average win','avgWin',money],['Average loss','avgLoss',money]])}
    ${groupCard('Execution & extremes',[['Traded value','volume',money],['Turnover / capital','turnover'],['Fees','fees',money],['Modeled slippage','slip',money],['Best close','biggest',money],['Worst close','smallest',money],['Best day','best',pct],['Worst day','worst',pct]])}
    <section class="pane metrics"><h2>Concentration</h2>${pair('Largest absolute weight',pct(m.largest))}${pair('Herfindahl index',num(m.concentration,4))}${pair('Effective positions',num(m.effective))}${pair('Long exposure',money(m.grossLong??0))}${pair('Short exposure',money(m.grossShort??0))}<h2 style="margin-top:15px">Monthly returns</h2>${m.months.map(([k,v])=>pair(k,pct(v,true),sign(v))).join('')||'<p>Available after consecutive daily observations.</p>'}</section></div>
    <p class="method">The drawdown chart uses intraday marks. Daily performance uses the last observed mark per IST calendar day, including today. Ratios annualize over 365 days. Missing daily intervals are excluded, including from monthly returns. Nifty comparisons require matching marks. CAGR needs 30 elapsed days and tail risk needs 20 returns. A dash indicates insufficient data or an undefined ratio. Short histories can be misleading.</p>`
   renderLive(r,header+(riskTab==='Monte Carlo'?scenarios(true):riskTab==='Risk lab'?riskLab():riskTab==='Ratios'?ratios:derivativeRisk()+overview(m)+historyPlots(m)+ratios))
 }
 drawReport()
}
function setModalOpen(open){
 $('shade').hidden=!open
 for(const el of document.querySelectorAll('body > header,body > main,body > footer'))el.inert=open
}
function closeDialog(){
 modal='';setModalOpen(false);$('dialog').innerHTML='';querySeq++
}
function dialog(id,title,body){
 const refresh=modal===id&&(id==='cloud'||id==='feeds')
 modal=id;setModalOpen(true);$('dialog').className=id
 const content=`<div class="bar"><h2>${title}</h2><span class="spacer"></span>${button('dismiss',icon('x',18),'square','','Close dialog')}</div>${body}`
 if(refresh)renderLive($('dialog'),content)
 else $('dialog').innerHTML=content
}
function settings(){
 const locked=S.pending.length||S.fills.length||S.config.manualActivity
 const row=(k,label,unit,lock=false)=>`<label class="setting">${label}<div class="input"><input id="cfg-${k}" inputmode="decimal" value="${S.config[k]}" ${lock?'disabled':''}><small>${unit}</small></div></label>`
 dialog('prefs','Paper account',`<p>Starting cash locks after the first fill or manual entry, or while orders are open. The app never places orders with a broker.</p>
 ${row('capital','Starting cash','INR',locked)}${row('fee','Fee per fill','bps')}${row('slip','Adverse slippage','bps')}
 ${row('margin','Futures & short option margin','%',S.pending.length||S.account.rows.some(r=>!r.manual))}${row('rf','Annual risk-free rate','%')}
 <p>One basis point is 0.01%. Futures use a fraction of notional. Short options use a fraction of strike plus premium. Other positions use their full value. Collateral is checked at fill time.</p>
 <p>Pending orders run while the app is open and prices are fresh. DAY ends at midnight IST. Fills are simulated in full, without exchange queueing or automatic liquidation.</p>${button('save','Save settings','primary')}`)
}
let feedView=''
function feedFingerprint(){
 return JSON.stringify([S.feedStatus,S.connected,S.problems,S.autoConnect,...Object.values(S.streams||{}).map(v=>[v.status,v.count])])
}
function feeds(){
 feedView=feedFingerprint()
 const a=S.connected.includes('Angel One')
 const label=name=>esc(S.feedStatus?.[name]||'Disconnected')
 const auto=name=>S.autoConnect?.[name]&&S.feedStatus?.[name]!=='Connecting'?button('resume','Use saved credentials','secondary',name):''
 const broker=(name,id,first,second,description)=>{
   const field=(suffix,label)=>`<input type="password" autocomplete="off" spellcheck="false" aria-label="${label}" placeholder="${label}" id="${id}${suffix}">`
   const inputs=`<div class="connect broker">${field('ID',first)}${field('Secret',second)}${button('brokerOn','Save & connect','primary',name)}</div>`
   return `<section><h3>${name}<small>${label(name)} · ${esc(streamLabel(name))}</small></h3>
    <p>${description}</p>${S.connected.includes(name)?button('brokerOff','Pause until restart','secondary',name):auto(name)+inputs}</section>`
 }
 dialog('feeds','Market data',`<section><h3>Angel One <small>${label('Angel One')} · ${esc(streamLabel('Angel One'))}</small></h3>
 <p>${S.autoConnect?.['Angel One']?'Automatic sign-in on launch and session expiry. Your authenticator code is generated locally.':S.credentials?'Enter the current six-digit authenticator code to sign in.':'Place credentials.rtf beside Paperdesk.app.'}</p>
 ${a?button('disconnect','Pause until restart','secondary'):`${auto('Angel One')}<div class="connect"><input type="password" autocomplete="off" id="otp" maxlength="6" inputmode="numeric" placeholder="Six-digit code">${button('login','Sign in manually','primary')}</div>`}
 </section><section><h3>Coinbase <small>Crypto · ${esc(streamLabel('Coinbase'))}</small></h3><p>USD spot pairs use public quotes. Frankfurter supplies the daily conversion rate. ${S.fx?'₹'+num(S.fx.rate,4)+' per USD on '+esc(S.fx.date)+'.':''}</p></section>
 <section><h3>Kraken <small>Live FX · ${esc(streamLabel('Kraken'))}</small></h3><p>EUR/USD, GBP/USD and AUD/USD on the Live FX list show bid/ask midpoints. Candles use trades. Paper fills use the quoted side plus your slippage setting.</p></section>
 ${broker('Alpaca','alpaca','Alpaca Key ID','Alpaca Secret Key','US stocks and ETFs · IEX only. Up to 30 symbols stream at once. Quotes show the midpoint and candles use trades.')}
 <section><h3>Deriv <small>FX & metals · ${esc(streamLabel('Deriv'))}</small></h3><p>Public feed · no account or API key needed. 25 FX pairs in Currencies and gold, silver, platinum and palladium in Global metals. Prices use bid/ask midpoints. INR spot references are view-only. Indian futures use Angel One in the CDS, MCX, NCO and NCDEX lists.</p></section>
 <p class="brokerHelp">Save & connect verifies your Alpaca details and saves them in credentials.rtf for automatic sign-in. This local file is unencrypted. One-time codes and session tokens stay in memory. Yahoo prices are view-only and may be delayed.</p>
 <section><h3>Local update time <small id="latencyStats"></small></h3><div id="lagBars" aria-hidden="true"></div><p>From stream receipt to terminal update, before screen paint. Excludes provider and internet delays. The chart shows the latest minute of visible ticks.</p></section>
 <div id="issues">${Object.entries(S.problems).map(([k,v])=>`<p class="amberText">${esc(k)} · ${esc(v)}</p>`).join('')}</div>
 <div class="bar"><small>${num(S.instruments,0)} instruments · ${esc(S.updated)}</small><span class="spacer"></span>${button('refresh',icon('rotate-cw',14)+' Refresh list','secondary')}</div>`)
 showLatency(true)
}
function find(){
 group='All'
 dialog('finder','Find instrument · '+esc(currentList().name),`<div class="lookup">${icon('search',18)}<input id="query" placeholder="Search symbol, expiry, strike or exchange" autocomplete="off" spellcheck="false"></div><div id="groups"></div><div id="results"></div>`)
 $('query').focus()
 let timer
 $('query').oninput=()=>{querySeq++;$('results').innerHTML='';clearTimeout(timer);timer=setTimeout(()=>{if(modal==='finder')search()},110)}
 search()
}
async function search(){
 renderLive($('groups'),items('group',['All','Equity','F&O','Commodity','FX','Bonds','Crypto','US','Index'].map(g=>[g,g]),group))
 const seq=++querySeq
 const rows=await api('search',{q:$('query').value,group})
 if(seq!==querySeq||modal!=='finder')return
 searchRows=rows
 renderResults()
}
function renderResults(){
 renderLive($('results'),searchRows.map(i=>{
   let watch=S.config.watch.includes(i.id)
   return `<div class="result">${button('pick',`${logo(i)}<span><b>${esc(i.sym)}</b><small>${esc(i.asset==='FX'&&i.src!=='Kraken'||i.asset==='US'?i.src:i.name)} · ${esc(i.ex)} · ${esc(i.form)} ${esc(i.expiry||'')}</small></span><span class="spacer"></span><small>${!i.mult||i.form==='Reference'?'View only':esc(i.asset)}</small>`,'pick',i.id)}${button('watch',icon('star'),watch?'starred square':'square',i.id,'Toggle watchlist')}</div>`
 }).join('')||'<p>No matches. Try a shorter symbol or another market.</p>')
}
async function sync(){
 const seq=++syncSeq,next=await api('state',{tab,selection:{...selection,focus:pivot},riskWatch:riskTab==='Risk lab'&&riskScope==='Watchlist',risk:tab==='analytics'&&(riskTab==='Risk lab'||(scenario.source==='Holdings'&&riskTab!=='Ratios'))})
 if(syncSeq!==seq)return
 S=next;cloudIndicator(S.cloud);lastFull=Date.now();chrome();showLatency();if(modal==='feeds'&&feedView!==feedFingerprint()&&![...$('dialog').querySelectorAll('input')].some(e=>e.value||e===document.activeElement))feeds();$('loading').hidden=true
 $('terminal').hidden=tab!=='terminal';$('page').hidden=tab==='terminal'||tab==='chain';$('derivatives').hidden=tab!=='chain'
 if(tab==='terminal'){
   if(active!==S.config.selected){active=S.config.selected;resetTicket()}
   renderWatch();instrument();estimate();dockView();getBars()
 }else if(tab==='chain')renderChain();else if(!adjustingModel||riskTab!=='Monte Carlo'||tab!=='analytics')pageView()
}
async function pick(key){
 await api('select',{key});closeDialog();tab='terminal'
 $('terminal').classList.remove('big')
 await sync()
}
async function act(act,v,btn){
 if(act.startsWith('manual-'))return await manualAction(act.slice(7),v,btn)
 if(act.startsWith('list-'))return await listAction(act.slice(5),v)
 if(act.startsWith('mc-'))return experimentAction(act.slice(3),v)
 if(act.startsWith('report-'))return reportAction(act.slice(7),v)
 if(act.startsWith('fo-'))return await chainAction(act.slice(3),v,btn)
 switch(act){
 case 'valuation':valuation(v);return
 case 'cloud':await cloudPanel();return
 case 'drive':await cloudAction(v,btn);return
 case 'attribution':await api('attribution');return
 case 'pick':await pick(v);return
 case 'journal':await journal();return
 case 'note':await editNote(v);return
 case 'outline':addPrompts();return
 case 'doneNote':closeDialog();await sync();return
 case 'lists':listDialog();return
 case 'watch':await api('watch',{key:v});await sync();if(modal==='finder')renderResults();return
 case 'dismiss':closeDialog();return
 case 'nav':tab=v;$('page').scrollTop=0;break
 case 'search':find();return
 case 'group':group=v;search();return
 case 'settings':settings();return
 case 'save':await api('settings',Object.fromEntries(['capital','fee','slip','margin','rf'].map(k=>[k,$('cfg-'+k).value])));closeDialog();toast('Settings saved');break
 case 'feeds':feeds();return
 case 'refresh':await api('refresh');closeDialog();toast('Refreshing the instrument list');return
 case 'resume':await api('resume',{provider:v});closeDialog();toast(v+' connected');break
 case 'login':case 'disconnect':case 'brokerOn':case 'brokerOff':
   btn.disabled=true
   try{
     if(act==='login'){
       const otp=$('otp').value;$('otp').value='';btn.textContent='Connecting…'
       await api('login',{otp})
     }else if(act==='disconnect')await api('disconnect')
     else if(act==='brokerOff')await api('broker',{provider:v,pause:true})
     else {
       const id='alpaca',identity=$(id+'ID').value.trim(),secret=$(id+'Secret').value.trim()
       if(!identity||!secret)throw new Error('Enter both fields for '+v+'.')
       $(id+'ID').value='';$(id+'Secret').value=''
       btn.textContent='Checking…'
       await api('broker',{provider:v,identity,secret})
     }
     closeDialog();toast(act==='login'?'Angel One connected':act==='brokerOn'?v+' verified and saved locally':'Paused until restart')
   }finally{btn.disabled=false;if(act==='brokerOn')btn.textContent='Save & connect';if(act==='login')btn.textContent='Connect Angel One'}
   break
 case 'period':chartSec=Number(v);instrument();getBars();return
 case 'mode':mode=mode==='line'?'candle':'line';instrument();paint();return
 case 'ma':average=!average;instrument();paint();return
 case 'expand':$('terminal').classList.toggle('big');instrument();paint();return
 case 'retry':getBars(true);return
 case 'dock':dock=v;dockView();return
 case 'activity':activity=v;pageView();return
 case 'export':if(await api('export',{table:v,selection}))toast('CSV saved');return
 case 'side':side=v;ticket();return
 case 'kind':kind=v;ticket();return
 case 'reset':resetTicket();return
 case 'last':fields.limit=selected().quote?.p||'';ticket();return
 case 'closePosition':{
    const r=S.account.rows.find(row=>row.key===v)
    await pick(v);resetTicket({side:r.qty>0?'Sell':'Buy',qty:Math.abs(r.qty),reduce:true});toast('Close ticket ready. Review the quantity and submit.');return
 }
 case 'edit':{
    const o=S.pending.find(o=>o.id===Number(v))
    if(o){await pick(o.key);resetTicket(o)}
    return
 }
 case 'protect':{
    let p=S.items[v],r=S.account.rows.find(row=>row.key===v)
    dialog('prefs',withLogo(p,'Linked exits · '+esc(p.sym)),`<p>${r.qty>0?'Sell':'Buy'} ${num(Math.abs(r.qty),10,0)} units at a profit target or stop. Filling one cancels the other. Cancelling either removes both.</p>
      <p>Last ${price(p.quote?.p,p)} · Tick ${num(p.tick,10,0)}</p>
      <label class="setting">Profit target<div class="input"><input id="profit" inputmode="decimal" placeholder="Limit price"></div></label>
      <label class="setting">Stop loss<div class="input"><input id="loss" inputmode="decimal" placeholder="Trigger price"></div></label>
      <p>These reduce-only orders use fresh quotes while Paperdesk is open. A triggered stop fills at the next available simulated price and can slip.</p>
      ${button('oco','Add linked exits','primary',v)}`);return
 }
 case 'oco':await api('protect',{key:v,limit:$('profit').value,stop:$('loss').value});closeDialog();toast('Linked exits added');dock='pending';break
 case 'settle':dialog('settle',withLogo(S.items[v],'Expired contract'),`<p>Enter the final settlement price or intrinsic value for ${esc(S.items[v].sym)}. This closes the entire paper position at your supplied value.</p><input id="settlement" inputmode="decimal" placeholder="Settlement price">${button('confirm','Record settlement','primary',v)}`);return
 case 'confirm':if(!$('settlement').value)throw new Error('Enter the price.');await api('settle',{key:v,price:$('settlement').value});closeDialog();break
 case 'cancel':await api('cancel',{id:+v});if(editing===+v)resetTicket();toast('Order cancelled');break
 case 'place':{
    if(busy)return
    // The submit cache and the actual disabled state must change together.
    // A rejected order may have no intervening quote to refresh this button.
    busy=true;estimate()
    try{
      const o=await api('place',{...fields,side,key:active,kind,tif,reduce,replace:editing})
      const success=['Filled','Open'].includes(o.status)
      toast(`#${o.id} ${o.status} · ${o.reason||o.sym+(o.price?' at '+nativePx(o.price,o):'')}`,!success,o)
      if(o.status==='Open')dock='pending'
      if(o.status==='Filled')dock='positions'
      if(success||editing)resetTicket()
    }finally{busy=false;estimate()}
    break
 }
 }
 await sync()
}
document.addEventListener('click',e=>{
 const b=e.target.closest('button[data-act]')
 if(e.target===$('shade'))closeDialog()
 if(b&&!b.disabled)act(b.dataset.act,b.dataset.val,b).catch(err=>toast(err.message,true))
})
document.addEventListener('keydown',e=>{
 if(!S)return
 if(e.key==='Escape'){if(modal)closeDialog();else{$('terminal').classList.remove('big');instrument();paint()}return}
 if(e.target.tagName==='TEXTAREA')return
 if(e.target.tagName==='INPUT'){
   if(e.key==='Enter'){
     if(modal==='finder')$('results').querySelector('button')?.click()
     if(modal==='feeds')e.target.closest('.connect')?.querySelector('button')?.click()
   }
   return
 }
 if(!modal&&(e.key==='/'||(e.metaKey&&e.key==='k'))){e.preventDefault();find()}
 if(!modal&&e.metaKey&&e.key===','){e.preventDefault();settings()}
})
$('settings').innerHTML=icon('settings-2',18)
$('search').innerHTML=icon('search',15)+'Search markets<span class="spacer"></span><kbd>/</kbd>'
$('add').innerHTML=icon('plus',18)
let lastFull=0,lastLatencyDraw=0
const samples=[]
function showLatency(force=false){
 const now=Date.now()
 if(!force&&now-lastLatencyDraw<500)return
 lastLatencyDraw=now
 while(samples.length&&(samples[0].time<now-60000||samples.length>240))samples.shift()
 const sorted=samples.map(s=>s.ms).sort((a,b)=>a-b)
 const at=p=>sorted[Math.ceil(sorted.length*p)-1]
 const message=sorted.length?'Median '+at(.5)+' ms · P95 '+at(.95)+' ms':'Waiting for terminal ticks'
 $('latency').textContent=sorted.length?'Local · '+at(.5)+' ms':''
 $('latency').title=message+' · Stream receipt to terminal update, before paint'
 if(modal!=='feeds'||!$('latencyStats'))return
 $('latencyStats').textContent=message
 const scale=Math.max(20,at(.95)||0)
 $('lagBars').innerHTML=samples.slice(-80).map(s=>`<i title="${s.ms} ms" style="height:${Math.max(5,Math.min(100,s.ms*100/scale))}%;background:${s.ms>50?gold:teal}"></i>`).join('')
}
function markPositions(){
 if(dock!=='positions')return
 $('dockrows').querySelectorAll('tbody tr').forEach((row,j)=>{
   const r=S.account.rows[j]
   if(!r||row.querySelector('[data-act="pick"]')?.dataset.val!==r.key)return
   row.cells[3].textContent=nativePx(r.price,r)
   row.cells[4].textContent=money(r.value)
   row.cells[5].innerHTML=pnl(r.pnl)
 })
}
function applyLive(d){
 if(!d.items||d.revision<S.revision)return
 S.now=d.now;S.revision=d.revision;S.connected=d.connected
 Object.assign(S.items,d.items)
 if(d.account){
   S.account=d.account
   if(tab!=='chain')summaryView()
 }
 if(tab!=='terminal')return
 updateWatch(d.items)
 if(d.account)markPositions()
 if(d.items[active]){
   updateQuote();estimate();paint()
 }
 const now=Date.now()
 for(const i of Object.values(d.items)){
   const q=i.quote
   if(q?.stream&&q.receivedMs&&now>=q.receivedMs&&(i.id===active||S.config.watch.includes(i.id)||S.account.rows.some(r=>r.key===i.id))){
     samples.push({time:now,ms:now-q.receivedMs})
   }
 }
 showLatency()
}
async function poll(){
 let delay=0
 try{
   if(!S)await sync()
   if(S){
     const start=Date.now(),seq=syncSeq,d=await api('live',{after:S.revision,view:S.view,tab})
     if(seq===syncSeq&&d.items){
       applyLive(d)
       const due=Date.now()-lastFull
       if(d.resync||due>=(tab==='activity'?2800:tab==='analytics'?1550:1000)||(tab==='portfolio'&&d.account))await sync()
       const frame=tab==='terminal'?16:tab==='chain'?155:220
       delay=Math.max(0,frame-(Date.now()-start))
     }else{
       if(seq===syncSeq&&Date.now()-lastFull>2500)await sync()
       delay=16
     }
   }
 }catch(e){
   if(!S)$('loading').innerHTML='<strong>Paperdesk</strong><span>'+esc(e.message)+'</span>'
   else toast(e.message,true)
   delay=1200
 }
 setTimeout(poll,delay)
}
poll()
