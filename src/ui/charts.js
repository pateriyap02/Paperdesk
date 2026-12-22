'use strict';
let bars=[], chartId='', chartSec=900, mode='candle', average=true, fetchAt=0, loadingBars=false, barError=''
let savedRange,observed=false,barRequest=0
const $=id=>document.getElementById(id)
const teal='#32d6af', red='#ff727c', grid='#242c36', muted='#8593a5', gold='#efb861'
function surface(canvas){
 const w=canvas.clientWidth,h=canvas.clientHeight,scale=window.devicePixelRatio||1
 if(!w||!h)return []
 canvas.width=w*scale;canvas.height=h*scale
 const c=canvas.getContext('2d')
 c.scale(scale,scale)
 c.font='11px -apple-system, BlinkMacSystemFont, sans-serif'
 c.textBaseline='middle'
 return [c,w,h]
}
function line(c,x,y,a,b,color,width=1){
 c.beginPath();c.strokeStyle=color;c.lineWidth=width;c.moveTo(x,y);c.lineTo(a,b);c.stroke()
}
function path(c,pts,color,bottom){
 if(!pts.length)return
 c.beginPath()
 pts.forEach(([x,y],i)=>i?c.lineTo(x,y):c.moveTo(x,y))
 c.strokeStyle=color;c.lineJoin='round';c.lineWidth=1.6;c.stroke()
 if(bottom){
   const fill=c.createLinearGradient(0,0,0,bottom);fill.addColorStop(0,color+'48');fill.addColorStop(1,color+'04')
   c.lineTo(pts[pts.length-1][0],bottom);c.lineTo(pts[0][0],bottom);c.closePath();c.fillStyle=fill;c.fill()
 }
}
async function getBars(reset=false){
 if(!S||tab!=='terminal')return
 const i=selected(),id=i.id+'|'+chartSec+'|'+S.connected.includes(i.src)+'|'+!!i.publicView
 if(id!==chartId||reset){
   chartId=id;bars=[];observed=false;fetchAt=0;loadingBars=false;barError=''
 }
 if(!loadingBars&&Date.now()>fetchAt){
   const request=++barRequest
   loadingBars=true;paint()
   try{
     let rows=await api('chart',{key:i.id,sec:chartSec})
     if(id!==chartId||request!==barRequest)return
     const unique=new Map(rows.filter(([t,o,h,l,c])=>Number.isFinite(t)&&[o,h,l,c].every(Number.isFinite)).map(b=>[Math.floor(b[0]),b]))
     if(!unique.size)throw Error('No usable candles for this contract.')
     bars=[...unique.values()].sort((a,b)=>a[0]-b[0]);observed=false;barError=''
     fetchAt=Date.now()+60000
   }catch(e){
     if(id!==chartId||request!==barRequest)return
     barError=e.message
     fetchAt=Date.now()+(!S.connected.includes(i.src)||barError.includes('400')?300000:barError.includes('Wait a moment')?700:30000)
   }finally{if(request===barRequest)loadingBars=false}
 }
 paint()
}
let marketChart,series,volume,sma,midLine,paintId,rendered,hoverTime,lastTick
function showBar(){
 const last=(hoverTime&&bars.find(b=>b[0]===hoverTime))||bars.at(-1)
 if(!last){$('hint').innerHTML='';return}
 $('hint').innerHTML=['O','H','L','C'].map((a,j)=>`<span>${a} <b class="${last[4]>=last[1]?'up':'down'}">${price(last[j+1],selected(),false)}</b></span>`).join('')+(last[5]>0?`<span>Vol ${compact(last[5])}</span>`:'')
}
function recentBars(){
 const n=bars.length
 if(marketChart&&n)marketChart.timeScale().setVisibleLogicalRange({from:Math.max(-1,n-86),to:n+2})
}
function paint(){
 if(!S||tab!=='terminal'||!$('chart').clientWidth||!window.LightweightCharts)return
 const i=selected(),q=i.quote,L=window.LightweightCharts
 const id=chartId+'|'+mode
 if(paintId!==id){
   const range=paintId?.split('|').slice(0,-1).join('|')===chartId?marketChart.timeScale().getVisibleLogicalRange():null
   marketChart?.remove()
   rendered=hoverTime=midLine=lastTick=null
   marketChart=L.createChart($('chart'),{
     autoSize:true,layout:{background:{color:'transparent'},textColor:muted,fontSize:11,attributionLogo:true},
     grid:{vertLines:{color:grid},horzLines:{color:grid}},
     localization:{timeFormatter:t=>stamp(t)+' IST',priceFormatter:p=>price(p,i,false)},
     timeScale:{timeVisible:chartSec<86400,secondsVisible:false,rightOffset:3,tickMarkFormatter:(t,type)=>stamp(t,type<3?'date':'hm')},
     rightPriceScale:{borderVisible:false,scaleMargins:{top:.14,bottom:.23}},
     crosshair:{mode:L.CrosshairMode.Normal}
   })
   marketChart.subscribeCrosshairMove(p=>{hoverTime=p.time;showBar()})
   series=mode==='candle'?marketChart.addSeries(L.CandlestickSeries,{upColor:teal,downColor:red,wickUpColor:teal,wickDownColor:red,borderVisible:false}):marketChart.addSeries(L.LineSeries,{color:teal,lineWidth:2})
   sma=marketChart.addSeries(L.LineSeries,{color:gold,lineWidth:1,lastValueVisible:false,priceLineVisible:false})
   volume=marketChart.addSeries(L.HistogramSeries,{priceScaleId:'volume',priceFormat:{type:'volume'},lastValueVisible:false,priceLineVisible:false})
   volume.priceScale().applyOptions({scaleMargins:{top:.81,bottom:0}})
   paintId=id
   savedRange=range
 }
 if(!bars.length&&barError&&i.src==='Angel One'&&freshness(i).live){
   observed=true
   const stamp=Math.floor((q.ts+19800)/chartSec)*chartSec-19800
   bars=[[stamp,q.p,q.p,q.p,q.p,null]]
 }
 if(!bars.length){
   if(rendered){for(const s of [series,sma,volume])s.setData([]);rendered=null;lastTick=null}
   if(midLine){series.removePriceLine(midLine);midLine=null}
   $('chartmsg').className='';$('hint').innerHTML=''
   renderLive($('chartmsg'),`${icon('chart-candlestick',30)}<span>${esc(barError||'Loading candles…')}</span>${barError?button(S.connected.includes(i.src)?'retry':'feeds',S.connected.includes(i.src)?'Retry':'Data feeds'):''}`)
   return
 }
 $('chartmsg').className=barError?'historyNote':''
 $('chartmsg').innerHTML=barError?(observed?'Observed quotes only · history unavailable':'History refresh failed · retrying'):''
 const quoteOnly=['Kraken','Alpaca','Deriv'].includes(i.src)
 const live=q&&freshness(i).live
 const changed=live&&(q.ts!==lastTick?.ts||q.p!==lastTick?.p||rendered!==bars)
 const mid=quoteOnly&&live?q.p:null
 if(mid){
   if(!midLine)midLine=series.createPriceLine({price:mid,color:gold,lineWidth:1,title:'Mid'})
   else if(changed)midLine.applyOptions({price:mid})
 }else if(midLine){series.removePriceLine(midLine);midLine=null;lastTick=null}
 let tick=false
 if(changed&&!quoteOnly){
   const [t,o,hi,lo,cl,v]=bars.at(-1),start=t+Math.floor((q.ts-t)/chartSec)*chartSec
   if(start===t){bars[bars.length-1]=[t,o,Math.max(hi,q.p),Math.min(lo,q.p),q.p,v];tick=true}
   else if(start>t&&(observed||q.ts-t<chartSec*2&&chartSec<86400)){bars.push([start,q.p,q.p,q.p,q.p,0]);tick=true}
 }
 if(changed)lastTick=q
 const candle=([time,open,high,low,close])=>mode==='candle'?{time,open,high,low,close}:{time,value:close}
 const hist=([time,o,h,l,c,v])=>({time,value:v||0,color:(c>=o?teal:red)+'65'})
 const avg=(b,j)=>({time:b[0],value:bars.slice(j-19,j+1).reduce((a,row)=>a+row[4],0)/20})
 if(rendered!==bars){
   const range=savedRange||(rendered&&marketChart.timeScale().getVisibleLogicalRange())
   savedRange=null
   series.setData(bars.map(candle));volume.setData(bars.map(hist));sma.setData(bars.slice(19).map((b,j)=>avg(b,j+19)))
   if(range&&!observed&&range.from<bars.length&&range.to>0)marketChart.timeScale().setVisibleLogicalRange(range)
   else recentBars()
   rendered=bars
 }else if(tick){
   series.update(candle(bars.at(-1)));volume.update(hist(bars.at(-1)))
   if(bars.length>=20)sma.update(avg(bars.at(-1),bars.length-1))
 }
 if(sma.options().visible!==average)sma.applyOptions({visible:average})
 showBar()
}
$('chart').ondblclick=recentBars
window.onresize=()=>{if(S){if(tab==='terminal')paint();else drawReport()}}
