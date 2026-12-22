'use strict'
let chartMode='Value', chartRange='1H', groupBy='Symbol', exposureFilter='', riskTab='Overview', sortBy='Exposure'
let scenario={days:90,drift:0,vol:20,count:2000,target:10,limit:10,source:'Scenario',seed:1967}, simulationCache, hovering={}
const violet='#ab92ff',azure='#66a9ff',pink='#fa83b6'
const reportButton=(act,text,cl='',val='',title='')=>button('report-'+act,text,cl,val,title)
const segments=(act,labels,current)=>`<div class="segments">${items('report-'+act,labels.map(x=>[x,x]),current)}</div>`
const legend=(text,color)=>`<span class="legend"><i style="background:${color}"></i>${text}</span>`
const ribbon=entries=>`<div class="ribbon">${entries.map(([label,v,color,note])=>`<section class="pane" style="--tone:${color}"><small>${label}</small><b>${v}</b>${note?`<small>${note}</small>`:''}</section>`).join('')}</div>`
const plot=(id,desc,cls='')=>`<div class="plot ${cls}"><canvas id="${id}" aria-label="${esc(desc)}" role="img" tabindex="0"></canvas><div class="plotTip" id="${id}Tip" hidden></div></div>`
const sq=(n)=>n>=0?teal:red
const when=t=>stamp(t)+' IST'
const smallPct=v=>v==null?'—':num(100*v,Math.abs(v)<.0001&&v!==0?4:2)+'%'
const groupsOf=r=>groupBy==='Asset'?r.asset:r.key
function allocation(a){
 const map=new Map()
 for(const r of a.rows){
   const key=groupsOf(r)
   if(!map.has(key))map.set(key,{key,r,value:0})
   map.get(key).value+=Math.abs(r.value)
 }
 let pos=0
 const slices=[...map.values()].sort((a,b)=>b.value-a.value).map((x,j)=>{
   const start=pos,fraction=a.gross?x.value/a.gross:0
   pos+=fraction*100
   return {...x,start,end:pos,fraction,color:colors[j%colors.length]}
 })
 if(!map.has(exposureFilter))exposureFilter=''
 const ring=slices.length?`conic-gradient(${slices.map(z=>z.color+' '+z.start+'% '+z.end+'%').join(',')})`:'#29313b'
 return `<section class="pane allocationCard"><div class="bar"><h2>Exposure</h2>${segments('group',['Asset','Symbol'],groupBy)}</div>
 <div class="allocation"><div class="ring" style="background:${ring}"><div>${a.nav>0?num(a.gross/a.nav)+'×':'—'}<small>Gross leverage</small></div></div>
 <div id="exposures">${slices.map(z=>reportButton('filter',legend(groupBy==='Symbol'?withLogo(z.r,esc(z.r.sym)):esc(z.key),z.color)+'<b>'+pct(z.fraction)+'</b>','exposure'+(z.key===exposureFilter?' on':''),z.key,money(z.value)+' · Filter positions')).join('')||'<small>No open exposure</small>'}</div></div>
 <div class="cardFoot">${pair('Gross',money(a.gross))}${pair('Net',money(a.net))}</div></section>`
}
function chartSeries(){
 const last=S.curve.at(-1)[0],cutoff=last-({'1H':1/24,'1D':1,'1W':7,'1M':30}[chartRange]||1e6)*86400
 const data=chartMode==='Drawdown'?S.stats.draw:S.curve
 const rows=data.filter(r=>r[0]>=cutoff)
 if(rows.length<2&&data.length>1)rows.unshift(data.at(-2))
 if(chartMode==='Return'){
   const base=rows[0][1],bench=rows[0][2]
   return rows.map(([t,v,b])=>[t,base>0?v/base-1:null,b&&bench?b/bench-1:null])
 }
 return rows.map(([t,v])=>[t,chartMode==='P&L'?v-S.config.capital:v])
}
function portfolioView(subtitle){
 const a=S.account,s=S.config,m=S.stats,alloc=allocation(a)
 const rows=a.rows.filter(r=>!exposureFilter||groupsOf(r)===exposureFilter)
 rows.sort((x,y)=>sortBy==='P&L'?y.pnl-x.pnl:Math.abs(y.value)-Math.abs(x.value))
 const quoted=a.rows.filter(r=>!r.manual)
 const fresh=quoted.filter(r=>freshness(S.items[r.key]).live).length
 const list=rows.slice().sort((a,b)=>Math.abs(b.pnl)-Math.abs(a.pnl)).slice(0,6)
 const max=Math.max(.01,...list.map(r=>Math.abs(r.pnl)))
 const gain=a.pnl/s.capital
 const status=quoted.length?`<small class="${fresh===quoted.length?'up':'amberText'}">${fresh}/${quoted.length} fresh${fresh===quoted.length?'':' · Last known marks included'}</small>`:''
 return pageHead('Portfolio',subtitle,`<div class="reportActions">${button('manual-add',icon('plus')+' Add holding','primary addHolding')}${journalBtn()}${reportButton('model',icon('activity',15)+' Monte Carlo','secondary')}${exportBtn('marks')}</div>`)+derivativeRisk()+
 `<div class="portfolioGrid"><section class="pane trend"><div class="bar">${segments('mode',['Value','P&L','Return','Drawdown'],chartMode)}${segments('range',['1H','1D','1W','1M','All'],chartRange)}</div>
 <div class="trendHead">${legend('Account',chartMode==='Drawdown'?red:teal)}${chartMode==='Return'?legend('Nifty 50 · when available',gold):''}<span class="spacer"></span>${chartMode==='Drawdown'?'<span class="down">Max '+smallPct(m.markDD)+' · All time</span>':pnl(a.pnl)+'<span class="'+sign(gain)+'">'+pct(gain,true)+' all time</span>'}</div>
 ${plot('curve','Account '+chartMode+' over '+chartRange)}</section>${alloc}</div>`+
 ribbon([['Realized after fees',money(a.realized,true),sq(a.realized)],['Fees paid',money(s.fees),gold],['Capital used',pct(a.nav>0?a.used/a.nav:null),azure],['High-water mark',money(m.highWater),violet],['Max drawdown',smallPct(m.markDD),red]])+
 `<section class="pane"><div class="bar"><h2>Positions ${rows.length}</h2>${exposureFilter?reportButton('filter','Clear filter ×','text'):''}${status}${segments('sort',['Exposure','P&L'],sortBy)}</div><div class="scroll">${records('positions',true,rows)}</div></section>${manualPanel()}
 <div class="portfolioGrid below"><section class="pane"><div class="bar"><h2>Open P&L contribution</h2><small>Largest absolute moves</small></div><div class="contributions">${list.map(r=>`<div>${link(r)}<span class="contribBar"><i style="background:${sq(r.pnl)};width:${Math.abs(r.pnl)/max*49}%;${r.pnl<0?'right':'left'}:50%"></i></span>${pnl(r.pnl)}</div>`).join('')||'<p>Open a paper position to track its contribution.</p>'}</div></section>
 <section class="pane"><div class="bar"><h2>Closed trades</h2>${button('nav','View activity '+icon('arrow-up-right',14),'text','activity')}</div><div class="closedBars"><div><i style="width:${100*m.wins/(m.closed||1)}%;background:${teal}"></i><i style="width:${100*m.losses/(m.closed||1)}%;background:${red}"></i></div>
 ${pair(legend('Wins',teal),m.wins)}${pair(legend('Losses',red),m.losses)}${pair('Breakeven',m.closed-m.wins-m.losses)}${pair('Win rate',pct(m.winRate))}</div></section></div>`
}
function simulate(cfg,history,count=cfg.count||2000){
 const bootstrap=cfg.source!=='Scenario'
 if(bootstrap&&history.length<20)return null
 let seed=cfg.seed>>>0
 function random(){
   seed=(Math.imul(seed,1664525)+1013904223)>>>0
   return (seed+.5)/4294967296
 }
 const normal=()=>Math.sqrt(-2*Math.log(random()))*Math.cos(2*Math.PI*random())
 const mu=Math.log1p(cfg.drift/100)/365,sd=cfg.vol/100/Math.sqrt(365)
 const paths=new Float64Array(count).fill(1),peaks=paths.slice(),draws=new Float64Array(count)
 const bands=[[0,1,1,1,1,1]]
 const samples=Array.from({length:Math.min(count,60)},()=>[[0,1]])
 const target=1+(cfg.target??10)/100,limit=(cfg.limit??10)/100
 const chances=[[0,0,0,0,0]]
 const quantile=(samples,p)=>samples[Math.floor((samples.length-1)*p)]
 const stride=Math.ceil(cfg.days/70)
 for(let day=1;day<=cfg.days;day++){
   for(let j=0;j<count;j++){
     const next=bootstrap?1+history[Math.floor(random()*history.length)]:Math.exp(mu+sd*normal())
     paths[j]=Math.max(0,paths[j]*next)
     peaks[j]=Math.max(peaks[j],paths[j])
     draws[j]=Math.min(draws[j],paths[j]/peaks[j]-1)
   }
   if(day%stride===0||day===cfg.days||[7,30,60,90,180].includes(day)){
     const vals=paths.slice().sort()
     bands.push([day,...[.05,.25,.5,.75,.95].map(p=>quantile(vals,p))])
     samples.forEach((row,i)=>row.push([day,paths[i]]))
     let goal=0,hit=0,loss=0,breach=0
     for(let j=0;j<count;j++){
       goal+=paths[j]>=target
       hit+=peaks[j]>=target
       loss+=paths[j]<1
       breach+=draws[j]<=-limit+1e-12
     }
     chances.push([day,goal/count,hit/count,loss/count,breach/count])
   }
 }
 const pairs=Array.from(paths,(v,j)=>[v-1,draws[j]])
 paths.sort();draws.sort()
 const tail=paths.slice(0,Math.ceil(.05*count))
 return {bands,count,paths,draws,pairs,samples,chances,goal:chances.at(-1)[1],hit:chances.at(-1)[2],
   mean:paths.reduce((a,b)=>a+b,0)/count,loss:paths.filter(v=>v<1).length/count,
   var95:1-quantile(paths,.05),es95:1-tail.reduce((a,b)=>a+b,0)/tail.length,
   dd:quantile(draws,.5),dd95:quantile(draws,.05),threshold:chances.at(-1)[4]}
}
function simulation(){
 const sample=scenario.source==='Holdings'?(S.risk?.returns||[]).map(x=>x*S.risk.gross/S.account.nav):S.stats.completed
 const key=JSON.stringify([scenario,scenario.source!=='Scenario'?sample.map(v=>Math.round(v*1e6)):null,S.risk?.keys])
 if(key!==simulationCache?.key)simulationCache={key,result:simulate(scenario,sample)}
 return simulationCache.result
}
function scenarios(detail){
 const nav=S.account.nav,mc=simulation(),cfg=scenario
 const history=cfg.source!=='Scenario',held=cfg.source==='Holdings'
 const base=held?((S.risk?.observations||0)+' matched returns · current exposure / NAV'):history?S.stats.completed.length+' completed daily returns':num(cfg.drift,1,0)+'% median growth · '+num(cfg.vol,1,0)+'% volatility per year'
 const description=`${num(cfg.count,0)} paths · ${cfg.days} ${held?'steps':'days'} · ${base}`
 const title=`<div class="bar"><h2>Monte Carlo</h2>${detail?segments('days',held?['30','90','180','365']:['30D','90D','180D','365D'],cfg.days+(held?'':'D')):reportButton('model','Explore '+icon('arrow-up-right',14),'text')}</div>`
 if(held&&!mc)return `<div class="modelControls">${segments('source',['Scenario','History','Holdings'],cfg.source)}</div><section class="pane riskNotice"><h2>Holdings simulation</h2><p>${esc(S.risk?.note||'Preparing daily history…')}</p>${reportButton('risk','Inspect data coverage','secondary','Risk lab')}</section>`
 if(!mc||nav<=0)return `<section class="pane">${title}<p class="notice">${nav<=0?'A positive portfolio value is required.':'History needs 20 completed daily returns.'} ${reportButton('assumptions','Assumptions','secondary')}</p></section>`
 const [end,low,,mid,,high]=mc.bands.at(-1)
 const chart=`<section class="pane forecast">${title}<div class="trendHead">${legend('Median',violet)}${legend('25–75%',azure)}${legend('5–95%','#515780')}<span class="spacer"></span>${history?'Resampled':'Hypothetical'} · ${end}${held?' steps':'D'}</div>
 ${plot('fan','Simulated portfolio values, 5th to 95th percentiles',detail?'large':'')}
 <div class="cardFoot">${pair('P5',money(low*nav))}${pair('Median',money(mid*nav))}${pair('P95',money(high*nav))}</div>
 <p class="caption">${description}</p></section>`
 if(!detail)return chart
 return experimentView(mc,nav,description)
}

