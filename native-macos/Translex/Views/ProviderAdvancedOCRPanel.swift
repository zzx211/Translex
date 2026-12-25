import SwiftUI

/// Per-provider OCR options embedded inside each provider page's collapsed "高级设置" section.
/// Each route reads/writes ONLY its own flag (ocr_enabled_nmt / ocr_enabled_llama / ocr_enabled_api), default False.
/// Never rendered on Intel builds (caller and internal guard both check BuildCapabilities.supportsLocalLlama).
struct ProviderAdvancedOCRPanel: View {
    @ObservedObject var appState: AppState
    let route: String  // "nmt" | "llama" | "api"

    @State private var flagOn = false
    @State private var loaded = false
    @State private var busy = false
    @State private var statusData: [String: Any]?
    @State private var message = ""

    private var flagKey: String {
        switch route {
        case "nmt": return "ocr_enabled_nmt"
        case "api": return "ocr_enabled_api"
        default: return "ocr_enabled_llama"
        }
    }

    private var rtInstalled: Bool {
        (statusData?["installed"] as? Bool) ?? false
    }
    private var rtInstalling: Bool {
        (statusData?["installing"] as? Bool) ?? false
    }
    private var rtProgress: [String: Any] {
        (statusData?["progress"] as? [String: Any]) ?? [:]
    }
    private var glm: [String: Any] {
        (statusData?["glm"] as? [String: Any]) ?? [:]
    }
    private var glmInstalled: Bool {
        (glm["installed"] as? Bool) ?? false
    }
    private var glmDownload: [String: Any] {
        (glm["download"] as? [String: Any]) ?? [:]
    }
    private var glmDownloading: Bool {
        (glmDownload["active"] as? Bool) ?? false
    }
    private var anyDownloading: Bool { rtInstalling || glmDownloading }

