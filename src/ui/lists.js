'use strict'
const currentList=()=>S.config.watchlists[S.config.activeList]
function freshness(i){
 const q=i?.quote
 if(!q)return {label:i?.reason==='Connect feed'?'Offline':'Waiting',live:false}
 const age=Math.max(0,S.now-q.ts)
 const ist=new Date(S.now*1000+19800000),minute=ist.getUTCHours()*60+ist.getUTCMinutes()
 const closed=i.reason==='Outside hours'||(['NSE','BSE','NFO','BFO'].includes(i.ex)&&(minute<555||minute>=930))
 const live=!closed&&!q.reference&&!i.publicView&&S.connected.includes(i.src)&&q.ts<=S.now+5&&age<=30&&S.now-q.seen<=40&&i.reason!=='Outside hours'&&i.reason!=='Expired'
 const label=q.reference?'Reference':live?(q.stream?'Stream':'Quote')+' · '+age+'s':closed?'Closed':age>=86400?stamp(q.ts,'date'):'Stale · '+stamp(q.ts,'hm')
 return {live,label}
}
function streamLabel(name){
 const state=S.streams?.[name]
 if(!state)return 'Snapshots'
 if(state.status==='Streaming'&&state.last&&S.now-state.last>35)return 'Waiting for ticks'
 return state.status+(state.count?' · '+state.count+' symbols':'')
}
function watchLabel(i,state){
 return `<i class="dot ${state.live?'green':'amber'}"></i> ${esc(i.src==='Kraken'?'Kraken':i.src==='Alpaca'?'IEX':i.src==='Deriv'?'Deriv':i.ex)} · ${esc(state.label)}`
}
function updateWatch(changed){
 $('symbols').querySelectorAll('.ticker').forEach(row=>{
   const i=changed[row.dataset.val]
   if(!i)return
   const q=i.quote,c=q?.prev?q.p/q.prev-1:null,state=freshness(i)
   row.querySelector('.symbol small').innerHTML=watchLabel(i,state)
   row.querySelector('.last b').textContent=price(q?.p,i,false)
   const move=row.querySelector('.last small')
   move.className=sign(c);move.textContent=pct(c,true)
   row.title=(i.name||i.sym)+' · '+(q?stamp(q.ts)+' IST · ':'')+(i.reason||state.label)
 })
}
function renderWatch(){
 const list=currentList()
 renderLive($('listTitle'),button('lists',`<b>${esc(list.name)}</b>${icon('chevron-down',14)}`,'listTitle','','Manage watchlists'))
 const keys=list.keys
 let live=0
 renderLive($('symbols'),keys.map(k=>{
   const i=S.items[k]
   if(!i)return button('watch',`<span class="symbol"><b>${esc(k)}</b><small>Unavailable · Remove</small></span>${icon('x',13)}`,'ticker',k)
   const q=i.quote,change=q?.prev?q.p/q.prev-1:null,state=freshness(i)
   if(state.live)live++
   return button('pick',`${logo(i)}<span class="symbol"><b>${esc(i.sym)}</b><small>${watchLabel(i,state)}</small></span>
     <span class="last"><b>${price(q?.p,i,false)}</b><small class="${sign(change)}">${pct(change,true)}</small></span>`,'ticker '+(i.id===active?'chosen':''),i.id,(i.name||i.sym)+' · '+(q?stamp(q.ts)+' IST · ':'')+(i.reason||state.label))
 }).join('')||`<div class="guide">${icon('star',24)}<b>Build your watchlist</b><span>Star instruments in search to add them here.</span>${button('search','Find instruments','secondary')}</div>`)
 renderLive($('watchFoot'),icon('radio',16)+live+' / '+keys.length+' fresh · Feeds'+icon('chevron-right',14))
}
function listDialog(){
 const a=S.config.activeList
 dialog('prefs','Watchlists',`<div class="listMenu">${S.config.watchlists.map((l,j)=>button('list-switch',`<i style="background:${colors[j%colors.length]}"></i><b>${esc(l.name)}</b><span class="spacer"></span>${j===a?icon('circle-check',15):''}<small>${l.keys.length}</small>`,a===j?'selectedList':'',j)).join('')}</div>
 <div class="listTools">${button('list-new',icon('plus',15)+' New list','secondary')}<span class="spacer"></span>${button('list-rename','Rename','text')}${S.config.watchlists.length>1?button('list-confirm','Delete','text down'):''}</div>`)
}
async function listAction(action,value){
 const name=currentList().name
 if(action==='new'||action==='rename'){
   dialog('prefs',action==='rename'?'Rename watchlist':'New watchlist',`<input id="listInput" maxlength="30" placeholder="Watchlist name" value="${action==='rename'?esc(name):''}">${button('list-'+(action==='new'?'create':'update'),'Save watchlist','primary')}`)
   $('listInput').select()
   $('listInput').onkeydown=e=>{if(e.key==='Enter')$('dialog').querySelector('.primary').click()}
   return
 }
 if(action==='confirm'){
   dialog('prefs','Delete watchlist?',`<p>Remove “${esc(name)}” from your watchlists? Positions and orders are unchanged.</p>${button('list-delete','Delete list','secondary down',S.config.activeList)}`)
   return
 }
 await api('watchlist',{action:action==='update'?'rename':action,index:+value,name:$('listInput')?.value})
 closeDialog()
 await sync()
 $('symbols').scrollTop=0
}
