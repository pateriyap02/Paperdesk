import AppKit
import WebKit

/// Transport stays inside the app. Only the packaged top-level file can request work.
final class App: NSObject, NSApplicationDelegate, WKScriptMessageHandlerWithReply, WKNavigationDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var worker = Process()
    let input = Pipe(), output = Pipe()
    var sequence = 0
    var handlers = [Int: (Any?,String?)->Void]()
    var error: String?
    var closing = false
    let ui = Bundle.main.resourceURL!.appendingPathComponent("ui")
    func applicationDidFinishLaunching(_ notification: Notification) {
        let root = NSMenu()
        let top = root.addItem(withTitle:"Paperdesk",action:nil,keyEquivalent:"")
        let appMenu = NSMenu()
        top.submenu = appMenu
        appMenu.addItem(withTitle:"About Paperdesk",action:#selector(NSApplication.orderFrontStandardAboutPanel(_:)),keyEquivalent:"")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle:"Hide Paperdesk",action:#selector(NSApplication.hide(_:)),keyEquivalent:"h")
        appMenu.addItem(withTitle:"Quit Paperdesk",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        let edit = NSMenu(title:"Edit")
        root.addItem(withTitle:"Edit",action:nil,keyEquivalent:"").submenu = edit
        for (title,key) in [("Undo","z"),("Cut","x"),("Copy","c"),("Paste","v"),("Select All","a")] {
            edit.addItem(withTitle:title,action:Selector(title == "Select All" ? "selectAll:" : title.lowercased()+":"),keyEquivalent:key)
        }
        let win = NSMenu(title:"Window")
        root.addItem(withTitle:"Window",action:nil,keyEquivalent:"").submenu = win
        win.addItem(withTitle:"Minimize",action:#selector(NSWindow.performMiniaturize(_:)),keyEquivalent:"m")
        win.addItem(withTitle:"Zoom",action:#selector(NSWindow.performZoom(_:)),keyEquivalent:"")
        win.addItem(withTitle:"Close",action:#selector(NSWindow.performClose(_:)),keyEquivalent:"w")
        NSApp.mainMenu = root
        NSApp.windowsMenu = win
        NSApp.appearance = NSAppearance(named:.darkAqua)
        let visible = NSScreen.main?.visibleFrame ?? NSRect(x:0,y:0,width:1360,height:850)
        let rect = NSRect(x:0,y:0,width:min(1540,visible.width-26),height:min(990,visible.height-48))
        window = NSWindow(contentRect:rect,styleMask:[.titled,.resizable,.miniaturizable,.closable],backing:.buffered,defer:false)
        window.title = "Paperdesk"
        window.minSize = NSSize(width:990,height:620)
        window.center()
        window.setFrameAutosaveName("PaperdeskMain")
        window.backgroundColor = NSColor(srgbRed:0.06,green:0.07,blue:0.08,alpha:1)
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.addScriptMessageHandler(self, contentWorld:.page, name:"desk")
        web = WKWebView(frame:rect,configuration:config)
        web.navigationDelegate = self
        web.underPageBackgroundColor = window.backgroundColor
        window.contentView = web
        start()
        web.loadFileURL(ui.appendingPathComponent("index.html"),allowingReadAccessTo:ui)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
    }
    func start() {
        let folder = Bundle.main.bundleURL.deletingLastPathComponent()
        worker.executableURL = URL(fileURLWithPath:"/usr/bin/python3")
        worker.arguments = ["-E","-s","-B","-u",Bundle.main.resourceURL!.appendingPathComponent("worker.py").path,folder.path]
        worker.currentDirectoryURL = folder
        worker.standardInput = input
        worker.standardOutput = output
        worker.standardError = FileHandle.nullDevice
        worker.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async { self?.failed("The local engine stopped. Reopen Paperdesk.") }
        }
        do { try worker.run() } catch { failed("Could not open Mac Python. Check the Command Line Tools installation."); return }
        DispatchQueue.global(qos:.userInitiated).async {
            var buffer = Data()
            while true {
                let chunk = self.output.fileHandleForReading.availableData
                if chunk.isEmpty { break }
                buffer.append(chunk)
                while let end = buffer.firstIndex(of:10) {
                    let packet = buffer.prefix(upTo:end)
                    buffer.removeSubrange(...end)
                    guard let obj = try? JSONSerialization.jsonObject(with:packet) as? [String:Any] else {continue}
                    DispatchQueue.main.async {
                        if let warning = obj["fatal"] as? String {self.failed(warning);return}
                        if let seq = obj["id"] as? Int, let reply = self.handlers.removeValue(forKey:seq) {
                            reply(obj["result"],obj["error"] as? String)
                        }
                    }
                }
            }
        }
    }
    func failed(_ reason:String) {
        if closing {return}
        self.error = self.error ?? reason
        for reply in handlers.values { reply(nil,self.error) }
        handlers.removeAll()
    }
    func webView(_ view:WKWebView,decidePolicyFor action:WKNavigationAction,decisionHandler:@escaping (WKNavigationActionPolicy)->Void) {
        decisionHandler(action.request.url?.standardizedFileURL == ui.appendingPathComponent("index.html").standardizedFileURL ? .allow : .cancel)
    }
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        guard message.frameInfo.isMainFrame, message.frameInfo.request.url?.isFileURL == true,
              let data = message.body as? [String:Any], let op = data["op"] as? String else {
            replyHandler(nil,"Invalid page");return
        }
        if op == "attribution" {
            replyHandler(NSWorkspace.shared.open(URL(string:"https://www.tradingview.com/")!),nil)
            return
        }
        if let error = error {replyHandler(nil,error);return}
        sequence += 1
        let number = sequence
        handlers[number] = { result,reason in
            if op == "cloud", let raw = result as? String, reason == nil {
                guard let url = URL(string:raw), url.scheme == "https",
                      url.host == "accounts.google.com", url.path == "/o/oauth2/v2/auth",
                      NSWorkspace.shared.open(url) else {replyHandler(nil,"Cannot open browser.");return}
                replyHandler(true,nil)
            } else if op == "export", let csv = result as? String, reason == nil {
                let panel = NSSavePanel()
                panel.nameFieldStringValue = "Paperdesk-"+(data["table"] as? String ?? "report")+".csv"
                panel.beginSheetModal(for:self.window) { status in
                    guard status == .OK, let url = panel.url else {replyHandler(false,nil);return}
                    do {try csv.write(to:url,atomically:true,encoding:.utf8);replyHandler(true,nil)}
                    catch {replyHandler(nil,"Unable to save CSV.")}
                }
            } else {replyHandler(result,reason)}
        }
        do {
            var packet = try JSONSerialization.data(withJSONObject:["id":number,"body":data])
            packet.append(10)
            try input.fileHandleForWriting.write(contentsOf:packet)
        } catch {failed("Unable to reach local ledger.")}
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool {true}
    func applicationWillTerminate(_ notification:Notification) {
        closing = true
        try? input.fileHandleForWriting.close()
    }
}
let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