function overview(m){
 const low=m.troughAt?when(m.troughAt):'No decline yet'
 const recovered=m.recoveredAt?when(m.recoveredAt):m.troughAt?'Underwater':'—'
 return ribbon([['Max drawdown',smallPct(m.markDD),red],['Current drawdown',smallPct(m.currentDD),pink],['Ann. volatility',pct(m.vol),azure],['Sharpe',num(m.sharpe),teal],['95% daily VaR',pct(m.var95),gold]])+
 `<div class="riskGrid"><section class="pane drawPanel"><div class="bar"><h2>Drawdown</h2><small>${m.daily} daily returns · ${m.paired} benchmark pairs</small></div>
 <div class="trendHead">${legend('Below the previous high',red)}<span class="spacer"></span>Worst drop ${money(m.worstLoss)}</div>
 ${plot('draw','Observed peak-to-trough drawdown')}
 <div class="cardFoot">${pair('Peak',m.peakAt?when(m.peakAt):'—')}${pair('Trough',low)}${pair('Recovery',recovered)}</div>
 <p class="caption">Maximum drawdown uses recorded intraday values.</p></section>${scenarios(false)}</div>`
}
function reportAction(action,v){
 switch(action){
 case 'mode':chartMode=v;delete hovering.curve;break
 case 'range':chartRange=v;delete hovering.curve;break
 case 'group':groupBy=v;exposureFilter='';break
 case 'sort':sortBy=v;break
 case 'filter':exposureFilter=exposureFilter===v?'':v;break
 case 'model':riskTab='Monte Carlo';tab='analytics';$('page').scrollTop=0;return sync()
 case 'risk':riskTab=v;$('page').scrollTop=0;return sync()
 case 'scope':riskScope=v;return sync()
 case 'retry':return api('riskRefresh').then(()=>sync())
 case 'days':scenario.days=parseInt(v,10);break
 case 'source':
   if(v==='History'&&S.stats.completed.length<20)throw new Error('History needs 20 completed daily returns. You have '+S.stats.completed.length+'.')
   scenario.source=v;if(v==='Holdings')riskScope='Positions';return sync()
 case 'rerun':scenario.seed++;break
 case 'assumptions':
   dialog('prefs','Monte Carlo assumptions',`<p>Set a hypothetical annual growth rate and volatility. Saving these inputs switches to Scenario mode.</p>
   <label class="setting">Annual median return (%)<div class="input"><input id="simDrift" type="number" step="0.5" min="-95" max="200" value="${scenario.drift}"></div></label>
   <label class="setting">Annual volatility (%)<div class="input"><input id="simVol" type="number" step="0.5" min="0" max="200" value="${scenario.vol}"></div></label>
   <p>History mode is available with 20 completed daily returns. ${S.stats.completed.length} available.</p>${reportButton('apply','Run scenario','primary')}`)
   return
 case 'apply':{
   const drift=$('simDrift').valueAsNumber,vol=$('simVol').valueAsNumber
   if(!(drift>=-95&&drift<=200&&vol>=0&&vol<=200))throw new Error('Enter a return from −95 to 200 and volatility from 0 to 200.')
   scenario={...scenario,drift,vol,source:'Scenario'}
   closeDialog();break
 }
 }
 pageView()
}
function historyPlots(m){
 const rows=m.returns.slice(-91)
 const max=Math.max(.00001,...rows.map(r=>Math.abs(r[1])))
 return `<div class="riskGrid below"><section class="pane"><div class="bar"><h2>Daily returns</h2><small>Up to 91 observed returns · IST</small></div>
 <div class="heat">${rows.map(([t,v])=>`<span title="${stamp(t,'date')} · ${smallPct(v)}" style="background:${sq(v)};opacity:${.24+.76*Math.abs(v)/max}">${new Date((t+19800)*1000).getUTCDate()}</span>`).join('')||'<p>Daily returns appear after consecutive days of marks.</p>'}</div>
 <div class="trendHead">${legend('Gain',teal)}${legend('Loss',red)}<span class="spacer"></span>${rows.length?stamp(rows[0][0],'date')+' – '+stamp(rows.at(-1)[0],'date'):''}</div></section>
 <section class="pane"><div class="bar"><h2>Return distribution</h2><small>${m.returns.length} observations</small></div>${m.returns.length>=2?plot('dailyHist','Distribution of daily returns','short'):'<p class="notice">At least two daily returns are needed.</p>'}</section></div>`
}
function chartTooltip(canvas,id,tip){
 const info=$(id+'Tip')
 canvas.onmousemove=e=>{hovering[id]=e.offsetX;tip(e.offsetX)}
 canvas.onmouseleave=()=>{delete hovering[id];info.hidden=true;tip(null)}
 canvas.onkeydown=e=>{
   if(!['ArrowRight','ArrowLeft'].includes(e.key))return
   e.preventDefault()
   const x=Math.min(canvas.clientWidth,Math.max(0,(hovering[id]??0)+(e.key==='ArrowRight'?8:-8)))
   hovering[id]=x;tip(x)
 }
 tip(hovering[id]??null)
}
function tooltip(id,x,w,html){
 const el=$(id+'Tip')
 el.innerHTML=html
 el.style.left=(x>w*.55?Math.max(0,x-171):x+8)+'px'
 el.hidden=false
}
function reportLine(id,rows,kind){
 const canvas=$(id)
 const [c,w,h]=surface(canvas)
 if(!c||!rows.length)return
 const fan=kind==='fan',dd=kind==='Drawdown',comparison=kind==='Return'
 const fmt=dd||comparison?smallPct:money
 const values=rows.flatMap(r=>r.slice(1)).filter(Number.isFinite)
 if(!values.length)return
 const low=Math.min(...values),high=Math.max(...values),pad=(high-low)*.1||(dd||comparison?.001:Math.max(.01,Math.abs(high)*.00005))
 const min=low-pad,max=high+pad
 const right=w-(dd||comparison?81:116),left=16,bottom=h-27,top=14,start=rows[0][0],end=rows.at(-1)[0]
 const X=t=>left+(t-start)/(end-start||1)*(right-left),Y=v=>top+(max-v)/(max-min)*(bottom-top)
 const timeLabel=t=>fan?(scenario.source==='Holdings'?'Step ':'Day ')+t:stamp(t,end-start>86400?'date':'hm')
 const col=dd?red:fan?violet:teal
 function plotLine(index,color,base){
   let pts=[]
   for(const r of rows){
     if(Number.isFinite(r[index]))pts.push([X(r[0]),Y(r[index])])
     else {path(c,pts,color,base);pts=[]}
   }
   path(c,pts,color,base)
 }
 function band(a,b,color){
   c.beginPath()
   for(const r of rows)c.lineTo(X(r[0]),Y(r[a]))
   for(let i=rows.length-1;i>=0;i--)c.lineTo(X(rows[i][0]),Y(rows[i][b]))
   c.closePath();c.fillStyle=color;c.fill()
 }
 function dot(x,y,color,r=3.5){
   c.beginPath();c.fillStyle=color;c.arc(x,y,r,0,2*Math.PI);c.fill()
 }
 chartTooltip(canvas,id,x=>{
   c.clearRect(0,0,w,h)
   c.textAlign='left'
   for(let j=0;j<=4;j++){
     const v=min+(max-min)*j/4
     line(c,left,Y(v),right,Y(v),grid)
     c.fillStyle=muted;c.fillText(fmt(v),right+8,Y(v),w-right-12)
   }
   const times=Math.max(1,Math.floor((right-left)/105))
   for(let j=0;j<=times;j++){
     const t=start+(end-start)*j/times
     c.fillStyle=muted;c.textAlign=j===0?'left':j===times?'right':'center'
     c.fillText(timeLabel(Math.round(t)),X(t),h-10)
     if(!j&&start===end)break
   }
   if(fan){
     band(1,5,'#9564ff2a');band(2,4,'#66a9ff42')
     if(riskTab==='Monte Carlo'){
       const goal=rows[0][1]*(1+scenario.target/100)
       if(goal<max){
         c.setLineDash([4,4]);line(c,left,Y(goal),right,Y(goal),teal+'a0');c.setLineDash([])
         c.textAlign='left';c.fillStyle=teal;c.fillText('Goal',left+4,Y(goal)-8)
       }
       if(pathMode==='Paths'){
         c.save();c.beginPath();c.rect(left,top,right-left,bottom-top);c.clip()
         for(const pts of simulation().samples)path(c,pts.map(([day,v])=>[X(day),Y(v*rows[0][1])]),pts.at(-1)[1]>=1?teal+'49':red+'49')
         c.restore()
       }
     }
   }
   if(comparison)plotLine(2,gold)
   const axis=fan?rows[0][1]:0
   if(min<=axis&&max>=axis){
     c.setLineDash([3,4]);line(c,left,Y(axis),right,Y(axis),'#8392ac85');c.setLineDash([])
   }
   const idx=fan?3:1
   plotLine(idx,col,fan?null:dd?Y(0):bottom)
   if(dd){
     const trough=rows.find(r=>r[1]===low)
     if(trough)dot(X(trough[0]),Y(low),gold,4)
   }
   if(x==null){dot(X(end),Y(rows.at(-1)[idx]),col);return}
   const row=rows.reduce((a,b)=>Math.abs(X(a[0])-x)<=Math.abs(X(b[0])-x)?a:b)
   const cx=X(row[0])
   line(c,cx,top,cx,bottom,'#94a1b2aa');dot(cx,Y(row[idx]),col,4)
   const info=fan?pair('P95',money(row[5]))+pair('Median',money(row[3]))+pair('P5',money(row[1])):pair(kind,fmt(row[1]))+(comparison?pair('Nifty 50',fmt(row[2])):'')
   tooltip(id,cx,w,(fan?timeLabel(row[0]):when(row[0]))+info)
 })
}
function histogram(id,values){
 const canvas=$(id),[c,w,h]=surface(canvas)
 if(!c||!values.length)return
 const n=Math.min(26,Math.max(5,Math.ceil(Math.sqrt(values.length)))),lo=Math.min(...values),hi=Math.max(...values)
 const min=lo===hi?lo-.01:lo,step=((hi-lo)||.02)/n,counts=Array(n).fill(0)
 for(const v of values)counts[Math.min(n-1,Math.floor((v-min)/step))]++
 const max=Math.max(...counts),dx=(w-36)/n,base=h-30
 chartTooltip(canvas,id,x=>{
   c.clearRect(0,0,w,h)
   for(let j=0;j<4;j++)line(c,18,base-j*(base-22)/3,w-18,base-j*(base-22)/3,grid)
   const idx=x==null?-1:Math.max(0,Math.min(n-1,Math.floor((x-18)/dx)))
   counts.forEach((v,j)=>{
     c.fillStyle=j===idx?'#f6f8ff':sq(min+step*(j+.5))
     c.fillRect(18+j*dx,base,dx-2,-(base-22)*v/max)
   })
   c.textAlign='left';c.fillStyle=muted;c.fillText(smallPct(min),18,h-12)
   c.textAlign='right';c.fillText(smallPct(min+n*step),w-18,h-12)
   if(idx>=0)tooltip(id,18+idx*dx,w,smallPct(min+idx*step)+' – '+smallPct(min+(idx+1)*step)+pair('Count',counts[idx])+pair('Frequency',pct(counts[idx]/values.length)))
 })
}
function drawReport(){
 if(tab==='chain')payChart()
 if(tab==='portfolio'&&S.curve)reportLine('curve',chartSeries(),chartMode)
 if(tab!=='analytics'||!S.stats)return
 if(riskTab==='Overview'){
   reportLine('draw',S.stats.draw,'Drawdown')
   if(S.stats.returns.length>=2)histogram('dailyHist',S.stats.returns.map(r=>r[1]))
 }
 if(['Overview','Monte Carlo'].includes(riskTab)&&S.account.nav>0){
   const mc=simulation()
   if(!mc)return
   if(riskTab==='Monte Carlo')return drawExperiment(mc)
   reportLine('fan',mc.bands.map(([t,...v])=>[t,...v.map(x=>x*S.account.nav)]),'fan')

 }
}

