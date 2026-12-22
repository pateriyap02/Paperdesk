'use strict'
let pathMode='Bands',histMode='Return',benchmarkRun=null,adjustingModel=false
const mcBtn=(k,label,val='',cl='secondary')=>button('mc-'+k,label,cl,val)
const mcTabs=(key,values,v)=>`<div class="segments">${items('mc-'+key,values.map(x=>[String(x),x]),String(v))}</div>`
const pctPoints=x=>num(x*100,1)+' pp'
function experimentAction(action,v){
 switch(action){
 case 'paths':pathMode=v;break
 case 'hist':histMode=v;break
 case 'count':scenario.count=Number(v);break
 case 'pin':benchmarkRun=summaryRun(simulation());break
 case 'unpin':benchmarkRun=null;break
 case 'preset':{
   const [drift,vol]=v.split(',').map(Number)
   scenario={...scenario,source:'Scenario',drift,vol}
   break
 }
 case 'reset':scenario={days:90,drift:0,vol:20,count:2000,target:10,limit:10,source:'Scenario',seed:1967};pathMode='Bands';histMode='Return';break
 case 'focus':scenario.days=Number(v);break
 }
 pageView()
}
function summaryRun(mc){
 return {cfg:{...scenario},median:mc.bands.at(-1)[3]-1,loss:mc.loss,goal:mc.goal,tail:mc.es95,dd:mc.dd}
}
function comparisons(mc){
 if(!benchmarkRun)return ''
 function row(title,r){
   const c=r.cfg
   const which=c.source==='Scenario'?c.drift+'% / '+c.vol+'%':c.source
   return [title,which,c.days+(c.source==='Holdings'?' steps':' days'),pct(r.median,true),pct(r.loss),pct(r.goal)+' at +'+c.target+'%',pct(r.tail),pct(r.dd)]
 }
 const now=summaryRun(mc),prev=benchmarkRun
 return `<section class="pane below"><div class="bar"><h2>Compare runs</h2><small>Growth / volatility · Changes in percentage points</small>${mcBtn('unpin','Clear comparison','','text')}</div><div class="scroll">${table(['Run','Model','Horizon','Median return','Loss chance','Goal chance','Tail loss','Median drawdown'],[
 row('Pinned',prev),row('Current',now),['Change','—','—',pctPoints(now.median-prev.median),pctPoints(now.loss-prev.loss),now.cfg.target===prev.cfg.target?pctPoints(now.goal-prev.goal):'—',pctPoints(now.tail-prev.tail),pctPoints(now.dd-prev.dd)]
 ],[])}</div></section>`
}
function slider(key,title,min,max){
 const v=scenario[key]
 return `<label class="simSlider"><span>${title}<b>${v}%</b></span><input type="range" data-param="${key}" aria-label="${title}" min="${Math.min(min,v)}" max="${Math.max(max,v)}" step="0.5" value="${v}"></label>`
}
function oddsRow(label,value,color){
 return `<div class="oddsRow"><span>${label}</span><div><i style="width:${value*100}%;background:${color}"></i></div><b>${pct(value)}</b></div>`
}
function experimentView(mc,nav,description){
 const cfg=scenario,held=cfg.source==='Holdings',custom=cfg.source==='Scenario'
 const days=held?'steps':'days',unitName=held?'Step':'Day'
 const [end,low,,mid,,high]=mc.bands.at(-1)
 const q=`${cfg.days} ${days}`
 const number=v=>num(Math.round(mc.count*v),0)
 const explanation=held?'A step samples one matched historical interval across market-priced positions, with fixed signed exposure relative to NAV and constant FX. Intervals can span several days. Manual assets stay at their current value in this model.':custom?'Scenario uses independent daily log-normal growth on a 365-day year. The default inputs illustrate the model.':'History samples completed daily account returns independently with replacement.'
 const checkpoints=[...new Set([7,30,60,90,180,cfg.days])].filter(d=>d<=cfg.days).sort((a,b)=>a-b)
 return `<div class="modelControls">${segments('source',['Scenario','History','Holdings'],cfg.source)}<small>${num(mc.count,0)} paths · ${money(nav)} start</small><span class="spacer"></span>
 ${mcBtn('pin',icon('plus',14)+(benchmarkRun?'Update pin':'Pin run'))}${reportButton('assumptions',icon('sliders-horizontal',14)+' Inputs','secondary')}${reportButton('rerun',icon('rotate-cw',14)+' Rerun','secondary')}${mcBtn('reset','Reset','','text')}</div>
 <section class="pane simSettings">${custom?slider('drift','Annual median return',-40,60)+slider('vol','Annual volatility',0,100):`<small>${held?'Resampling current positions':'Resampling your ledger'}<br>${held?S.risk.observations:S.stats.completed.length} return observations</small>`}
 ${slider('target','Return goal',.5,60)}${slider('limit','Drawdown alert',.5,50)}
 <div class="simCount"><small>Simulated paths</small>${mcTabs('count',[500,2000,5000],cfg.count)}</div></section>`+
 ribbon([['Probability of loss',pct(mc.loss),pink],['95% VaR',money(mc.var95*nav),gold],['Expected shortfall',money(mc.es95*nav),red],['Median max drawdown',pct(mc.dd),violet],['Drawdown ≥ '+cfg.limit+'%',pct(mc.threshold),azure]])+
 `<div class="portfolioGrid"><section class="pane forecast"><div class="bar"><h2>Portfolio paths</h2>${mcTabs('paths',['Bands','Paths'],pathMode)}
 ${segments('days',held?['30','90','180','365']:['30D','90D','180D','365D'],cfg.days+(held?'':'D'))}</div>
 <div class="trendHead">${legend('Median',violet)}${legend('25–75%',azure)}${legend('5–95%','#7063a5')}<span class="spacer"></span>${pathMode==='Paths'?'60 sample paths':'Hypothetical · '+q}</div>
 ${plot('fan','Portfolio projection and percentile bands','large')}
 <div class="cardFoot">${pair('5th percentile',money(low*nav))}${pair('Median',money(mid*nav))}${pair('Mean',money(mc.mean*nav))}${pair('95th percentile',money(high*nav))}</div>
 <p class="caption">${description}${pathMode==='Paths'?' · Lines clipped at chart edges':''}</p></section>
 <section class="pane"><div class="bar"><h2>Outcome distribution</h2>${mcTabs('hist',['Return','Drawdown'],histMode)}</div>
 ${plot('distribution','Simulated '+histMode+' distribution','large')}<div class="cardFoot">${pair('Worst 5% drawdown cutoff',pct(mc.dd95))}${pair('Median return',pct(mid-1,true))}</div></section></div>
 <section class="pane simText below"><b>Reading this run</b><p>Of ${num(mc.count,0)} paths, ${number(mc.hit)} reached your ${cfg.target}% goal at least once and ${number(mc.goal)} finished at or above it. ${number(mc.loss)} ended below the starting value. In the worst 5% of endings, the average ${mc.es95>=0?'loss':'gain'} was ${money(Math.abs(mc.es95)*nav)}. ${number(mc.threshold)} paths fell at least ${cfg.limit}% from a previous high.</p></section>
 ${comparisons(mc)}
 <div class="riskGrid below"><section class="pane"><div class="bar"><h2>Goal and downside</h2><small>${q} · ${money(nav*(1+cfg.target/100))} goal</small></div>
 <div class="oddsRows">${oddsRow('Touch goal',mc.hit,teal)}${oddsRow('Finish at goal or above',mc.goal,azure)}${oddsRow('Finish below start',mc.loss,red)}${oddsRow('Hit drawdown alert',mc.threshold,pink)}</div>
 ${plot('probability','Chance of reaching target, finishing ahead of target and breaching drawdown','short')}</section>
 <section class="pane"><div class="bar"><h2>Return vs. worst drawdown</h2><small>Each dot is one path</small></div>
 <div class="trendHead">${legend('Goal met',teal)}${legend('Below goal',azure)}${legend('Loss',red)}</div>${plot('scatter','Joint distribution of final return and drawdown','large')}</section></div>
 <section class="pane below"><div class="bar"><h2>Along the way</h2><small>Select a horizon to focus the simulation</small></div><div class="scroll">
 ${table([unitName,'P5','Median value','P95','Finish at goal','Loss chance','Drawdown alert'],checkpoints.map(d=>{
   const i=mc.bands.findIndex(r=>r[0]===d),r=mc.bands[i],odds=mc.chances[i]
   return [mcBtn('focus',unitName+' '+d,d,'text'),money(nav*r[1]),money(nav*r[3]),money(nav*r[5]),pct(odds[1]),pct(odds[3]),pct(odds[4])]
 }),[])}</div></section>
 ${custom?sensitivity():''}
 <p class="method">${explanation} Outcomes are hypothetical. Bands are pointwise percentiles. VaR is the loss at the fifth percentile of ending values. Expected shortfall averages the worst 5%. Drawdown is the largest decline from a running peak. The model floors value at zero and excludes new deposits, trading costs, liquidity shocks, serial dependence and margin calls. Pin compares a snapshot in this session. Rerun changes the random sample.</p>`
}
function sensitivity(){
 const cfg=scenario,T=cfg.days/365
 const x=[...new Set([-20,-10,0,10,20].map(d=>Math.max(-95,Math.min(200,cfg.drift+d))))]
 const y=[...new Set([-20,-10,0,10,20].map(d=>Math.max(0,Math.min(200,cfg.vol+d))))]
 const chance=(drift,vol)=>{
   const m=Math.log1p(drift/100)*T-Math.log1p(cfg.target/100)
   if(!vol)return m>=0?1:0
   const z=m/(vol/100*Math.sqrt(T)),t=1/(1+.2316419*Math.abs(z))
   const tail=.3989422804*Math.exp(-z*z/2)*t*(.31938153+t*(-.356563782+t*(1.781477937+t*(-1.821255978+t*1.330274429))))
   return z>0?1-tail:tail
 }
 return `<section class="pane below"><div class="bar"><h2>Goal sensitivity</h2><small>Choose a cell to rerun with those assumptions</small></div><div class="sensitivity" style="--cols:${x.length}">
 <small>Volatility ↓ &nbsp; Growth →</small>${x.map(d=>`<b>${d}%</b>`).join('')}${y.map(v=>`<b>${v}%</b>`+x.map(d=>{const p=chance(d,v);return mcBtn('preset',`<span style="background:rgba(48,211,173,${.06+.6*p})">${num(100*p,1)}%</span>`,d+','+v,d===cfg.drift&&v===cfg.vol?'here':'')}).join('')).join('')}</div>
 <p class="caption">Analytical probability of finishing at or above +${cfg.target}% in ${cfg.days} days under the log-normal assumption. Rows change annual volatility and columns change annual median growth. The simulated estimate can differ due to sampling.</p></section>`
}