    var body: some View {
        if BuildCapabilities.supportsLocalLlama {
            VStack(alignment: .leading, spacing: 10) {
                Toggle("启用本路线的图内文字识别", isOn: Binding(
                    get: { flagOn },
                    set: { v in
                        flagOn = v
                        saveFlag(v)
                    }
                ))
                .font(.system(size: 12.5))
                .foregroundStyle(Brand.ink)
                .toggleStyle(.switch)
                .disabled(!loaded || busy)

                Text("默认关闭；只作用于本路线，不影响其他两条路线的开关。原生矢量标签始终直接翻译、不走 OCR。")
                    .font(.system(size: 11.5))
                    .foregroundStyle(Brand.muted)

                VStack(alignment: .leading, spacing: 6) {
                    Text(rtInstalled ? "运行库组件：已就绪（存于数据目录，App 包内不含）" : "运行库组件：未下载（安装后约占 205 MB，存于数据目录）")
                        .font(.system(size: 11.5))
                        .foregroundStyle(Brand.secondary)
                    Text(glmInstalled ? "识别模型：已就绪（GLM-OCR，按需加载、闲置自动卸载）" : "识别模型：未下载（GLM-OCR，约 1.43 GB，存于数据目录）")
                        .font(.system(size: 11.5))
                        .foregroundStyle(Brand.secondary)
                }

                if rtInstalling {
                    let pct = (rtProgress["percent"] as? NSNumber)?.doubleValue ?? 0
                    ProgressView(value: pct, total: 100)
                    Text((rtProgress["message"] as? String) ?? "正在安装运行库…")
                        .font(.system(size: 11))
                        .foregroundStyle(Brand.muted)
                        .lineLimit(1)
                }
                if glmDownloading {
                    let pct = (glmDownload["percent"] as? NSNumber)?.doubleValue ?? 0
                    ProgressView(value: pct, total: 100)
                    Text("正在下载识别模型 \(Int(pct))%…")
                        .font(.system(size: 11))
                        .foregroundStyle(Brand.muted)
                }

                HStack(spacing: 10) {
                    if anyDownloading {
                        Button("取消下载") { cancelDownloads() }
                            .controlSize(.small)
                    } else if !rtInstalled || !glmInstalled {
                        Button(flagOn ? "下载所需组件（开启后可用）" : "预下载所需组件") { downloadAllNeeded() }
                            .buttonStyle(BluePrimaryButtonStyle())
                            .disabled(busy)
                    } else if flagOn {
                        Text("本路线所需组件已齐全")
                            .font(.system(size: 11.5))
                            .foregroundStyle(Brand.blue)
                    }

                    if glmInstalled && !anyDownloading {
                        Button("模型自检") { runModelSelfTest() }
                            .controlSize(.small)
                            .disabled(busy)
                    }
                }

                if !message.isEmpty {
                    Text(message)
                        .font(.system(size: 11.5))
                        .foregroundStyle(Brand.secondary)
                        .textSelection(.enabled)
                }
            }
            .padding(.top, 8)
            .padding(.bottom, 4)
            .task { await loadAll() }
            .task(id: anyDownloading) {
                guard anyDownloading else { return }
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: 1_200_000_000)
                    if Task.isCancelled { break }
                    await refreshStatus()
                }
            }
        }
    }

    private func loadAll() async {
        if !loaded, let obj = try? await appState.api?.getJSON("/api/settings"),
           let s = obj["settings"] as? [String: Any],
           let tr = s["translation"] as? [String: Any] {
            flagOn = (tr[flagKey] as? Bool) ?? false
            loaded = true
        }
        await refreshStatus()
    }

    private func refreshStatus() async {
        guard let api = appState.api else { return }
        if let st = try? await api.ocrRuntimeStatus() {
            statusData = st
        }
    }

    private func saveFlag(_ value: Bool) {
        guard let api = appState.api else { return }
        busy = true
        Task { @MainActor in
            defer { busy = false }
            do {
                try await api.updateTranslationSettings([flagKey: value])
                message = value ? "已开启本路线识别；下载组件齐全后仅本路线生效。" : "已关闭本路线识别。"
                await refreshStatus()
            } catch {
                message = error.localizedDescription
            }
        }
    }

    private func downloadAllNeeded() {
        guard let api = appState.api, !busy, !anyDownloading else { return }
        busy = true
        Task { @MainActor in
            defer { busy = false }
            do {
                if !(statusData?["installed"] as? Bool ?? false) {
                    message = "正在下载运行库组件到数据目录…"
                    try await api.installOCRRuntime()
                    // Poll until runtime finishes
                    for _ in 0..<240 {
                        try? await Task.sleep(nanoseconds: 1_000_000_000)
                        let st = try? await api.ocrRuntimeStatus()
                        statusData = st ?? statusData
                        if st?["installing"] as? Bool == false { break }
                    }
                    guard statusData?["installed"] as? Bool == true else {
                        message = "运行库安装未完成，可点击重试（缓存已保留）。"
                        return
                    }
                }
                if !(glm["installed"] as? Bool ?? false) {
                    message = "正在下载识别模型（约 1.43 GB，带断点续传）…"
                    try await api.installOCR()
                    await refreshStatus()
                    message = "识别模型开始后台下载，可在本面板查看进度；完成后对应路线自动生效。"
                } else {
                    message = "所需组件均已就绪。"
                }
            } catch {
                message = error.localizedDescription
            }
        }
    }

    private func cancelDownloads() {
        guard let api = appState.api else { return }
        Task { @MainActor in
            if rtInstalling { try? await api.cancelOCRRuntime() }
            if glmDownloading { try? await api.cancelOCRDownload() }
            message = "已请求取消下载。"
            try? await Task.sleep(nanoseconds: 400_000_000)
            await refreshStatus()
        }
    }

    private func runModelSelfTest() {
        guard let api = appState.api, !busy else { return }
        busy = true
        message = "正在执行识别模型自检…"
        Task { @MainActor in
            defer { busy = false }
            if let r = try? await api.testOCR(), (r["ok"] as? Bool) == true {
                message = "自检通过：\(r["sample_text"] as? String ?? "")"
            } else {
                message = "自检未完成，请稍后重试。"
            }
            await refreshStatus()
        }
    }
}
