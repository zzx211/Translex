import SwiftUI
import AppKit
import Darwin

final class TranslexAppDelegate: NSObject, NSApplicationDelegate {
    static weak var sharedAppState: AppState?
    private var terminateRequested = false
    private var sigSources: [DispatchSourceSignal] = []

    static func lifecycleLog(_ msg: String) {
        let url = URL(fileURLWithPath: NSHomeDirectory() + "/Library/Logs/Translex/app.log")
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        if !FileManager.default.fileExists(atPath: url.path) { FileManager.default.createFile(atPath: url.path, contents: nil) }
        if let h = try? FileHandle(forWritingTo: url) {
            h.seekToEndOfFile()
            h.write("\(ISO8601DateFormatter().string(from: Date())) \(msg)\n".data(using: .utf8) ?? Data())
            try? h.close()
        }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        Self.lifecycleLog("didFinishLaunching pid=\(ProcessInfo.processInfo.processIdentifier)")
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
        // Handle SIGTERM/SIGINT via DispatchSource on main queue so sidecar shuts down gracefully.
        for sig in [SIGTERM, SIGINT] {
            signal(sig, SIG_IGN)
            let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            src.setEventHandler {
                Self.lifecycleLog("signal received -> NSApp.terminate")
                NSApp.terminate(nil)
            }
            src.resume()
            sigSources.append(src)
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        // Main window has our multi-tab document bar; closing it quits cleanly and stops our sidecar.
        return true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        Self.lifecycleLog("applicationShouldTerminate called, stateNil=\(Self.sharedAppState == nil)")
        guard let state = Self.sharedAppState else { return .terminateNow }
        if terminateRequested { return .terminateNow }
        let pid = state.sidecar.ownedProcessPIDForTermination()
        if let pid {
            terminateRequested = true
            Self.lifecycleLog("terminating owned sidecar pid=\(pid) via GCD background worker")
            DispatchQueue.global(qos: .userInitiated).async {
                SidecarManager.terminatePidBlocking(pid: pid, timeout: 10)
                // reply(toApplicationShouldTerminate:) is explicitly documented as safe to call from any thread;
                // AppKit's termination modal runloop does NOT drain default-mode main-queue blocks.
                Self.lifecycleLog("sidecar terminated -> calling NSApp.reply(true) from worker thread")
                NSApp.reply(toApplicationShouldTerminate: true)
            }
            return .terminateLater
        }
        return .terminateNow
    }
}

@main
struct TranslexApp: App {
    @NSApplicationDelegateAdaptor(TranslexAppDelegate.self) private var appDelegate
    @StateObject private var appState = AppState()

    init() {
        // Keep static weak reference available for AppDelegate termination hooks.
        // StateObject wrappedValue isn't constructed until body evaluation on some OS versions;
        // also register in onAppear below to cover all cases.
    }

    var body: some Scene {
        WindowGroup("Translex", id: "main") {
            RootView(appState: appState)
                .onAppear { TranslexAppDelegate.sharedAppState = appState }
        }
        .windowStyle(.hiddenTitleBar)
        .defaultSize(width: 1440, height: 900)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("导入 PDF 到文献库…") {
                    NotificationCenter.default.post(name: .translexQuickImportPDF, object: nil)
                }
                .keyboardShortcut("o", modifiers: .command)
            }
            CommandMenu("标签") {
                Button("切换到首页") { appState.selectTab(id: TabCollection.homeID) }
                    .keyboardShortcut("1", modifiers: .command)
                Divider()
                ForEach(Array(appState.tabCollection.documentTabs.prefix(9).enumerated()), id: \.element.id) { idx, tab in
                    Button(tab.title) { appState.selectTab(id: tab.id) }
                        .keyboardShortcut(KeyEquivalent(Character("\(idx + 2)")), modifiers: .command)
                }
                Divider()
                Button("关闭当前标签") { appState.closeTab(id: appState.tabCollection.selectedID) }
                    .keyboardShortcut("w", modifiers: .command)
                    .disabled(appState.tabCollection.selectedID == TabCollection.homeID)
                Button("全部关闭文献标签") { appState.closeAllDocuments() }
            }
            CommandMenu("查看") {
                Button("放大") {
                    NotificationCenter.default.post(name: .translexZoomAction, object: nil, userInfo: ["action": "in"])
                }
                .keyboardShortcut("=", modifiers: .command)
                Button("缩小") {
                    NotificationCenter.default.post(name: .translexZoomAction, object: nil, userInfo: ["action": "out"])
                }
                .keyboardShortcut("-", modifiers: .command)
                Button("适应宽度") {
                    NotificationCenter.default.post(name: .translexZoomAction, object: nil, userInfo: ["action": "fit"])
                }
                .keyboardShortcut("0", modifiers: .command)
                Divider()
                Button("在文献内搜索…") {
                    NotificationCenter.default.post(name: .translexFindInDoc, object: nil)
                }
                .keyboardShortcut("f", modifiers: .command)
            }
        }

        Window("设置", id: "settings") {
            SettingsView(appState: appState)
        }
        .defaultSize(width: 840, height: 580)
        .windowResizability(.contentMinSize)
    }
}
