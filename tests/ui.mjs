// Pure JavaScript view/IPC test. Synthetic DOM and an offline worker in a temp directory.
import vm from 'node:vm'
import {spawn} from 'node:child_process'
import {createInterface} from 'node:readline'
import {readFileSync,existsSync} from 'node:fs'
import assert from 'node:assert/strict'
const py=spawn('/usr/bin/python3',['-u','-B','-c',`
import sys,json,tempfile
from pathlib import Path
sys.path.insert(0,'Paperdesk.app/Contents/Resources')
from worker import Worker
from markets import angel_time,quote,DEFAULT
from unittest.mock import patch
with tempfile.TemporaryDirectory() as d,patch('time.time',return_value=angel_time('21-Dec-2026 10:05:00')):
    w=Worker(Path('Paperdesk.app/Contents/Resources'),Path(d))
    w.book.fx=dict(rate=84,date='2026-12-21')
    w.ingest({DEFAULT:quote(46000,angel_time('21-Dec-2026 10:05:00'),source='Coinbase')})
    for line in sys.stdin:
        msg=json.loads(line)
        try:
            result=[] if msg['op']=='chart' else w.handle(msg)
            print(json.dumps(dict(result=result),allow_nan=False))
        except Exception as e:print(json.dumps(dict(error=str(e))))
`],{stdio:['pipe','pipe','inherit']})
const queue=[]
createInterface({input:py.stdout}).on('line',l=>{
 const data=JSON.parse(l),[ok,bad]=queue.shift()
 if(data.error)bad(new Error(data.error));else ok(data.result)
})
const send=obj=>new Promise((resolve,reject)=>{
 queue.push([resolve,reject])
 py.stdin.write(JSON.stringify(obj)+'\n')
})
const fake=()=>({dataset:{},value:'',focus(){},classList:{contains(){return false},remove(){}},querySelectorAll(){return []},querySelector(){return null},style:{},clientWidth:0,clientHeight:0})
const nodes={}
const doc={getElementById:k=>nodes[k]??=fake(),addEventListener(){},querySelectorAll(){return []}}
const ctx=vm.createContext({document:doc,window:{webkit:{messageHandlers:{desk:{postMessage:send}}}},setTimeout(){},clearTimeout(){},console})
const run=s=>vm.runInContext(s,ctx)
try{
 for(let file of ['icons','logos','brands','live-dom','charts','chain','lists','notes','experiment','reports','options','manual','cloud','app']){
   const text=readFileSync('Paperdesk.app/Contents/Resources/ui/'+file+'.js','utf-8')
   run(text.replace(/\npoll\(\)\s*$/,'\n'))
 }
 await run('sync()')
 assert.match(nodes.instrument.innerHTML,/BTC\/USD/)
 const assets=run('logoAssets')
 for(const id of new Set(Object.values(assets))){
    assert.match(id,/^[vx]\d+$/)
    assert.ok(existsSync('Paperdesk.app/Contents/Resources/ui/logos/'+id+'.svg'),id)
 }
 const containsMark=(html,key)=>{
    assert.ok(assets[key],key)
    assert.ok(html.includes('src="logos/'+assets[key]+'.svg"'),key)
 }
 for(const area of ['instrument','order','symbols'])containsMark(nodes[area].innerHTML,'COIN:BTC')
 for(const sym of ['HDFCBANK','RELIANCE','NIFTY','NIFTYBEES'])containsMark(nodes.symbols.innerHTML,'IN:'+sym)
 containsMark(run("logo({ex:'US',sym:'AAPL'})"),'US:AAPL')
 containsMark(run("logo({ex:'BSE',sym:'TCS'})"),'IN:TCS')
 containsMark(run("logo({key:'NFO:RELIANCE29DEC26FUT'})"),'IN:RELIANCE')
 containsMark(run("logo({key:'BFO:BAJAJ-AUTO26DEC11000CE'})"),'IN:BAJAJ-AUTO')
 assert.doesNotMatch(run("logo({ex:'US',sym:'RELIANCE'})"),/<img/)
 assert.doesNotMatch(run("logo({ex:'NSE',sym:'<unlisted>'})"),/<img|<un/)
 await run("find();$('query').value='TCS';group='F&O';search()")
 containsMark(nodes.results.innerHTML,'IN:TCS')
 run('closeDialog()')
 await run("act('place','',{})")
 assert.match(nodes.dockrows.innerHTML,/Exits/)
 assert.match(nodes.dockrows.innerHTML,/position:/)
 await run("editNote(JSON.stringify(['holding:COIN:BTC-USD','Bitcoin']))")
 nodes.viewText.value='Test <b> &\nआकलन'
 await nodes.viewText.oninput()
 assert.match(nodes.saveStatus.textContent,/Saved on this Mac/)
 await run('sync()')
 await run('journal()')
 assert.match(nodes.entries.innerHTML,/Test &lt;b&gt; &amp;/)
 await run("editNote(JSON.stringify(['holding:COIN:BTC-USD','Bitcoin']))")
 assert.equal(nodes.viewText.value,'Test <b> &\nआकलन')
 run('closeDialog()')
 for(const area of ['dockrows','toast'])containsMark(nodes[area].innerHTML,'COIN:BTC')
 containsMark(run("records('fills')"),'COIN:BTC')
 await run("act('nav','chain')")
 containsMark(nodes.selectors.innerHTML,'IN:NIFTY')
 await run("chainAction('underlyings')")
 containsMark(nodes.rootsList.innerHTML,'IN:TCS')
 run("$('rootsQuery').value='BANKNIF';$('rootsQuery').oninput()")
 containsMark(nodes.rootsList.innerHTML,'IN:BANKNIFTY')
 assert.doesNotMatch(nodes.rootsList.innerHTML,/RELIANCE/)
 await run("chainAction('root','TCS')")
 containsMark(nodes.selectors.innerHTML,'IN:TCS')
 await run("chainAction('root','NIFTY')")
 assert.match(nodes.summary.innerHTML,/0.923/)
 assert.match(nodes.chainScroll.innerHTML,/25,750/)
 const result=run('Object.keys(presets)')
 for(const name of result){
    ctx.name=name
    await run("template=name;chainAction('replace')")
    assert.ok(run('S.chain.basket.payoff'),name)
    assert.equal(run('S.chain.basket.ready'),false)
    assert.equal(run('rawLegs().length'),run('presets[template].length'))
    containsMark(nodes.legs.innerHTML,'IN:NIFTY')
 }
 await run("basketOp('save',{name:'Chain icon test'});")
 await run("chainAction('library')")
 containsMark(nodes.dialog.innerHTML,'IN:NIFTY')
 run("closeDialog()")
 await run("chainAction('panel','Greeks')")
 assert.match(nodes.chainScroll.innerHTML,/Delta/)
 await run("chainAction('panel','Futures')")
 assert.match(nodes.chainScroll.innerHTML,/NIFTY29DEC26FUT/)
 containsMark(nodes.chainScroll.innerHTML,'IN:NIFTY')
 await run("act('nav','portfolio')")
 assert.match(nodes.page.innerHTML,/Exposure/)
 containsMark(nodes.page.innerHTML,'COIN:BTC')
 for(const view of ['Return','Drawdown','P&L','Value']){
   ctx.view=view
   run("reportAction('mode',view)")
   assert.ok(run('chartSeries().length'))
 }
 run("reportAction('group','Symbol');reportAction('filter','COIN:BTC-USD')")
 assert.match(nodes.page.innerHTML,/Clear filter/)
 assert.match(nodes.page.innerHTML,/Add holding/)
 const fd=await send({op:'manual',action:'add',kind:'FD',cost:1000,name:'Bank <FD>',rate:8,start:'2026-12-21',maturity:'2027-12-21',frequency:'Quarterly'})
 const bond=await send({op:'manual',action:'add',kind:'Bond',qty:2,cost:950,mark:980,face:1000,name:'Bond',rate:7,start:'2026-12-21',maturity:'2030-12-21'})
 const art=await send({op:'manual',action:'add',kind:'Other',name:'<Art>',category:'__proto__',qty:1,cost:100,mark:200,start:'2026-12-21'})
 ctx.manualKey=fd.key
 run("reportAction('group','Asset')")
 await run('sync()')
 assert.match(nodes.page.innerHTML,/Bank &lt;FD&gt;/)
 assert.match(nodes.page.innerHTML,/&lt;Art&gt;/)
 assert.match(nodes.page.innerHTML,/Maturity schedule/)
 assert.doesNotMatch(nodes.page.innerHTML,/NaN|undefined/)
 await run("act('manual-view',manualKey)")
 assert.match(nodes.dialog.innerHTML,/Projected maturity/)
 assert.match(nodes.dialog.innerHTML,/1,082.43/)
 await run("act('manual-activity')")
 assert.match(nodes.page.innerHTML,/Bank &lt;FD&gt;/)
 assert.match(nodes.page.innerHTML,/Added/)
 assert.equal(run('S.manualEvents.length'),3)
 assert.ok(run("!S.items[manualKey]"))
 await run("act('nav','analytics');")
 await run("reportAction('risk','Risk lab')")
 assert.match(nodes.page.innerHTML,/Manual holdings|manual holdings/)
 assert.match(nodes.page.innerHTML,/__proto__/)
 assert.doesNotMatch(nodes.page.innerHTML,/NaN/)
 await run("reportAction('risk','Overview')")
 for(const entry of [fd,art,bond])await send({op:'manual',action:'void',key:entry.key,version:1})
 run("activity='orders'")
 await run("act('nav','analytics')")
 assert.match(nodes.page.innerHTML,/Sharpe/)
 containsMark(nodes.page.innerHTML,'IN:NIFTY')
 let plotted=0
 const context2d={
   scale(){},clearRect(){},fillText(){},beginPath(){},stroke(){plotted++},moveTo(){},lineTo(){},closePath(){},
   fill(){},arc(){},fillRect(){plotted++},setLineDash(){},createLinearGradient(){return {addColorStop(){}}},
   save(){},restore(){},rect(){},clip(){}
 }
 for(const id of ['fan','probability','scatter','distribution']){
   Object.assign(doc.getElementById(id),{clientWidth:570,clientHeight:260,getContext:()=>context2d})
 }
 await run("reportAction('risk','Monte Carlo')")
 assert.ok(plotted>2000)
 for(const id of ['fan','probability','scatter','distribution']){
   nodes[id].onmousemove({offsetX:200,offsetY:110})
   assert.equal(nodes[id+'Tip'].hidden,false)
   assert.ok(nodes[id+'Tip'].innerHTML.length)
   nodes[id].onmouseleave()
   assert.equal(nodes[id+'Tip'].hidden,true)
 }
 assert.match(nodes.page.innerHTML,/Expected shortfall/)
 assert.match(nodes.page.innerHTML,/Goal sensitivity/)
 assert.match(nodes.page.innerHTML,/Return vs. worst drawdown/)
 run("experimentAction('pin');experimentAction('preset','10,30');experimentAction('count','500')")
 assert.match(nodes.page.innerHTML,/Compare runs/)
 assert.equal(run("simulation().pairs.length"),500)
 assert.ok(run("simulation().hit>=simulation().goal"))
 assert.ok(run("simulation().chances.every((r,i,x)=>!i||(r[2]>=x[i-1][2]&&r[4]>=x[i-1][4]))"))
 assert.ok(run("simulation().samples.every(p=>p.at(-1)[0]===90)"))
 assert.ok(run("simulate({...scenario,drift:0,vol:0},[],15).threshold===0"))
 run("experimentAction('focus','7');experimentAction('hist','Drawdown');experimentAction('paths','Paths')")
 assert.equal(run("simulation().bands.at(-1)[0]"),7)
 run("experimentAction('unpin');experimentAction('reset')")
 assert.equal(run("simulation().bands.at(-1)[0]"),90)
 run("reportAction('days','365D')")
 assert.equal(run("simulation().bands.at(-1)[0]"),365)
 assert.ok(run("simulation().es95>=simulation().var95"))
 assert.ok(run("simulation().bands.every(([,a,b,c,d,e])=>a<=b&&b<=c&&c<=d&&d<=e)"))
 assert.equal(run("simulate({...scenario,vol:0,drift:0},[],25).loss"),0)
 assert.ok(run("Math.abs(simulate({...scenario,vol:0,drift:10},[],25).paths[0]-1.1)<1e-10"))
 assert.equal(run("simulate({...scenario,source:'History'},[],25)"),null)
 assert.equal(run("simulate({...scenario,source:'History'},Array(20).fill(-.01),25).loss"),1)
 assert.throws(()=>run("reportAction('source','History')"),/20 completed/)
 await run("reportAction('source','Holdings')")
 run("S.risk={observations:30,gross:S.account.nav/2,returns:Array(30).fill(-.01)};pageView()")
 assert.match(nodes.page.innerHTML,/matched returns/)
 assert.ok(run("Math.abs(simulation().paths[0]-.995**365)<1e-10"))
 await run("reportAction('source','Scenario')")
 await run("reportAction('risk','Risk lab')")
 assert.match(nodes.page.innerHTML,/Risk lab/)
 assert.match(nodes.page.innerHTML,/Mark and currency shocks/)
 await run("reportAction('risk','Ratios')")
 assert.match(nodes.page.innerHTML,/Sortino/)
 await run("act('nav','terminal')")
 await run("act('lists')")
 assert.match(nodes.dialog.innerHTML,/Indian equities/)
 await run("listAction('switch',4)")
 assert.match(nodes.symbols.innerHTML,/NZD\/USD/)
 assert.match(nodes.symbols.innerHTML,/Deriv/)
 await run("pick('TD:NZD/USD')")
 assert.match(nodes.instrument.innerHTML,/Deriv mid/)
 await run("listAction('switch',5)")
 assert.match(nodes.listTitle.innerHTML,/Crypto/)
 await run("listAction('switch',6)")
 assert.match(nodes.listTitle.innerHTML,/Live FX/)
 assert.match(nodes.symbols.innerHTML,/Kraken/)
 await run("pick('KFX:EUR/USD')")
 assert.match(nodes.instrument.innerHTML,/Kraken mid/)
 run(`fields.qty='123'
   applyLive({items:{[active]:{...selected(),reason:'',quote:{p:1.123455,ts:S.now,seen:S.now,bid:1.12345,ask:1.12346,stream:true,receivedMs:Date.now()-6}}},
     connected:['Kraken'],now:S.now,revision:S.revision+1})
   showLatency(true)`)
 assert.equal(run('fields.qty'),'123')
 assert.match(nodes.liveQuote.innerHTML,/1\.123455/)
 assert.match(nodes.latency.textContent,/Local · \d+ ms/)
 await run("act('feeds')")
 assert.match(nodes.latencyStats.textContent,/P95/)
 assert.match(nodes.dialog.innerHTML,/Alpaca Secret Key/)
 assert.doesNotMatch(nodes.dialog.innerHTML,/OANDA/)
 assert.match(nodes.dialog.innerHTML,/Deriv/)
 assert.match(nodes.dialog.innerHTML,/no account or API key/)
 assert.match(nodes.dialog.innerHTML,/Save & connect/)
 assert.match(nodes.dialog.innerHTML,/credentials\.rtf/)
 assert.doesNotMatch(nodes.dialog.innerHTML,/Twelve Data/)
 run("closeDialog()")
 await run("act('nav','activity')")
 assert.match(nodes.page.innerHTML,/BTC\/USD/)
 containsMark(nodes.page.innerHTML,'COIN:BTC')
 await run("act('cloud')")
 assert.match(nodes.dialog.innerHTML,/Continue with Google/)
 assert.equal(run("derivativeRisk()"),'')
 assert.ok(run("Math.abs(fairValue(100,100,365,.2,.05,'CE',false).value-10.45058)<.0001"))
 assert.ok(run("Math.abs(fairValue(100,100,365,.2,.05,'PE',false).value-5.57353)<.0001"))
 assert.ok(run("Math.abs(fairValue(100,100,365,.2,.05,'CE',true).value-7.57708)<.0001"))
 assert.equal(run("fairValue(110,100,0,.2,.05,'CE',false).value"),10)
 run(`S.items.test={sym:'NIFTY',ex:'NFO',form:'Option',strike:100,cp:'CE',mult:50,expiry:'2027-12-21'}
 S.account.rows=[{key:'test',qty:-1,avg:12,mult:50,pnl:0}]
 S.models.test={underlying:100,days:365,iv:20,mark:12}
 $('bsS').value='100';$('bsV').value='20';$('bsR').value='5';$('bsT').value='365'
 valuation('test')`)
 assert.match(nodes.dialog.innerHTML,/Black–Scholes/)
 assert.match(nodes.bsOutput.innerHTML,/₹10.45/)
 assert.match(nodes.bsOutput.innerHTML,/₹77.47/)
 assert.match(run('derivativeRisk()'),/F&amp;O analytics/)
 console.log('Bundled UI, worker, simulated fill, F&O views, '+result.length+' templates and reports passed')
}finally{py.stdin.end()}
