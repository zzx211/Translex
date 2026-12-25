import SwiftUI

/// Dedicated settings section for CTranslate2 + OPUS-MT local NMT (default translation route).
/// Kept strictly separate from local LLM (llama.cpp) and third-party API sections.
struct NMTSettingsSection: View {
    @ObservedObject var appState: AppState

    @State private var beamSize = 2
    @State private var autoDownload = true
    @State private var loadedConfig = false
    @State private var busy = false
    @State private var message = ""
    @State private var testSample = ""
    @State private var testLatencyMs: Int?
    @State private var testOk: Bool?
    @State private var showAdvanced = false

    private var ms: ModelStatusSnapshot? { appState.modelStatus }
    private var isActive: Bool { ms?.provider == "ct2_nmt" }
    private var nmtReady: Bool { ms?.nmtInstalled ?? false }
    private var isDownloading: Bool { ms?.downloadActive ?? false }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                HStack(spacing: 10) {
                    Text("本地机翻")
                        .font(.system(size: 20, weight: .semibold))
                        .foregroundStyle(Brand.ink)
                    Text("默认路线")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(Brand.blue)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(Brand.blueSoft, in: Capsule())
                }

                // 1. Engine status
                SettingsBlock(title: "推理引擎") {
                    VStack(alignment: .leading, spacing: 7) {
                        HStack(spacing: 8) {
                            Circle()
                                .fill(nmtReady ? Brand.blue : Brand.muted)
                                .frame(width: 8, height: 8)
                            Text(nmtReady ? "OPUS-MT 本地机翻模型已就绪（CTranslate2 int8）" : "OPUS-MT 模型尚未下载（约 80 MB）")
                                .font(.system(size: 13, weight: .medium))
                                .foregroundStyle(Brand.ink)
                            if ms?.verified == true {
                                Text("已通过自检")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(Brand.muted)
                            }
                            Spacer(minLength: 0)
                        }
                        HStack(spacing: 10) {
                            Text(isActive
                                 ? (BuildCapabilities.supportsLocalLlama ? "当前已接管全文翻译 · 本地 llama 保持停止" : "当前已接管全文翻译 · 纯 CPU 本地机翻")
                                 : "当前未接管翻译（点右侧按钮设为默认）")
                                .font(.system(size: 12))
                                .foregroundStyle(Brand.muted)
                            if !isActive {
                                Button("设为默认机翻") { activateNMT() }
                                    .controlSize(.small)
                                    .disabled(busy)
                            }
                        }
                        Text("纯本地 CPU 推理，无需显卡和常驻服务；自动保留公式、LaTeX、引用编号、URL 与 DOI。")
                            .font(.system(size: 12))
                            .foregroundStyle(Brand.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.vertical, 4)
                }

                // 2. Model installation
                SettingsBlock(title: "模型文件（OPUS-MT en → zh）", actions: {
                    if nmtReady && !isDownloading {
                        Button("重新下载") { downloadNMT() }
                            .controlSize(.small)
                            .disabled(busy)
                    }
                }) {
                    if isDownloading {
                        VStack(alignment: .leading, spacing: 8) {
                            HStack {
                                Text(ms?.downloadFilename.isEmpty == false ? (ms?.downloadFilename ?? "") : "正在下载模型文件…")
                                    .font(.system(size: 12))
                                    .foregroundStyle(Brand.secondary)
                                    .lineLimit(1)
                                Spacer()
                                if let pct = ms?.downloadPercent {
                                    Text(String(format: "%.1f%%", pct))
                                        .font(.system(size: 12, weight: .medium))
                                        .foregroundStyle(Brand.blue)
                                        .monospacedDigit()
                                }
                            }
                            ProgressView(value: ms?.downloadPercent ?? 0, total: 100)
                                .tint(Brand.blue)
                            HStack {
                                Text("支持断点续传与 SHA-256 校验，下载后自动执行真实翻译自检。")
                                    .font(.system(size: 11))
                                    .foregroundStyle(Brand.muted)
                                Spacer()
                                Button("取消") { cancelDownload() }
                                    .controlSize(.small)
                            }
                        }
                        .padding(.vertical, 4)
                    } else {
                        HStack(spacing: 10) {
                            if !nmtReady {
                                Button("下载并设为默认机翻") { downloadNMT() }
                                    .buttonStyle(BluePrimaryButtonStyle())
                                    .disabled(busy)
                            } else if !isActive {
                                Button("启用本地机翻") { activateNMT() }
                                    .buttonStyle(BluePrimaryButtonStyle())
                                    .disabled(busy)
                            } else {
                                Text("模型已安装于统一数据目录 models/ct2/ 下，开箱即用。")
                                    .font(.system(size: 12))
                                    .foregroundStyle(Brand.secondary)
                            }
                        }
                        .padding(.vertical, 4)
                    }

                    HStack(alignment: .center, spacing: 12) {
                        Text("首次翻译时若未安装则自动下载（默认开启）")
                            .font(.system(size: 13))
                            .foregroundStyle(Brand.ink)
                        Spacer()
                        Toggle("", isOn: Binding(
                            get: { autoDownload },
                            set: { newVal in
                                autoDownload = newVal
                                saveAutoDownload(newVal)
                            }
                        ))
                        .labelsHidden()
                        .toggleStyle(.switch)
                        .disabled(!loadedConfig || busy)
                    }
                }

                // 3. Speed / quality profile
                SettingsBlock(title: "速度与精度档位") {
                    VStack(alignment: .leading, spacing: 8) {
                        Picker("", selection: Binding(
                            get: { beamSize },
                            set: { v in
                                beamSize = v
                                saveBeam(v)
                            }
                        )) {
                            Text("快速（贪心解码）").tag(1)
                            Text("均衡（默认）").tag(2)
                            Text("高质量（宽束搜索）").tag(4)
                        }
                        .pickerStyle(.segmented)
                        .labelsHidden()
                        .disabled(!loadedConfig || busy)
                        Text("均衡档速度与精度兼顾，纯 CPU int8 离线推理。")
                            .font(.system(size: 12))
                            .foregroundStyle(Brand.muted)
                    }
                    .padding(.vertical, 4)
                }

                // 4. Self-test
                SettingsBlock(title: "运行自检") {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(spacing: 10) {
                            Button("运行翻译自检") { runSelfTest() }
                                .controlSize(.small)
                                .disabled(busy || isDownloading)
                            if busy {
                                ProgressView().scaleEffect(0.7).frame(width: 16, height: 16)
                                Text("正在处理…").font(.system(size: 11.5)).foregroundStyle(Brand.muted)
                            }
                            if let tOk = testOk {
                                Text(tOk ? "自检通过" : "未通过")
                                    .font(.system(size: 11.5, weight: .medium))
                                    .foregroundStyle(tOk ? Brand.blue : Brand.secondary)
                            }
                            if let msVal = testLatencyMs {
                                Text("\(msVal) ms").font(.system(size: 11.5)).foregroundStyle(Brand.muted).monospacedDigit()
                            }
                        }
                        if !testSample.isEmpty {
                            Text(testSample)
                                .font(.system(size: 12))
                                .foregroundStyle(Brand.ink)
                                .textSelection(.enabled)
                                .padding(10)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 7))
                        }
                    }
                    .padding(.vertical, 4)
                }

                if !message.isEmpty {
                    Text(message)
                        .font(.system(size: 12))
                        .foregroundStyle(Brand.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let err = ms?.lastError, !err.isEmpty, !isDownloading {
                    Text(err)
                        .font(.system(size: 11.5))
                        .foregroundStyle(Brand.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }

                if BuildCapabilities.supportsLocalLlama {
                    DisclosureGroup("高级设置", isExpanded: $showAdvanced) {
                        ProviderAdvancedOCRPanel(appState: appState, route: "nmt")
                    }
                    .font(.system(size: 15.5, weight: .semibold))
                    .foregroundStyle(Brand.ink)
                }

                Text(BuildCapabilities.supportsLocalLlama
                     ? "提示：本地机翻追求极速与离线稳定；如需更高学术润色质量，可随时切换「本地大模型」或「第三方 API」。"
                     : "提示：本版本为 Intel 精简版；如需更高语言润色质量可切换「第三方 API」。")
                    .font(.system(size: 11.5))
                    .foregroundStyle(Brand.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(28)
            .frame(maxWidth: 720, alignment: .leading)
        }
        .background(Color.white)
        .task {
            await loadConfig()
            await appState.refreshModelStatus()
        }
    }


    private func loadConfig() async {
        guard !loadedConfig, let api = appState.api else { return }
        if let env = try? await api.getDecoded(SettingsEnvelope.self, "/api/settings") {
            beamSize = env.settings.model.nmtBeamSize ?? 2
            autoDownload = env.settings.model.nmtAutoDownload ?? true
            loadedConfig = true
        }
    }

    private func activateNMT() {
        guard let api = appState.api, !busy else { return }
        busy = true
        Task { @MainActor in
            defer { busy = false }
            let ok = await appState.requestProviderSwitch(to: "ct2_nmt") { autoStop in
                try await api.updateModelSettings(["provider": "ct2_nmt"], autoStopLlama: autoStop)
            }
            if ok {
                message = "已启用 CTranslate2 + OPUS-MT 本地机翻。"
            }
        }
    }

    private func downloadNMT() {
        guard let api = appState.api, !busy else { return }
        let prevProvider = appState.modelStatus?.provider ?? "ct2_nmt"
        busy = true
        Task { @MainActor in
            do {
                var usedAutoStop = true
                let ok = await appState.requestProviderSwitch(to: "ct2_nmt") { autoStop in
                    usedAutoStop = autoStop
                    try await api.updateModelSettings(["provider": "ct2_nmt"], autoStopLlama: autoStop)
                }
                if !ok {
                    message = prevProvider != "ct2_nmt" ? "已取消切换，未开始下载机翻模型。" : "已取消下载。"
                    busy = false
                    return
                }
                try await api.installNMTModel(autoStopLlama: usedAutoStop && prevProvider == "llama_cpp")
                await appState.refreshModelStatus()
                message = "已开始准备本地机翻模型（含自动下载与真实翻译自检）…"
                // Keep polling until download task settles so message/state reflect completion accurately.
                for _ in 0..<120 {
                    try? await Task.sleep(nanoseconds: 1_000_000_000)
                    await appState.refreshModelStatus()
                    let st = appState.modelStatus
                    if st?.downloadActive != true {
                        break
                    }
                }
                await appState.refreshModelStatus()
                if appState.modelStatus?.nmtInstalled == true {
                    message = "本地机翻模型已安装并通过翻译自检，现在已是默认翻译路线。"
                } else {
                    message = appState.modelStatus?.lastError.isEmpty == false ? (appState.modelStatus?.lastError ?? "") : "模型准备已结束，可重试下载。"
                }
                busy = false
            } catch {
                message = error.localizedDescription
                busy = false
            }
        }
    }

    private func cancelDownload() {
        guard let api = appState.api else { return }
        Task { @MainActor in
            try? await api.cancelNMTInstall()
            try? await Task.sleep(nanoseconds: 300_000_000)
            await appState.refreshModelStatus()
            message = "已请求取消下载（已下载分片保留，下次可断点续传）。"
            busy = false
        }
    }

    private func saveBeam(_ value: Int) {
        guard let api = appState.api else { return }
        Task { @MainActor in
            do {
                try await api.updateModelSettings(["nmt_beam_size": value])
                message = "速度档位已保存（对后续翻译立即生效）。"
            } catch {
                message = error.localizedDescription
            }
        }
    }

    private func saveAutoDownload(_ enabled: Bool) {
        guard let api = appState.api else { return }
        Task { @MainActor in
            try? await api.updateModelSettings(["nmt_auto_download": enabled])
        }
    }

    private func runSelfTest() {
        guard let api = appState.api, !busy else { return }
        busy = true
        message = "正在执行翻译自检…"
        Task { @MainActor in
            defer { busy = false }
            do {
                let r = try await api.testModel()
                testOk = r.ok
                testSample = r.sampleZh ?? ""
                testLatencyMs = r.latencyMs.map { Int($0) }
                message = r.message ?? (r.ok ? "模型自检通过" : "自检未通过")
                await appState.refreshModelStatus()
            } catch {
                testOk = false
                message = error.localizedDescription
            }
        }
    }
}
