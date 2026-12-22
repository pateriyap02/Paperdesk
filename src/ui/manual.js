'use strict'
// Manual rows have no market symbol or order route. Use stable ledger IDs for all actions.
const manualKinds={FD:'Fixed deposit',Bond:'Bond',Other:'Other asset'}
const manualIcon={FD:'landmark',Bond:'scroll-text',Other:'briefcase-business'}
const manualBtn=(action,label,key='',cl='secondary')=>button('manual-'+action,label,cl,key)
const manualCalendar=new Intl.DateTimeFormat('en-GB',{day:'numeric',month:'short',year:'numeric',timeZone:'UTC'})
const manualDate=d=>manualCalendar.format(new Date(d+'T00:00:00Z'))
const manualToday=()=>new Date(S.now*1000+19800000).toISOString().slice(0,10)
const manualWhen=r=>r.due?(r.remaining===0?'Due today':'Matured'):r.remaining+(r.remaining===1?' day left':' days left')
const manualMeter=r=>`<span class="termMeter" title="Time elapsed"><i style="width:${Math.min(100,Math.max(0,100*(1-r.remaining/r.duration)))}%"></i></span>`
function manualStatus(r){
 if(r.due)return '<span class="amberText">'+manualWhen(r)+'</span>'
 return r.ex==='FD'?'<span class="depositStatus">Accruing</span>':'Manual · '+stamp(r.ts,'date')
}
function manualButtons(r){
 return noteBtn(r.positionId,r.sym+' · '+r.asset)+' '+manualBtn('view',r.due?'Review':'Manage',r.key)
}
function manualPanel(){
 const rows=S.account.rows.filter(r=>r.manual)
 if(!rows.length)return ''
 const dated=rows.filter(r=>r.remaining!=null).sort((a,b)=>a.remaining-b.remaining)
 const sum=f=>rows.reduce((t,r)=>t+f(r),0)
 const value=sum(r=>r.value),cost=sum(r=>r.qty*r.avg),due=dated.filter(r=>r.due)
 return `<section class="pane below manualPanel"><div class="bar"><h2>Manual holdings</h2><small>${rows.length} ${rows.length===1?'asset':'assets'} · INR</small>
 ${due.length?`<span class="amberText">${due.length} due for review</span>`:''}<span class="spacer"></span>
 ${manualBtn('activity','View activity','','text')}${exportBtn('holdings')}</div>
 <div class="manualTotals">${pair('Cost',money(cost))}${pair('Current value',money(value))}
 ${pair('Open P&L',money(value-cost,true),sign(value-cost))}${pair('Income received',money(sum(r=>S.config.manual[r.key].income)))}</div>
 ${dated.length?`<div class="scroll">${table(['Maturity schedule','Due date','Term elapsed','Time left','Rate p.a.','Due at maturity',''],dated.map(r=>{
   const a=S.config.manual[r.key]
   return [link(r),manualDate(a.maturity),manualMeter(r),`<span class="${r.due?'amberText':''}">${manualWhen(r)}</span>`,num(a.rate,5,0)+'%',money(r.maturityValue),manualBtn('view',r.due?'Review':'Details',r.key)]
 }),[])}</div>`:''}
 <p class="caption">Cash income on open entries is already in realized P&L.${dated.length?' Maturity amounts show projected FD proceeds or bond face value excluding coupons. Confirm redemption to release cash.':''}</p></section>`
}
function manualHistory(){
 return table(['Recorded · IST','Instrument','Event','Units','Price / unit','Cash change','Realized P&L','Units left'],(S.manualEvents||[]).map(e=>{
   const row={key:e.key,sym:e.name,ex:e.kind,manual:true}
   const label=S.config.manual?.[e.key]?link(row):withLogo(row,esc(e.name))
   return [stamp(e.time),label+noteBtn('position:'+e.key,e.name+' · '+e.category,''),esc(e.event),num(e.units,8,0),nativePx(e.exitPrice??e.mark,{ccy:'INR'}),pnl(e.cash),pnl(e.realized),num(e.remainingUnits,8,0)]
 }),['No manual entries','Use Add holding in Portfolio to record a deposit, bond or another asset.'])
}

