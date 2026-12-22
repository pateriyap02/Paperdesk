'use strict'
const noteKind={holding:'Holding',position:'Position',strategy:'Strategy',basket:'Executed strategy',template:'Template'}
const journalBtn=()=>button('journal',icon('book-open',15)+' Notes'+(S.noted?.length?' · '+S.noted.length:''),'secondary')
function noteBtn(id,label,text='Note'){
 const exists=S.noted?.includes(id)
 return button('note',icon('pencil',13)+(text?esc(exists&&text==='Note'?'View note':text):''),'noteBtn'+(exists?' written':''),JSON.stringify([id,label]),(exists?'Edit':'Add')+' market view · '+label)
}
const holdingNote=(i,text='')=>noteBtn('holding:'+(i.id||i.key),i.sym+' · '+i.ex,text)
async function journal(){
 const notes=await api('notes',{action:'list'})
 dialog('journal','Market notes',`<div class="lookup">${icon('search')}<input id="findNote" placeholder="Search symbols, strategies or your own words"></div><div id="entries"></div>`)
 const input=$('findNote')
 input.oninput=()=>{
   const q=input.value.trim().toLocaleLowerCase()
   $('entries').innerHTML=notes.filter(n=>(n.label+' '+n.body+' '+noteKind[n.id.split(':')[0]]).toLocaleLowerCase().includes(q)).map(n=>
     button('note',`<span><small>${noteKind[n.id.split(':')[0]]} · ${stamp(n.updated)} IST</small><b>${esc(n.label)}</b><span>${esc(n.body)}</span></span>${icon('chevron-right')}`,'entry',JSON.stringify([n.id,n.label]))).join('')||`<p class="notice">${notes.length?'No matching notes.':'Add a market view with the pencil beside a symbol, position or strategy. Notes stay here after a trade closes.'}</p>`
 }
 input.oninput();input.focus()
}
async function editNote(value){
 const [id,requestedLabel]=JSON.parse(value)
 const n=await api('notes',{action:'get',id})
 const label=n.label||requestedLabel
 const type=noteKind[id.split(':')[0]]
 dialog('editor',type+' note',`<div class="noteHeader"><b>${esc(label)}</b><span class="spacer"></span>${button('journal','All notes','text')}</div>
 <label for="viewText">My market view</label>
 <textarea id="viewText" maxlength="12000" spellcheck="false" placeholder="What do I expect the market to do? Why? What would change my mind?"></textarea>
 <div class="noteToolbar">${button('outline',icon('list-ordered',14)+' Add prompts','text')}<span class="spacer"></span><small id="noteCount"></small></div>
 <div class="noteToolbar"><small id="saveStatus"></small><span class="spacer"></span>${button('doneNote','Done','secondary')}</div>`)
 const el=$('viewText'),save=$('saveStatus'),count=$('noteCount')
 let revision=0
 el.value=n.body
 const length=()=>count.textContent=num(el.value.length,0)+' / 12,000'
 length()
 save.textContent=n.updated?'Saved on this Mac · '+stamp(n.updated)+' IST':'Autosaves on this Mac'
 el.oninput=async()=>{
   length()
   const seq=++revision,body=el.value
   save.textContent='Saving…'
   try{
     const result=await api('notes',{action:'save',id,label,body})
     if(seq!==revision)return
     S.noted=S.noted.filter(k=>k!==id)
     if(result.updated)S.noted.push(id)
     save.textContent=result.updated?'Saved on this Mac · '+stamp(result.updated)+' IST':'Empty note removed'
   }catch(e){if(seq===revision){save.textContent='Save failed · '+e.message;toast(save.textContent,true)}}
 }
 el.focus()
 el.selectionStart=el.selectionEnd=el.value.length
}
function addPrompts(){
 const el=$('viewText')
 const block=(el.value?'\n\n':'')+'I expect \n\nMy reasons are \n\nI would change my view if \n\nI will review this on '
 if(el.value.length+block.length>el.maxLength)throw new Error('Not enough space for prompts.')
 const j=el.value.length+(el.value?2:0)+9
 el.value+=block;el.focus();el.setSelectionRange(j,j);el.oninput()
}