let riskScope='Positions'
function buckets(rows,by){
 const map=Object.create(null)
 for(const r of rows){
   const group=by(r)
   map[group]=(map[group]||0)+Math.abs(r.value)
 }
 const total=Object.values(map).reduce((a,b)=>a+b,0)
 return Object.entries(map).sort((a,b)=>b[1]-a[1]).map(([k,v],i)=>
   `<div class="bucket">${legend(esc(k),colors[i%colors.length])}<div><i style="width:${(total?v/total:0)*100}%;background:${colors[i%colors.length]}"></i></div><b>${pct(total?v/total:0)}</b></div>`).join('')||'<small>No positions</small>'
}
function riskLab(){
 const r=S.risk||{},a=S.account,watch=riskScope==='Watchlist'
 const rows=watch?S.config.watch.map(k=>S.items[k]).filter(Boolean).map(i=>({...i,value:1,qty:1})):a.rows
 const instrument=k=>S.items[k]?withLogo(S.items[k],esc(S.items[k].sym)):esc(k)
 const explain=watch?'Equal-weight long example · '+esc(currentList().name):'Signed positions · Gross weights'
 const bucketsView=`<div class="modelControls">${segments('scope',['Positions','Watchlist'],riskScope)}<small>${explain}</small><span class="spacer"></span>${reportButton('retry',icon('rotate-cw',14)+' Retry history','secondary')}</div>
 <div class="classGrid">${[['Asset class',i=>i.asset],['Quote currency',i=>i.ccy],['Direction',i=>i.qty>0?'Long':'Short'],['Instrument',i=>i.form||S.items[i.key]?.form||'Other']].map(([title,f])=>`<section class="pane"><h2>${title}</h2>${buckets(rows,f)}</section>`).join('')}</div>`
 const scopeNote=!watch&&a.rows.some(x=>x.manual)?'<p class="caption">Allocation includes manual holdings. Market history, risk budgets and correlation use exchange and feed instruments only. Fixed deposits are held flat in price shocks.</p>':''
 const stress=!watch&&a.rows.length?`<section class="pane below"><div class="bar"><h2>Mark and currency shocks</h2><small>Immediate INR P&L · Current positions</small></div>${table(['All marks','USD/INR −5%','Unchanged FX','USD/INR +5%'],[-.1,-.05,0,.05,.1].map(d=>[pct(d,true),...[-.05,0,.05].map(fx=>pnl(rows.reduce((s,x)=>s+(x.ex==='FD'?0:x.value)*((1+d)*(x.ccy==='USD'?1+fx:1)-1),0)))]),[])}</section><p class="caption">Shocks apply to contract marks, including option premiums. They do not reprice options from an underlying move or estimate margin calls.</p>`:''
 if(!r.keys)return bucketsView+scopeNote+`<section class="pane riskNotice"><h2>Portfolio models</h2><p>${esc(r.note||'Preparing history…')}</p>
 ${Object.entries(r.problems||{}).map(([k,v])=>pair(instrument(k),esc(v))).join('')}
 ${(r.missing||[]).map(k=>instrument(k)).join(' ')}
 ${!rows.length&&!watch?reportButton('scope','Analyze watchlist instead','secondary','Watchlist'):''}
 </section>`+stress
 const scale=v=>watch?pct(v):money(v*r.gross)
 const cell=(v,color)=>`<span class="riskWeight" style="--tone:${color};--weight:${Math.min(100,Math.abs(v)*100)}%">${pct(v)}</span>`
 const compare=r.keys.map((k,j)=>[instrument(k),legend('Group '+r.clusters[j],colors[(r.clusters[j]-1)%colors.length]),`<span class="${sign(r.momentum[j])}">${pct(r.momentum[j],true)}</span>`,pct(r.sd[j]),cell(r.weight[j],azure),cell(r.contribution[j],sq(r.contribution[j])),cell(r.parity[j],violet),cell(r.minVar[j],gold)])
 const grid=r.keys.map((k,j)=>[instrument(k),...r.corr[j].map((v,i)=>`<span class="correlation" title="${esc(k)} × ${esc(r.keys[i])}" style="background:${v>=0?'rgba(69,167,238,':'rgba(248,115,137,'}${.06+.42*Math.abs(v)})">${num(v)}</span>`)])
 return bucketsView+scopeNote+
 ribbon([['Historical VaR · 95%',scale(r.historical),pink],['Expected shortfall',scale(r.shortfall),red],['Normal VaR · 95%',scale(r.normal),gold],['Volatility',pct(r.vol),azure],['Diversification ratio',num(r.diversification)+'×',teal]])+
 `<section class="pane"><div class="bar"><h2>Risk budgets</h2><small>${r.observations} matched intervals · ${r.start} to ${r.end}</small></div><div class="scroll">${table(['Instrument','Cluster','20-period return','Volatility','Gross weight','Risk contribution','Risk parity','Min. variance'],compare,[])}</div>
 <div class="cardFoot">${pair('Current volatility',pct(r.vol))}${pair('EWMA volatility',pct(r.ewma))}${pair('Risk parity volatility',pct(r.rpVol))}${pair('Minimum variance volatility',pct(r.mvVol))}</div></section>
 <section class="pane below"><div class="bar"><h2>Return correlation</h2><small>Blue · Positive &nbsp; Pink · Negative</small></div><div class="scroll">${table(['Instrument',...r.keys.map(k=>instrument(k))],grid,[])}</div></section>
 <p class="method">Results use up to 126 intervals between common completed closes, excluding gaps over five days. Dates can span different market hours. Volatility and tail losses are per interval. Prices are in quote currency with FX held fixed. Each cluster has pairwise return correlations of at least 0.65 using complete linkage. EWMA volatility puts 6% weight on the latest squared return. Variance models use 15% shrinkage toward the diagonal. Risk contributions include hedges and may be negative. Risk parity and minimum variance preserve each position’s direction, normalized to 100% gross. Model allocations are illustrative and exclude trading costs, liquidity and margin constraints.</p>`+stress
}
