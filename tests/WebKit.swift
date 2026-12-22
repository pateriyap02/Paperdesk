// Offline integration test. A separate, off-screen WebKit instance loads the packaged UI with synthetic IPC data.
import AppKit
import WebKit
final class Fixture: NSObject, WKScriptMessageHandlerWithReply {
    let state: [String:Any]
    init(_ data: Data) { state = try! JSONSerialization.jsonObject(with:data) as! [String:Any] }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage, replyHandler: @escaping (Any?,String?)->Void) {
        let op = (message.body as? [String:Any])?["op"] as? String
        switch op {
        case "state": replyHandler(state[(message.body as? [String:Any])?["tab"] as? String ?? "terminal"],nil)
        case "manual":
            let body=message.body as! [String:Any]
            if body["kind"] as? String=="FD" && body["cost"] as? String=="100000" && body["frequency"] as? String=="Quarterly" && body["name"] as? String=="Deposit" && body["action"] as? String=="add" {
                replyHandler(state["preview"],nil)
            } else { replyHandler(nil,"Unexpected manual request") }
        case "chart":
            let bars = (0..<100).map { j -> [Int] in
                let p = j+90
                return [1797849600+j*900, p, p+3, p-2, p+1, j*50]
            }
            replyHandler(bars,nil)
        case "place": replyHandler(nil,"Fixture rejected order")
        case "live": DispatchQueue.main.asyncAfter(deadline:.now()+2){replyHandler([:],nil)}
        case "cloud": replyHandler(["pending":false],nil)
        default: replyHandler(nil,"Unexpected operation")
        }
    }
}
let app=NSApplication.shared
app.setActivationPolicy(.prohibited)
let config=WKWebViewConfiguration()
config.websiteDataStore = .nonPersistent()
let fixture=Fixture(FileHandle.standardInput.readDataToEndOfFile())
config.userContentController.addScriptMessageHandler(fixture,contentWorld:.page,name:"desk")
config.userContentController.addUserScript(WKUserScript(source:"window.faults=[];window.onerror=msg=>faults.push(msg);window.onunhandledrejection=e=>faults.push(String(e.reason))",injectionTime:.atDocumentStart,forMainFrameOnly:true))
let view=WKWebView(frame:NSRect(x:0,y:0,width:1440,height:870),configuration:config)
let dir=URL(fileURLWithPath:FileManager.default.currentDirectoryPath+"/Paperdesk.app/Contents/Resources/ui",isDirectory:true)
view.loadFileURL(dir.appendingPathComponent("index.html"),allowingReadAccessTo:dir)
let check="""
if (faults.length) throw Error(faults.join(' / '))
if (!window.LightweightCharts || !document.querySelector('#chart canvas') || series.data().length!==100 || sma.data().length!==81) throw Error('Missing series')
const control=(parent,action)=>$(parent).querySelector('button[data-act="'+action+'"]')
const atCenter=btn=>{
    const r=btn.getBoundingClientRect()
    return document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.closest('button')===btn
}
// Hold the same target across a refresh, as WebKit must do for a native click.
const steady=async (btn,refresh)=>{
    const {act,val}=btn.dataset
    btn.focus()
    btn.dispatchEvent(new PointerEvent('pointerdown',{pointerId:1,buttons:1,bubbles:true}))
    await refresh()
    if(!btn.isConnected || btn.dataset.act!==act || btn.dataset.val!==val)throw Error('Replaced button during press: '+act)
    if(document.activeElement!==btn)throw Error('Lost focus during refresh: '+act)
    btn.dispatchEvent(new PointerEvent('pointerup',{pointerId:1,bubbles:true}))
    return btn
}
const nav=control('nav','nav'),gear=control('summary','settings'),ticker=control('symbols','pick')
const dockButton=control('dockrows','protect')
const modeButton=await steady(control('tools','mode'),sync)
if(![nav,gear,ticker,dockButton].every(btn=>btn.isConnected))throw Error('Replaced terminal controls')
if(!atCenter(modeButton))throw Error('Chart control covered')
if(series.seriesType()!=='Candlestick')throw Error('Action on pointerdown')
modeButton.click()
if (series.seriesType()!=='Line' || series.data().length!==100) throw Error('Line mode')
await act('ma')
if (sma.options().visible) throw Error('SMA toggle')
const oldSummary=$('summary').textContent
await steady(gear,()=>{S.account.nav+=400;summaryView()})
if(oldSummary===$('summary').textContent)throw Error('Summary stopped updating')
selected().reason=''
estimate()
const place=control('submit','place')
if(!place||place.disabled)throw Error('Missing order control')
await act('place','',place).then(()=>{throw Error('Expected order failure')},err=>{
    if(!String(err).includes('Fixture rejected order'))throw err
})
if(!place.isConnected||place.disabled||busy)throw Error('Rejected order left submit stuck')
toast('Order update')
if(!atCenter(place))throw Error('Order button covered')
await act('cloud')
if (!$('dialog').textContent.includes('Continue with Google')) throw Error('Cloud panel')
await steady(control('dialog','drive'),cloudPanel)
valuation('test')
if (!$('bsOutput').textContent.includes('Gross P&L') || !document.querySelector('.heat td')) throw Error('Valuation panel')
$('bsS').value='110'
$('bsS').dispatchEvent(new Event('input'))
if (!$('bsOutput').textContent.includes('₹17.66')) throw Error('Repricing '+$('bsOutput').textContent)
closeDialog()
await act('nav','chain')
const chain=S.chain
const quoteButton=control('chainScroll','pick'),buy=control('chainScroll','fo-buy')
const contract=chain.rows.flatMap(r=>[r.CE,r.PE]).find(i=>i?.key===quoteButton.dataset.val)
const newPrice=(contract.q.p||0)+5
await steady(buy,()=>{contract.q.p=newPrice;chainTable(chain,false)})
if(!quoteButton.isConnected||quoteButton.textContent!==quotePx(newPrice,chain))throw Error('Option price failed to update in place')
const oldKey=buy.dataset.val
contract.key='different-contract'
chainTable(chain,false)
if(buy.isConnected||buy.dataset.val!==oldKey)throw Error('Retargeted order control to a different contract')
control('chainTabs','fo-panel').parentElement.querySelector('[data-val="Futures"]').click()
await steady(control('chainScroll','fo-sell'),()=>{chain.futures[0].q.p=123;chainTable(chain,false)})
chain.basket.rows=[{key:'test',sym:'TEST',qty:1,side:'Buy',p:10,ccy:'INR'}]
chain.basket.ready=true
basketView(chain)
await steady(control('legs','fo-remove'),()=>{chain.basket.rows[0].qty=2;basketView(chain)})
const review=await steady(control('basketActions','fo-review'),()=>basketView(chain))
chain.basket.ready=false
basketView(chain)
if(!review.disabled)throw Error('Stale quote failed to disable review')
review.click()
if(modal)throw Error('Disabled review fired')
await act('nav','portfolio')
if (!document.querySelector('[data-act="manual-add"]') || !$('page').textContent.includes('Maturity schedule')) throw Error('Manual holdings missing')
const addButton=await steady(control('page','manual-add'),sync)
if(!atCenter(addButton))throw Error('Add holding covered')
const range=$('page').querySelector('[data-act="report-range"][data-val="All"]')
await steady(range,()=>{S.account.nav++;pageView()})
range.click()
if(chartRange!=='All'||!addButton.isConnected)throw Error('Portfolio filter click')
if(modal)throw Error('Opened before click')
addButton.click()
const form=$('manualForm')
for(const [k,v] of Object.entries({name:'Deposit',cost:100000,rate:8,start:'2025-01-01',maturity:'2026-01-01'}))form.elements.namedItem(k).value=v
form.dispatchEvent(new Event('input'))
await new Promise(resolve=>setTimeout(resolve,130))
const save=document.querySelector('[data-act="manual-save"]')
if(save.disabled || !$('manualPreview').textContent.includes('1,08,243.22')) throw Error('FD preview '+$('manualPreview').textContent)
form.elements.maturity.dispatchEvent(new Event('change',{bubbles:true}))
if(save.disabled)throw Error('Date blur swallowed submit')
save.click()
await new Promise(resolve=>setTimeout(resolve,130))
if(modal || !$('page').textContent.includes('Deposit')) throw Error('FD submission')
await act('manual-view',S.account.rows[0].key)
if(!$('dialog').textContent.includes('Redeem'))throw Error('Cannot redeem')
await act('manual-kind','Bond')
if(!$('manualForm').elements.face)throw Error('Bond form')
await act('manual-kind','Other')
if(!$('manualForm').elements.category)throw Error('Other form')
closeDialog()
await act('nav','activity')
const manualTab=await steady($('page').querySelector('[data-act="activity"][data-val="manual"]'),sync)
manualTab.click()
if(activity!=='manual'||!$('page').textContent.includes('Deposit'))throw Error('Activity tab')
await act('report-model')
const reset=await steady(control('page','mc-reset'),sync)
const sliderInput=$('page').querySelector('[data-param="vol"]')
sliderInput.value=35
sliderInput.dispatchEvent(new Event('input'))
sliderInput.dispatchEvent(new Event('change'))
reset.click()
if(scenario.vol!==20||sliderInput.value!=='20')throw Error('Monte Carlo reset')
if(faults.length) throw Error(faults.join(' / '))
return 'WebKit passed · Lightweight Charts '+LightweightCharts.version()+' · clicks during refresh on all tabs, order retry, chain repricing, basket, Google, valuation, manual forms and Monte Carlo'
"""
DispatchQueue.main.asyncAfter(deadline:.now()+3){
    view.callAsyncJavaScript(check,arguments:[:],in:nil,in:.page){ result in
        switch result {
        case .success(let value):print(value);exit(0)
        case .failure(let error):print((error as NSError).userInfo);exit(1)
        }
    }
}
DispatchQueue.main.asyncAfter(deadline:.now()+12){print("Renderer timed out");exit(1)}
app.run()
