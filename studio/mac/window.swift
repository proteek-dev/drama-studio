// Drama Studio's own window on a Mac: starts the studio and shows its page, without a browser.
// The app around it (name, icon, which folder to start) is made by mac_app in studio/machine.py.
//
// studio/mac/window is this file, built, so nobody needs Apple's developer tools to use the app. After a change here, build it again:
//   swiftc -O -swift-version 5 -target arm64-apple-macos15.0 -o studio/mac/window studio/mac/window.swift && strip -x studio/mac/window
import AppKit
import WebKit

final class App: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    let starter = Bundle.main.object(forInfoDictionaryKey: "DramaStudioStart") as? String ?? ""
    var window: NSWindow!
    var web: WKWebView!
    var cover: NSView!
    var address: URL?
    var starting = false, tries = 0
    var stopped = false  // the studio itself has already been told to stop, or should carry on without the window
    var leaving = false

    // MARK: opening
    func applicationDidFinishLaunching(_ note: Notification) {
        NSWindow.allowsAutomaticWindowTabbing = false
        NSApp.mainMenu = menu()
        let how = WKWebViewConfiguration()
        how.mediaTypesRequiringUserActionForPlayback = []
        how.preferences.isElementFullscreenEnabled = true
        how.userContentController.add(self, name: "studio")
        web = WKWebView(frame: .zero, configuration: how)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsMagnification = true

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1320, height: 900), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Drama Studio"
        window.delegate = self
        window.isReleasedWhenClosed = false
        window.isRestorable = false
        window.contentMinSize = NSSize(width: 420, height: 480)
        cover = waiting()
        let all = NSView()
        for v in [web!, cover!] {
            v.translatesAutoresizingMaskIntoConstraints = false
            all.addSubview(v)
        }
        NSLayoutConstraint.activate([
            web.leadingAnchor.constraint(equalTo: all.leadingAnchor), web.trailingAnchor.constraint(equalTo: all.trailingAnchor),
            web.topAnchor.constraint(equalTo: all.topAnchor), web.bottomAnchor.constraint(equalTo: all.bottomAnchor),
            cover.centerXAnchor.constraint(equalTo: all.centerXAnchor), cover.centerYAnchor.constraint(equalTo: all.centerYAnchor),
        ])
        window.contentView = all
        if let screen = NSScreen.main?.visibleFrame {  // on a small screen, no larger than fits
            window.setContentSize(NSSize(width: min(1320, screen.width - 40), height: min(900, screen.height - 60)))
        }
        window.center()
        window.setFrameAutosaveName("studio")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
        begin()
    }

    func waiting() -> NSView {
        let icon = NSImageView(image: NSApp.applicationIconImage)
        icon.widthAnchor.constraint(equalToConstant: 96).isActive = true
        icon.heightAnchor.constraint(equalToConstant: 96).isActive = true
        let text = NSTextField(labelWithString: "Starting Drama Studio…")
        text.font = .systemFont(ofSize: 15, weight: .medium)
        text.textColor = .secondaryLabelColor
        let wheel = NSProgressIndicator()
        wheel.style = .spinning
        wheel.controlSize = .small
        wheel.startAnimation(nil)
        let stack = NSStackView(views: [icon, text, wheel])
        stack.orientation = .vertical
        stack.spacing = 14
        return stack
    }

    /// Runs the starter, which starts the studio if it isn't running yet and answers with its address.
    @objc func begin() {
        if starting || leaving { return }
        starting = true
        cover.isHidden = false
        web.isHidden = true
        let starter = starter
        DispatchQueue.global().async {
            let p = Process(), pipe = Pipe()
            p.executableURL = URL(fileURLWithPath: "/bin/bash")
            p.arguments = [starter, "app"]
            p.standardInput = FileHandle.nullDevice
            p.standardOutput = pipe
            p.standardError = pipe
            var said = "", code: Int32 = 1
            do {
                try p.run()
                said = String(decoding: pipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
                p.waitUntilExit()
                code = p.terminationStatus
            } catch { said = error.localizedDescription }
            DispatchQueue.main.async { self.started(said, code) }
        }
    }

    func started(_ said: String, _ code: Int32) {
        starting = false
        if leaving { return }
        if code == 0, let line = said.split(whereSeparator: \.isNewline).last(where: { $0.hasPrefix("http://127.0.0.1:") }), let url = URL(string: String(line)) {
            address = url
            web.load(URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData))
            return
        }
        if code != 0 && code != 2 {  // otherwise it has already said what is wrong, or "Not now" was pressed
            if said.contains("not permitted") {
                tell("macOS didn't let Drama Studio open its own folder. Allow it in System Settings, Privacy & Security, Files & Folders, then open Drama Studio again.")
            } else if said.contains("No such file") {
                tell("The Drama Studio folder isn't where it was. Open the starter in the folder's new place, then add the icon again: it is in About, near the end.")
            } else {
                tell("Drama Studio didn't start.\n\n\(said.split(whereSeparator: \.isNewline).last.map { String($0.prefix(300)) } ?? "It gave no reason.")")
            }
        }
        stopped = true
        NSApp.terminate(nil)
    }

    func tell(_ text: String) {
        let box = NSAlert()
        box.messageText = "Drama Studio"
        box.informativeText = text
        box.runModal()
    }

    // MARK: the page
    func webView(_ w: WKWebView, didFinish n: WKNavigation!) {
        tries = 0
        cover.isHidden = true
        web.isHidden = false
        window.makeFirstResponder(web)
    }

    func webView(_ w: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) {
        let e = e as NSError
        if e.domain == NSURLErrorDomain && e.code == NSURLErrorCancelled || e.domain == "WebKitErrorDomain" && e.code == 102 { return }  // a link that opened in the browser instead
        tries += 1
        if tries < 4 { return begin() }
        tell("Drama Studio stopped answering. Open it again to go on: your work is saved.")
        stopped = true
        NSApp.terminate(nil)
    }

    func webViewWebContentProcessDidTerminate(_ w: WKWebView) { begin() }

    /// Only the studio's own page opens in here. Other links go to the usual browser.
    func webView(_ w: WKWebView, decidePolicyFor a: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = a.request.url else { return decisionHandler(.cancel) }
        if url.scheme == "about" || url.scheme == "blob" || url.host == address?.host && url.port == address?.port { return decisionHandler(.allow) }
        if url.scheme == "https" || url.scheme == "http" { NSWorkspace.shared.open(url) }
        decisionHandler(.cancel)
    }

    func webView(_ w: WKWebView, runOpenPanelWith p: WKOpenPanelParameters, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = p.allowsMultipleSelection
        panel.canChooseDirectories = p.allowsDirectories
        panel.beginSheetModal(for: window) { completionHandler($0 == .OK ? panel.urls : nil) }
    }

    /// The studio's own page may use the microphone, for voice commands. macOS itself asks the person first.
    func webView(_ w: WKWebView, requestMediaCapturePermissionFor o: WKSecurityOrigin, initiatedByFrame f: WKFrameInfo, type: WKMediaCaptureType, decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        decisionHandler(type == .microphone && o.host == address?.host && o.port == address?.port ? .grant : .deny)
    }

    /// The page's own Quit button has stopped the studio: the window goes too.
    func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
        if m.body as? String == "quit" {
            stopped = true
            NSApp.terminate(nil)
        }
    }

    // MARK: leaving
    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }

    /// Closing the window leaves the studio at work. It stops by itself when it has had nothing to do for a while.
    func windowWillClose(_ note: Notification) { stopped = true }

    /// Quit also stops the studio, unless it is making something: then it finishes that first.
    func applicationShouldTerminate(_ app: NSApplication) -> NSApplication.TerminateReply {
        if leaving { return .terminateNow }
        leaving = true
        web.evaluateJavaScript("dispatchEvent(new Event('blur')); 0")  // saves what was typed last
        let base = stopped ? nil : address
        DispatchQueue.global().asyncAfter(deadline: .now() + 0.3) {
            if let base, let there = self.ask(base.appendingPathComponent("hello")), there["busy"] as? Bool == false {
                _ = self.ask(base.appendingPathComponent("stop"), post: true)
            }
            DispatchQueue.main.async { NSApp.reply(toApplicationShouldTerminate: true) }
        }
        return .terminateLater
    }

    func ask(_ url: URL, post: Bool = false) -> [String: Any]? {
        var r = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 2)
        if post {
            r.httpMethod = "POST"
            r.httpBody = Data("{}".utf8)
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let done = DispatchSemaphore(value: 0)
        var got: Data?
        URLSession.shared.dataTask(with: r) { d, _, _ in got = d; done.signal() }.resume()
        done.wait()
        return got.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
    }

    // MARK: menus
    @objc func larger() { web.pageZoom = min(web.pageZoom + 0.1, 2) }
    @objc func smaller() { web.pageZoom = max(web.pageZoom - 0.1, 0.5) }
    @objc func usual() { web.pageZoom = 1 }

    func menu() -> NSMenu {
        func item(_ title: String, _ action: Selector, _ key: String = "", _ with: NSEvent.ModifierFlags = .command) -> NSMenuItem {
            let i = NSMenuItem(title: title, action: action, keyEquivalent: key)
            i.keyEquivalentModifierMask = with
            return i
        }
        let line = NSMenuItem.separator
        let app = NSApplication.self
        let windows = NSMenu(title: "Window")
        let menus: [(NSMenu, [NSMenuItem])] = [
            (NSMenu(title: "Drama Studio"), [
                item("About Drama Studio", #selector(app.orderFrontStandardAboutPanel(_:))), line(),
                item("Hide Drama Studio", #selector(app.hide(_:)), "h"), item("Hide Others", #selector(app.hideOtherApplications(_:)), "h", [.command, .option]), item("Show All", #selector(app.unhideAllApplications(_:))), line(),
                item("Quit Drama Studio", #selector(app.terminate(_:)), "q")]),
            (NSMenu(title: "Edit"), [
                item("Undo", Selector(("undo:")), "z"), item("Redo", Selector(("redo:")), "z", [.command, .shift]), line(),
                item("Cut", #selector(NSText.cut(_:)), "x"), item("Copy", #selector(NSText.copy(_:)), "c"), item("Paste", #selector(NSText.paste(_:)), "v"), item("Select All", #selector(NSText.selectAll(_:)), "a")]),
            (NSMenu(title: "View"), [
                item("Reload", #selector(begin), "r"), line(),
                item("Actual Size", #selector(usual), "0"), item("Zoom In", #selector(larger), "+"), item("Zoom Out", #selector(smaller), "-"), line(),
                item("Enter Full Screen", #selector(NSWindow.toggleFullScreen(_:)), "f", [.command, .control])]),
            (windows, [item("Close", #selector(NSWindow.performClose(_:)), "w"), item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"), item("Zoom", #selector(NSWindow.performZoom(_:)))]),
        ]
        let bar = NSMenu()
        for (m, items) in menus {
            items.forEach(m.addItem)
            let top = NSMenuItem()
            top.submenu = m
            bar.addItem(top)
        }
        NSApp.windowsMenu = windows
        return bar
    }
}

let app = App()
NSApplication.shared.delegate = app
NSApp.setActivationPolicy(.regular)
NSApp.run()
