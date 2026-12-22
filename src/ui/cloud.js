'use strict';
let cloudSeq=0,cloudShown=''
function cloudSummary(s){
 if(s.error)return s.error
 if(!s.email)return s.pending?'Waiting for Google':'Google login and Drive backups'
 const when=s.last?'Last automatic backup · '+new Date(s.last*1000).toLocaleString():'Waiting for the first automatic backup'
 return !s.automatic?'Automatic backups paused':s.busy?'Saving to Google Drive…':when
}
function cloudIndicator(s){
 if(!s)return
 const b=$('cloudStatus')
 b.dataset.sync=s.error?'attention':!s.email?'':!s.automatic?'attention':s.busy||!s.last?'working':'ready'
 b.title=cloudSummary(s)
 b.setAttribute?.('aria-label',b.title)
 if(modal==='cloud'&&cloudShown&&cloudShown!==JSON.stringify([s.last,s.error,s.email,s.automatic])){
   cloudShown=''
   cloudPanel()
 }
}
async function cloudPanel(message='',warning=false){
 cloudShown=''
 const seq=++cloudSeq
 if(modal!=='cloud')dialog('cloud','Google backup','<p>Checking session…</p>')
 const status=await api('cloud',{action:'status'})
 if(seq!==cloudSeq||modal!=='cloud')return
 const {email,pending,error,automatic}=status
 if(email)cloudShown=JSON.stringify([status.last,error,email,automatic])
 const note=message||(!email&&error)
 dialog('cloud','Google backup',`<section>
 <h3>${email?esc(email):'Sign in with Google'} <small>Supabase Auth</small></h3>
 <p>${pending?'Finish signing in in your browser within three minutes.':email?'Signed in on this Mac. Paperdesk renews access in the background.':'Sign in to load your previous portfolio from Drive on a fresh installation and turn on automatic backups.'}</p>
 ${button('drive',email?'Sign out':pending?'Cancel sign-in':'Continue with Google',email||pending?'secondary':'primary',email||pending?'logout':'login')}
 </section>
 <section><h3>Google Drive <small>${email?(automatic?'Automatic · On':'Automatic · Paused'):'Private app folder'}</small></h3>
 ${email?`<p class="${error||!automatic?'amberText':'up'}">${esc(cloudSummary(status))}</p>`:''}
 <p>On a fresh ledger, Paperdesk loads the latest backup with portfolio holdings or transaction history. Each installation updates its own automatic backup. Back up now creates a separate dated copy.</p>
 <p>Includes positions, manual holdings and income history, account settings, orders, fills, notes, strategies, watchlists and portfolio history. Excludes API credentials, sessions and price caches. Avoid entering secrets in your notes.</p>
 ${email?button('drive','Back up now','primary','backup')+' '+button('drive',automatic?'Pause backups':'Resume backups','secondary',automatic?'pause':'resume')+' '+button('drive','Refresh backups','secondary','list'):''}
 ${note?`<p class="${warning||error?'amberText':'up'}">${esc(note)}</p>`:''}
 </section>${email?'<div id="snapshots"><p>Loading backups…</p></div>':''}`)
 if(pending)setTimeout(()=>{if(seq===cloudSeq&&modal==='cloud')cloudPanel()},1000)
 if(!email)return
 let rows
 try{rows=await api('cloud',{action:'list'})}
 catch(e){if(seq===cloudSeq&&modal==='cloud')$('snapshots').textContent=e.message;return}
 if(seq!==cloudSeq||modal!=='cloud')return
 $('snapshots').innerHTML=rows.length?`<p>Latest 20 backups · Restore saves a separate copy in data/recovered. Open orders are cancelled in that copy. The current ledger stays in use.</p>`+rows.map(row=>`<div class="snapshot"><div>${esc(new Date(row.modifiedTime||row.createdTime).toLocaleString())}<small>${row.name.startsWith('Paperdesk-Auto-')?'Automatic':'Dated copy'} · ${num(+row.size/1024,1)} KB</small></div>${button('drive','Restore copy','secondary','recover:'+row.id)}</div>`).join(''):'<p>No backups yet.</p>'
}
async function cloudAction(value,btn){
 cloudShown=''
 const [action,id]=value.split(':'),seq=++cloudSeq
 $('dialog').querySelectorAll('[data-act="drive"]').forEach(b=>b.disabled=true)
 btn.textContent='Working…'
 let note='',failed=false
 try{
    if(action!=='list'){
      const response=await api('cloud',{action,id})
      if(action==='backup')note='Saved to Google Drive.'
      if(action==='recover')note='Saved data/recovered/'+response.file+'. See README.md to activate it after quitting.'
    }
 }catch(e){note=e.message;failed=true}
 if(seq===cloudSeq&&modal==='cloud')await cloudPanel(note,failed)
 else if(note)toast(note,failed)
}