function drawExperiment(mc){
 document.querySelectorAll('[data-param]').forEach(el=>{
   el.onpointerdown=()=>{adjustingModel=true}
   el.onpointerup=el.onpointercancel=el.onblur=()=>{adjustingModel=false}
   el.oninput=()=>{
     adjustingModel=true
     el.parentElement.querySelector('b').textContent=el.value+'%'
   }
   el.onchange=()=>{
     adjustingModel=false
     scenario[el.dataset.param]=Number(el.value)
     pageView()
   }
 })
 reportLine('fan',mc.bands.map(([t,...v])=>[t,...v.map(x=>x*S.account.nav)]),'fan')
 histogram('distribution',histMode==='Return'?Array.from(mc.paths,x=>x-1):Array.from(mc.draws))
 probabilityPlot(mc)
 scatterPlot(mc)
}
function probabilityPlot(mc){
 const el=$('probability'),[c,w,h]=surface(el)
 if(!c)return
 const X=d=>43+(w-63)*d/scenario.days,Y=v=>h-24-(h-36)*v
 chartTooltip(el,'probability',x=>{
   c.clearRect(0,0,w,h)
   c.fillStyle=muted;c.textAlign='right'
   for(const v of [0,.25,.5,.75,1]){
     line(c,43,Y(v),w-20,Y(v),grid)
     c.fillText((v*100)+'%',38,Y(v))
   }
   for(let j=1;j<=4;j++){
     const d=Math.round(scenario.days*j/4)
     c.fillText((scenario.source==='Holdings'?'Step ':'Day ')+d,X(d),h-10)
   }
   for(const [idx,color] of [[1,azure],[2,teal],[3,red],[4,pink]])path(c,mc.chances.map(r=>[X(r[0]),Y(r[idx])]),color)
   if(x==null)return
   const r=mc.chances.reduce((a,b)=>Math.abs(X(a[0])-x)<Math.abs(X(b[0])-x)?a:b)
   line(c,X(r[0]),12,X(r[0]),h-24,muted)
   tooltip('probability',X(r[0]),w,(scenario.source==='Holdings'?'Step ':'Day ')+r[0]+pair('Touch goal',pct(r[2]))+pair('At goal or above',pct(r[1]))+pair('Below start',pct(r[3]))+pair('Alert',pct(r[4])))
 })
}
function scatterPlot(mc){
 const el=$('scatter'),[c,w,h]=surface(el)
 if(!c)return
 const samples=mc.pairs
 const lo=Math.min(-.01,mc.paths[0]-1),hi=Math.max(.01,mc.paths.at(-1)-1)
 const dd=Math.max(.01,-mc.draws[0])
 const X=v=>65+(w-100)*(v-lo)/(hi-lo),Y=v=>16+(h-58)*-v/dd
 const points=samples.map(([v,d])=>[X(v),Y(d),v,d])
 function render(active){
   c.clearRect(0,0,w,h)
   c.fillStyle=muted
   for(let j=0;j<=4;j++){
     const v=lo+(hi-lo)*j/4,d=-dd*j/4
     line(c,65,Y(d),w-35,Y(d),grid)
     c.textAlign='right';c.fillText(num(100*d,1)+'%',56,Y(d))
     c.textAlign='center';c.fillText(num(v*100,1)+'%',X(v),h-24)
   }
   c.fillText('Ending return',(w+20)/2,h-9)
   line(c,X(0),16,X(0),h-42,'#8191a8')
   for(const [x,y,v] of points){
     c.fillStyle=(v<0?red:v>=scenario.target/100?teal:azure)+'90'
     c.fillRect(x-1.2,y-1.2,2.4,2.4)
   }
   if(active){
     const [x,y,v,d]=active
     c.fillStyle='white';c.beginPath();c.arc(x,y,3.8,0,Math.PI*2);c.fill()
     tooltip('scatter',x,w,pair('Return',pct(v,true))+pair('Drawdown',pct(d))+pair('Value',money(S.account.nav*(1+v))))
   }else $('scatterTip').hidden=true
 }
 function nearest([x,y]){
   const dist=r=>(x-r[0])**2+(y-r[1])**2
   return points.reduce((a,b)=>dist(a)<dist(b)?a:b)
 }
 el.onmousemove=e=>{hovering.scatter=[e.offsetX,e.offsetY];render(nearest(hovering.scatter))}
 el.onmouseleave=()=>{delete hovering.scatter;render()}
 render(hovering.scatter?nearest(hovering.scatter):null)
}
