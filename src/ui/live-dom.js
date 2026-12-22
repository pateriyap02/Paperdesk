'use strict'

// WebKit needs the original button from press through release. Reconcile the
// live views in place, including the text inside buttons that display prices.
// An action for a different instrument must always get a new target.
function updateLiveNode(current,next){
 if(current.isEqualNode(next))return
 if(current.nodeType!==next.nodeType||current.nodeName!==next.nodeName){
   current.replaceWith(next)
   return
 }
 if(current.nodeType!==1){
   current.nodeValue=next.nodeValue
   return
 }
 if(current.id!==next.id||current.dataset.act!==next.dataset.act||
    current.dataset.val!==next.dataset.val||current.dataset.key!==next.dataset.key){
   current.replaceWith(next)
   return
 }
 for(const name of current.getAttributeNames()){
   if(current.localName==='canvas'&&(name==='width'||name==='height'))continue
   if(!next.hasAttribute(name))current.removeAttribute(name)
 }
 for(const attr of next.attributes){
   if(current.getAttribute(attr.name)!==attr.value)current.setAttribute(attr.name,attr.value)
 }
 if(current.localName==='input'&&current.type==='range'&&current.value!==next.value)current.value=next.value
 updateLiveChildren(current,next)
}
function updateLiveChildren(parent,source){
 let old=parent.firstChild,fresh=source.firstChild
 while(old&&fresh){
   const after=old.nextSibling,following=fresh.nextSibling
   updateLiveNode(old,fresh)
   old=after;fresh=following
 }
 while(old){
   const after=old.nextSibling
   old.remove()
   old=after
 }
 while(fresh){
   const following=fresh.nextSibling
   parent.appendChild(fresh)
   fresh=following
 }
}
function renderLive(target,html){
 // Initial mount (also used by the headless string renderer).
 if(!target.firstChild){
   target.innerHTML=html
   return
 }
 const draft=document.createElement('template')
 draft.innerHTML=html
 updateLiveChildren(target,draft.content)
}
function renderLiveRow(row,html){
 const draft=document.createElement('template')
 draft.innerHTML=html
 updateLiveNode(row,draft.content.firstElementChild)
}