function manualDetail(r,a){
 const fd=a.kind==='FD',bond=a.kind==='Bond'
 const terms=a.maturity?`<div class="manualTerm">
    <div>${icon('calendar-days',15)} ${manualDate(a.start)} <span class="spacer"></span><b class="${r.due?'amberText':''}">${manualWhen(r)}</b><span class="spacer"></span>${manualDate(a.maturity)}</div>
    ${manualMeter(r)}
    ${pair(fd?'Projected maturity value':'Face value at redemption',money(r.maturityValue))}
    ${fd?pair('Interest remaining',money(r.maturityValue-r.value)):pair('Annual coupon at stated rate',money(r.annualCoupon))}
 </div>`:''
 dialog('manual',manualKinds[a.kind],`<div class="manualTitle">${logo(r)}<div><h2>${esc(a.name)}</h2><small>${esc(r.asset)} · ${manualDate(a.start)}${a.maturity?' · '+num(a.rate,5,0)+'% p.a.':''}${fd?' · '+esc(a.frequency):''}</small></div><span class="spacer"></span>${noteBtn(r.positionId,r.sym+' · '+r.asset)}</div>
 <div class="manualSummary"><div>${pair('Current value',money(r.value))}${pair(fd?'Principal':'Cost basis',money(r.qty*r.avg))}
 ${pair(fd?'Interest accrued':'Open P&L',money(r.pnl,true),sign(r.pnl))}</div>
 <div>${fd?pair('Calculation','Actual days / 365'):pair('Units',num(r.qty,8,0))+pair('Cash income received',money(a.income))}
 ${pair('Portfolio weight',pct(S.account.nav>0?r.value/S.account.nav:null))}${pair(fd?'Terms updated':'Last price change',stamp(r.ts))}</div></div>${terms}
 <p>${fd?'Interest is estimated before tax and stops at maturity. Enter the amount received on redemption, including any adjustments.':bond?'Use the full current price per bond. Record each coupon when received and update the price after payment. The annual estimate is for reference only.':'Update the unit value when it changes. Record distributions separately from the price.'}</p>
 <div class="manualTools">${manualBtn('edit',icon('pencil',14)+(fd?' Edit terms':' Update value'),r.key)}
 ${fd?'':manualBtn('income',bond?'Record coupon':'Record income',r.key)}
 <span class="spacer"></span>${manualBtn('sell',fd||r.due?'Redeem':'Sell units',r.key,'primary')}</div>
 <div class="manualTools lower">${manualBtn('activity','View activity','','text')}<span class="spacer"></span>${a.income||a.partial?'':manualBtn('void','Reverse mistaken entry',r.key,'tiny')}</div>`)
}

function manualFields(action,kind,a,r){
 const fd=kind==='FD',bond=kind==='Bond',today=manualToday()
 const input=(title,k,v='',type='number',options='')=>`<label>${title}<input name="${k}" type="${type}" value="${esc(v)}" ${type==='number'?'min="0" step="any" inputmode="decimal"':''} ${options} required></label>`
 const lock=a.partial?'readonly':''
 if(action==='income')return input(bond?'Total coupon received (₹)':'Total income received (₹)','amount')
 if(action==='sell')return (fd?'<input type="hidden" name="sold" value="1">':input('Units to sell','sold',a.qty))+
    input('Total net proceeds (₹)','amount',(r.due?r.maturityValue:r.value).toFixed(2))
 if(action==='void')return ''
 const name=input(fd?'Bank / deposit name':bond?'Bond name':'Holding name','name',a.name,'text',`maxlength="72" placeholder="${fd?'e.g. Bank FD · 12 months':bond?'e.g. 7% NCD 2030':'e.g. Gold coins'}"`)
 const start=input(fd?'Deposit date':'Purchase date','start',a.start||today,'date',`max="${today}" ${lock}`)
 const maturity=()=>input('Maturity date','maturity',a.maturity,'date')
 const rate=()=>input(fd?'Annual interest (%)':'Annual coupon (%)','rate',a.rate)
 if(fd)return name+input('Principal (₹)','cost',a.cost)+start+maturity()+rate()+
  `<label>Interest calculation<select name="frequency">${['Simple','Monthly','Quarterly','Half-yearly','Annually','Daily'].map(f=>`<option ${f===(a.frequency||'Quarterly')?'selected':''}>${f}</option>`).join('')}</select></label>`
 return name+(bond?input('Face value per bond (₹)','face',a.face):input('Asset category','category',a.category,'text','maxlength="32" placeholder="e.g. Gold, property, debt"'))+
    input('Units','qty',a.qty??1,'number',lock)+start+input('Cost per unit (₹)','cost',a.cost,'number',lock)+
    input('Current value per unit (₹)','mark',a.mark)+(bond?rate()+maturity():'')
}

function manualPreview(result,action){
 const {row:r,free,delta,cash,realized}=result
 const value=r?pair(action==='sell'?'Value remaining':'Current value',money(r.value)):''
 const terms=!['sell','income'].includes(action)&&r?.maturityValue!=null?pair(r.ex==='FD'?'Projected maturity':'Redemption at par',money(r.maturityValue))+
   (r.ex==='FD'?pair('Accrued interest',money(r.pnl)):pair('Annual coupon',money(r.annualCoupon))):''
 return `<div>${value}${terms}${!terms?pair(['sell','income'].includes(action)?'Realized P&L':'Change in NAV',money(['sell','income'].includes(action)?realized:delta,true)):''}</div>
 <div>${pair('Cash change',money(cash,true),sign(cash))}${pair('Available after',money(free))}${pair('Portfolio after',money(result.nav))}</div>`
}

