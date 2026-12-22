'use strict';
// The asset table is local. A symbol can mean different things on each market.
const missingMarks=new Set()
document.addEventListener('error',e=>{
 const img=e.target
 if(!img.matches?.('.token img'))return
 missingMarks.add(img.getAttribute('src'))
 img.remove()
},true)

function markFor(row){
 if(row.manual)return {id:row.key, glyph:row.ex==='FD'?'landmark':row.ex==='Bond'?'scroll-text':'briefcase-business'}
 const key=row.key||row.id||''
 const item=S?.items?.[key]||row
 const [segment,code='']=key.split(':')
 const sym=(item.sym||code).toUpperCase()
 const ex=item.ex||(segment==='TD'?(sym.includes('/')?'FX':'US'):segment)
 let root=item.root||S?.symbolRoots?.[key]
 if(!root&&['NFO','BFO'].includes(ex)){
   // Older closed contracts may have disappeared from the current master.
   root=code.replace(/\d{2}(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)(?:\d{2})?(?:FUT|[\d.]+[CP]E)$/,'')
 }
 let name=(root||sym).trim().toUpperCase(),market='',glyph=''
 if(ex==='COIN'){market='COIN';name=name.split(/[/-]/)[0]}
 else if(ex==='US')market='US'
 else if(ex==='FX'||ex==='CDS')glyph=item.asset==='Bonds'?'landmark':'globe'
 else if(['MCX','NCO','NCDEX','METAL','WORLD'].includes(ex))glyph='coins'
 else if(item.asset==='Bonds')glyph='landmark'
 else if(['NSE','BSE','NFO','BFO'].includes(ex)){
   market='IN'
   if(!root)name=name.replace(/-(EQ|BE|BZ|SM|ST)$/,'')
   if(item.asset==='Index'){
     name=name.replace(/\s/g,'')
     if(name==='NIFTY50')name='NIFTY'
     glyph='chart-no-axes-combined'
   }
 }
 const id=market+':'+name
 return {id,asset:logoAssets[id],coin:market==='COIN',glyph,initials:Array.from(name).slice(0,2).join('')||'·'}
}
function logo(row,mini=false){
 const {asset,coin,glyph,initials}=markFor(row)
 const path=asset?'logos/'+asset+'.svg':''
 const img=path&&!missingMarks.has(path)?`<img class="${asset.startsWith('x')?'fixed':''}" src="${path}" alt="" draggable="false">`:''
 return `<span class="token${coin?' coin':''}${mini?' mini':''}" aria-hidden="true">${glyph?icon(glyph,mini?13:16):esc(initials)}${img}</span>`
}
const withLogo=(r,label)=>`<span class="withLogo">${logo(r,true)}<span>${label}</span></span>`
function logoStack(keys){
 const seen=new Set(),images=[]
 for(const key of keys){
   const id=markFor({key}).id
   if(seen.has(id))continue
   seen.add(id)
   if(images.length<3)images.push(logo({key},true))
 }
 return `<span class="logoStack">${images.join('')}</span>`
}
