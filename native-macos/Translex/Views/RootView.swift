import SwiftUI

extension Notification.Name {
    static let translexOpenSettings = Notification.Name("com.translex.openSettings")
    static let translexQuickImportPDF = Notification.Name("com.translex.quickImportPDF")
    static let translexZoomAction = Notification.Name("com.translex.zoomAction")
    static let translexFindInDoc = Notification.Name("com.translex.findInDoc")
}

struct RootView: View {
    @ObservedObject var appState: AppState
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        VStack(spacing: 0) {
            if appState.api != nil {
                TabBarView(appState: appState)
                contentArea
            } else {
                startupView
            }
        }
        .frame(minWidth: 1024, minHeight: 680)
        .background(Brand.surface)
        .onAppear {
            appState.startSidecarIfNeeded()
        }
        .onReceive(NotificationCenter.default.publisher(for: .translexOpenSettings)) { _ in
            openWindow(id: "settings")
        }
        .overlay(alignment: .top) {
            if let toast = appState.toastText, !toast.isEmpty {
                Text(toast)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(Brand.secondary)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 8)
                    .background(Color.white.opacity(0.98), in: Capsule())
                    .overlay(Capsule().stroke(Brand.border, lineWidth: 1))
                    .shadow(color: Color.black.opacity(0.1), radius: 10, y: 3)
                    .padding(.top, 46)
                    .transition(.opacity)
            }
        }
        .animation(.easeInOut(duration: 0.18), value: appState.toastText)
    }

    @ViewBuilder
    private var contentArea: some View {
        ZStack {
            // Keep Home mounted so scroll/folder/search context survives document switches.
            LibraryView(appState: appState)
                .opacity(isHomeSelected ? 1 : 0)
                .allowsHitTesting(isHomeSelected)
                .zIndex(isHomeSelected ? 2 : 0)

            // Keep every open document mounted so switching tabs preserves zoom, scroll and page metadata instantly.
            ForEach(appState.mountedDocIds, id: \.self) { docId in
                if let model = appState.readerModel(for: docId) {
                    let selected = appState.selectedTabId == "doc:\(docId)"
                    ReaderView(model: model, isActiveTab: selected)
                        .opacity(selected ? 1 : 0)
                        .allowsHitTesting(selected)
                        .zIndex(selected ? 1 : 0)
                }
            }
        }
    }

    private var isHomeSelected: Bool {
        appState.tabCollection.selectedID == TabCollection.homeID
    }

    @ViewBuilder
    private var startupView: some View {
        VStack(spacing: 16) {
            Spacer()
            BrandLogoView(size: 64)
            Text("Translex")
                .font(.system(size: 28, weight: .semibold, design: .rounded))
                .foregroundStyle(Brand.ink)

            switch appState.sidecarState {
            case .idle:
                ProgressView()
                    .scaleEffect(0.8)
                    .padding(.top, 6)
                Text("正在初始化…")
                    .font(.system(size: 13))
                    .foregroundStyle(Brand.secondary)
            case .starting(let msg):
                ProgressView()
                    .scaleEffect(0.8)
                    .padding(.top, 6)
                Text(msg)
                    .font(.system(size: 13))
                    .foregroundStyle(Brand.secondary)
            case .failed(let err):
                Text("本地服务未能启动")
                    .font(.system(size: 14, weight: .medium))
                    .foregroundStyle(Brand.ink)
                Text(err)
                    .font(.system(size: 12))
                    .foregroundStyle(Brand.secondary)
                    .multilineTextAlignment(.leading)
                    .textSelection(.enabled)
                    .frame(maxWidth: 620)
                    .padding(12)
                    .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 8))
                Button("重新启动本地服务") { appState.retrySidecar() }
                    .buttonStyle(.borderedProminent)
                    .tint(Brand.blue)
            case .ready:
                ProgressView()
            }
            Spacer()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Brand.canvas)
    }
}
