'use strict';
function heldContracts(){
 return S.account.rows.filter(r=>S.models?.[r.key]&&S.items[r.key]).sort((a,b)=>Number(S.items[b.key].form==='Option')-Number(S.items[a.key].form==='Option'))
}
function modelButton(){
 const rows=heldContracts()
 return rows.length?button('valuation',S.items[rows[0].key].form==='Option'?'Black–Scholes':'Futures P&L','secondary'):''
}
function derivativeRisk(){
 const rows=heldContracts()
 if(!rows.length)return ''
 return `<section class="pane heldRisk"><div class="bar"><h2>F&amp;O analytics</h2><span class="spacer"></span>${modelButton()}</div><div class="contracts">${rows.map(r=>button('valuation',withLogo(S.items[r.key],esc(S.items[r.key].sym))+`<span class="${sign(r.pnl)}">${money(r.pnl,true)}</span>`,'secondary',r.key)).join('')}</div></section>`
}
function normalCdf(x){
 const a=Math.abs(x),t=1/(1+.2316419*a)
 const p=Math.exp(-a*a/2)/Math.sqrt(2*Math.PI)*t*(.319381530+t*(-.356563782+t*(1.781477937+t*(-1.821255978+t*1.330274429))))
 return x>=0?1-p:p
}
function fairValue(s,k,days,vol,rate,cp,forward){
 const t=days/365,d=Math.exp(-rate*t),side=cp==='CE'?1:-1
 const f=forward?s:s/d,root=Math.sqrt(t),v=vol*root
 if(!v)return {value:d*Math.max(0,side*(f-k))}
 const a=Math.log(f/k)/v+v/2,b=a-v,phi=Math.exp(-a*a/2)/Math.sqrt(2*Math.PI)
 const w=forward?d:1,delta=w*side*normalCdf(side*a),carry=side*k*d*normalCdf(side*b)
 const value=Math.max(0,s*delta-carry)
 return {value,delta,gamma:w*phi/(s*v),vega:w*s*phi*root/100,
    theta:(-w*s*phi*vol/(2*root)+rate*(forward?value:-carry))/365,rho:(forward?-value:carry)*t/100}
}
function valuation(key){
 const rows=heldContracts(),r=key?rows.find(x=>x.key===key):rows[0]
 if(!r){closeDialog();return toast('No open derivative position.',true)}
 const i=S.items[r.key],m=S.models[r.key],opt=i.form==='Option',units=r.qty*r.mult
 const title=opt?(m.forward?'Black–76':'Black–Scholes'):'Futures P&L'
 const input=(id,label,v)=>`<label>${label}<input id="bs${id}" type="number" step="any" value="${v==null?'':+v.toFixed(6)}"></label>`
 dialog('valuation','F&amp;O analytics · '+title,`
 <div class="modelPick">${logo(i)}<select id="bsLeg">${rows.map(x=>`<option value="${esc(x.key)}" ${r.key===x.key?'selected':''}>${esc(S.items[x.key].sym)}</option>`).join('')}</select>${button('valuation','Refresh inputs','secondary',r.key)}</div>
 <p>${r.qty>0?'Long':'Short'} · ${num(Math.abs(r.qty),4,0)} × ${num(r.mult,6,0)} · Average ${price(r.avg,i)} · Expires ${esc(i.expiry)}${opt?' · '+esc(i.cp)+' '+num(i.strike):''}</p>
 <section><h3>Scenario inputs <small>Snapshot · IST</small></h3>
 <p>${esc(m.label)} ${stamp(m.ts)} · Contract ${price(m.mark,i)} at ${stamp(m.markTime)}${opt?(m.iv?' · Implied volatility at mark':' · No matched IV, using 20% assumption'):''}</p>
 <div class="bsInputs">${input('S',!opt||m.forward?'Futures price':'Spot price',m.underlying)}${opt?input('V','Volatility %',m.iv??20)+input('R','Annual rate %',S.config.rf)+input('T','Days left',m.days):''}</div></section>
 <div id="bsOutput"></div><p>${opt?('European exercise · '+(m.forward?'Futures reference, held constant for rho.':'Zero dividends, continuous compounding.')+' Greeks cover the signed position. Theta is per day, vega and rho per percentage point. '):''}Gross P&amp;L excludes fees. Refresh to load new marks. Edits only affect this scenario.</p>`)
 $('bsLeg').onchange=e=>valuation(e.target.value)
 function compute(){
    const read=id=>Number.parseFloat($('bs'+id).value)
    const s=read('S'),v=opt?read('V')/100:0,t=opt?read('T'):0,rate=opt?read('R')/100:0
    const out=$('bsOutput')
    if(!(s>0&&s<=1e10&&v>=0&&v<=8&&t>=0&&t<=36500&&Math.abs(rate)<=1)){
       out.innerHTML='<p>Enter a positive price, volatility from 0 to 800%, a rate within ±100% and 0 to 36,500 days.</p>';return
    }
    const calc=(p,vol)=>opt?fairValue(p,i.strike,t,vol,rate,i.cp,m.forward):{value:p,delta:1}
    const result=calc(s,v),pnl=p=>(p-r.avg)*units
    const tile=(label,value,color='')=>`<div>${label}<b class="${color}">${value}</b></div>`
    const risk=(opt?['delta','gamma','theta','vega','rho']:['delta']).map(k=>tile(k,num(result[k]==null?null:result[k]*units,5,2))).join('')
    const moves=[-10,-5,-2,0,2,5,10]
    const cases=opt&&t?[...new Set([Math.max(0,v-.05),v,Math.min(8,v+.05)])]:[v]
    const data=cases.map(vol=>moves.map(x=>pnl(calc(s*(1+x/100),vol).value)))
    const max=Math.max(1,...data.flat().map(Math.abs))
    out.innerHTML=`<div class="bsMetrics">${tile(opt?'Model price':'Price',price(result.value,i))}${tile('Gross P&L',money(pnl(result.value),true),sign(pnl(result.value)))}${opt?tile('Model − mark',m.mark?price(result.value-m.mark,i):'—'):''}</div>
    <div class="bsMetrics">${risk}</div><h3>Gross P&amp;L · ₹ by price move</h3>
    <table class="heat"><thead><tr><th>${opt?'Vol.':'Move'}</th>${moves.map(x=>`<th>${x>0?'+':''}${x}%</th>`).join('')}</tr></thead>
    <tbody>${data.map((row,j)=>`<tr><td>${opt?pct(cases[j]):'₹'}</td>${row.map(n=>`<td class="${sign(n)}" style="background:rgba(${n>=0?'50,214,175':'255,114,124'},${.05+.24*Math.abs(n)/max})" title="${money(n,true)}">${Math.abs(n)>99999?compact(n):num(n,0)}</td>`).join('')}</tr>`).join('')}</tbody></table>`
 }
 $('dialog').querySelectorAll('.bsInputs input').forEach(el=>el.oninput=compute)
 compute()
}