function manualForm(action,kind,a={},r){
 const fd=kind==='FD',bond=kind==='Bond',adding=action==='add'
 const title={add:'Add holding',edit:'Update holding',sell:fd||r?.due?'Redeem holding':'Sell units',income:bond?'Record coupon':'Record income',void:'Reverse entry'}[action]
 const help={
    sell:'Enter the total amount received after charges. This releases cash and realizes the gain or loss on the units closed.',
    income:'The amount is credited to available cash and realized P&L now. Exclude any income you have already recorded.',
    void:'Only for an incorrect entry. This returns the original cost to cash and removes its open P&L. No sale is recorded. Previous history and notes stay intact.'
 }[action]||(fd?'Interest uses elapsed days / 365 with fractional compounding periods. It stops at maturity. Estimates are before tax.':bond?'Enter rupees per bond, including accrued interest. The rate estimates annual income. Add actual coupon receipts separately.':'For a single asset, use one unit and enter its total cost and current value. You can change the valuation at any time.')
 dialog('manual',title,`${adding?`<div class="manualKinds">${Object.entries(manualKinds).map(([k,v])=>manualBtn('kind',icon(manualIcon[k])+v,k,k===kind?'on':'')).join('')}</div>`:`<div class="manualTitle">${logo(r)}<b>${esc(a.name)}</b><span class="spacer"></span>${money(r.value)}</div>`}
 <form id="manualForm" autocomplete="off">
 <div class="manualFields">${manualFields(action,kind,a,r)}</div>
 <p>${help}</p>
 <div class="manualSummary" id="manualPreview" aria-live="polite"></div>
 <div class="manualFoot">${adding||action==='edit'?'Funded from paper cash. Existing gains or losses enter performance today.':'Recorded today in IST. No broker order is sent.'}</div>
 </form><div class="manualTools">${adding?button('dismiss','Cancel','secondary'):manualBtn('view','Back',r.key)}<span class="spacer"></span>${manualBtn('save',action==='edit'?'Save changes':title,'',action==='void'?'secondary down':'primary')}</div>`)
 const form=$('manualForm'),preview=$('manualPreview'),save=$('dialog').querySelector('[data-act="manual-save"]')
 let revision=0,confirmed=null,submitting=false
 const read=()=>({action,kind,...(r?{key:r.key,version:a.version}:{}),...Object.fromEntries(new FormData(form))})
 const message=text=>{preview.innerHTML=`<p>${esc(text)}</p>`}
 const update=async()=>{
   if(submitting)return
   const seq=++revision
   confirmed=null
   save.disabled=true
   if(!form.checkValidity()){
     message('Available cash '+money(S.account.free)+' · Complete all fields to preview.')
     return
   }
   const data=read()
   try{
     const result=await api('manual',{...data,preview:true})
     if(seq!==revision)return
     preview.innerHTML=manualPreview(result,action)
     confirmed=data
     save.disabled=false
   }catch(e){if(seq===revision)message(e.message)}
 }
 form.onsubmit=e=>e.preventDefault()
 form.oninput=e=>{
   if(e.target.name==='sold'){
     const n=Number(e.target.value)
     form.elements.amount.value=(n*(r.due?a.face:r.price)).toFixed(2)
   }
   update()
 }
 // WebKit can emit change on blur between pressing Save and releasing it.
 // Keep a valid preview enabled when the preceding input already covered it.
 form.onchange=e=>{
   if(e.target.type!=='date'&&e.target.tagName!=='SELECT')return
   if(!confirmed||JSON.stringify(read())!==JSON.stringify(confirmed))update()
 }
 save.onclick=async()=>{
   if(!confirmed||save.disabled)return
   if(!form.checkValidity()||JSON.stringify(read())!==JSON.stringify(confirmed))return update()
   save.disabled=true
   submitting=true
   const data=confirmed
   confirmed=null
   ++revision
   try{
     const result=await api('manual',data)
     if(modal==='manual'&&$('manualForm')===form)closeDialog()
     if(adding)exposureFilter=''
     toast(result.event+' · Available cash '+money(result.free))
   }catch(e){submitting=false;message(e.message);toast(e.message,true);if(JSON.stringify(read())===JSON.stringify(data)){confirmed=data;save.disabled=false}else update();return}
   await sync().catch(e=>toast(e.message,true))
 }
 update()
 const first=action==='edit'&&!fd?form.elements.mark:form.querySelector('input:not([type=hidden])')
 first?.focus()
}
async function manualAction(action,key){
 if(action==='save')return // The form owns the validated submission.
 if(action==='activity'){
   closeDialog();activity='manual';tab='activity';$('page').scrollTop=0;return sync()
 }
 if(action==='add'||action==='kind')return manualForm('add',key||'FD')
 const r=S.account.rows.find(row=>row.manual&&row.key===key),a=S.config.manual?.[key]
 if(!a||!r)throw new Error('This holding is no longer open.')
 if(action==='view')return manualDetail(r,a)
 return manualForm(action,a.kind,a,r)
}

