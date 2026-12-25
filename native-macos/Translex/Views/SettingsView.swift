import SwiftUI
import AppKit
import UniformTypeIdentifiers

struct SettingsTabSpec: Identifiable, Equatable {
    let id: String
    let title: String
    let icon: String
    let keywords: String
}

struct SettingsView: View {
    @ObservedObject var appState: AppState
    @State private var section: String = "nmt"
    @State private var navQuery = ""
    @Environment(\.dismissWindow) private var dismissWindow

    /// Shared order, IDs and titles with Web buildSettingsNav(supportsLlama).
    static func settingsTabSpecs(supportsLlama: Bool) -> [SettingsTabSpec] {
        var list = [
            SettingsTabSpec(id: "nmt", title: "本地机翻", icon: "bolt.fill", keywords: "本地机翻 opus-mt ctranslate2 机翻 下载 自检 速度 档位 默认"),
        ]
        if supportsLlama {
            list.append(SettingsTabSpec(id: "llm", title: "本地大模型", icon: "cpu", keywords: "本地大模型 模型 llama plamo hy-mt3 下载 并发 速度 推理 自检"))
        }
        list.append(contentsOf: [
            SettingsTabSpec(id: "external", title: "第三方 API", icon: "network", keywords: "第三方 api 接口 密钥 地址 模型 连接 外部"),
            SettingsTabSpec(id: "translation", title: "翻译偏好", icon: "globe", keywords: "翻译 偏好 参考文献 原文 保留"),
            SettingsTabSpec(id: "data", title: "数据与存储", icon: "externaldrive", keywords: "数据 存储 备份 恢复 迁移 目录 位置 缓存 隐私"),
            SettingsTabSpec(id: "advanced", title: "高级", icon: "slider.horizontal.3", keywords: "高级 日志 失败 原因 重试 覆盖率 待确认"),
        ])
        return list
    }

    private var tabs: [SettingsTabSpec] {
        Self.settingsTabSpecs(supportsLlama: BuildCapabilities.supportsLocalLlama)
    }

    private var visibleTabs: [SettingsTabSpec] {
        let q = navQuery.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if q.isEmpty { return tabs }
        return tabs.filter { $0.title.lowercased().contains(q) || $0.keywords.lowercased().contains(q) }
    }

    private var effectiveSection: String {
        tabs.contains(where: { $0.id == section }) ? section : "nmt"
    }

    var body: some View {
        HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 8) {
                Button {
                    dismissWindow(id: "settings")
                } label: {
                    HStack(spacing: 5) {
                        Image(systemName: "chevron.left")
                            .font(.system(size: 12, weight: .medium))
                        Text("返回")
                            .font(.system(size: 13, weight: .medium))
                    }
                    .foregroundStyle(Brand.secondary)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 4)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .padding(.horizontal, 12)
                .padding(.top, 16)

                HStack(spacing: 5) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 11))
                        .foregroundStyle(Brand.muted)
                    TextField("搜索设置…", text: $navQuery)
                        .textFieldStyle(.plain)
                        .font(.system(size: 12))
                    if !navQuery.isEmpty {
                        Button { navQuery = "" } label: {
                            Image(systemName: "xmark.circle.fill")
                                .font(.system(size: 11))
                                .foregroundStyle(Brand.muted)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal, 9)
                .padding(.vertical, 6)
                .background(Color.white, in: RoundedRectangle(cornerRadius: 7))
                .overlay(RoundedRectangle(cornerRadius: 7).stroke(Brand.border, lineWidth: 1))
                .padding(.horizontal, 14)
                .padding(.bottom, 6)

                VStack(alignment: .leading, spacing: 4) {
                    ForEach(visibleTabs) { t in
                        sideButton(title: t.title, icon: t.icon, id: t.id)
                    }
                    if visibleTabs.isEmpty {
                        Text("无匹配分类")
                            .font(.system(size: 12))
                            .foregroundStyle(Brand.muted)
                            .padding(.horizontal, 22)
                            .padding(.top, 8)
                    }
                }

                Spacer()

                HStack(spacing: 8) {
                    StatusDotView(healthy: appState.backendConnected, detail: appState.backendConnected ? "本地服务连接正常" : "本地服务未连接")
                    Text(appState.backendConnected ? "本地服务正常" : "未连接")
                        .font(.system(size: 11))
                        .foregroundStyle(Brand.secondary)
                }
                .padding(.horizontal, 18)
                .padding(.bottom, 16)
            }
            .frame(width: 196)
            .background(Brand.sidebar)

            Divider().overlay(Brand.border)

            Group {
                switch effectiveSection {
                case "nmt": NMTSettingsSection(appState: appState)
                case "llm":
                    if BuildCapabilities.supportsLocalLlama {
                        LocalModelSettingsSection(appState: appState)
                    } else {
                        NMTSettingsSection(appState: appState)
                    }
                case "external": ExternalAPISettingsSection(appState: appState)
                case "translation": TranslationPrefsSection(appState: appState)
                case "data": DataSettingsSection(appState: appState)
                case "advanced": AdvancedIssuesSection(appState: appState)
                default: NMTSettingsSection(appState: appState)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(Color.white)
        }
        .frame(minWidth: 800, minHeight: 560)
        .sheet(item: $appState.providerSwitchPrompt) { prompt in
            VStack(alignment: .leading, spacing: 14) {
                Text("切换翻译路线：释放不再使用的模型进程？")
                    .font(.system(size: 15, weight: .semibold))
                    .foregroundStyle(Brand.ink)
                Text("从「\(prompt.oldLabel)」切换到「\(prompt.newLabel)」后，以下进程不再被当前路线使用：")
                    .font(.system(size: 12.5))
                    .foregroundStyle(Brand.secondary)
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(prompt.items, id: \.self) { item in
                        HStack(spacing: 8) {
                            Image(systemName: "cpu")
                                .font(.system(size: 11))
                                .foregroundStyle(Brand.blue)
                            Text(item)
                                .font(.system(size: 12.5, weight: .medium))
                                .foregroundStyle(Brand.ink)
                        }
                        .padding(.horizontal, 10)
                        .padding(.vertical, 6)
                        .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 6))
                    }
                }
                Text("是否现在停止这些进程以释放内存？选择「保留运行」则继续留着它们。")
                    .font(.system(size: 12))
                    .foregroundStyle(Brand.muted)
                Divider().overlay(Brand.border)
                HStack(spacing: 10) {
                    Button("取消") { prompt.onChoose("cancel") }
                    Spacer()
                    Button("保留运行并切换") { prompt.onChoose("keep") }
                    Button("释放并切换") { prompt.onChoose("release") }
                        .buttonStyle(BluePrimaryButtonStyle())
                }
            }
            .padding(20)
            .frame(width: 470)
        }
    }

    private func sideButton(title: String, icon: String, id: String) -> some View {
        Button {
            section = id
        } label: {
            HStack(spacing: 8) {
                Image(systemName: icon)
                    .font(.system(size: 12.5))
                    .frame(width: 18)
                    .foregroundStyle(effectiveSection == id ? Brand.blue : Brand.secondary)
                Text(title)
                    .font(.system(size: 13, weight: effectiveSection == id ? .medium : .regular))
                    .foregroundStyle(effectiveSection == id ? Brand.blue : Brand.ink)
                Spacer()
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 8)
            .background(effectiveSection == id ? Brand.blueSoft : Color.clear, in: RoundedRectangle(cornerRadius: 7))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .padding(.horizontal, 10)
    }
}

/// Open section block matching Web SectionBlock: title, thin top rule, content (no heavy card box).
struct SettingsBlock<Content: View, Actions: View>: View {
    let title: String
    var subtitle: String? = nil
    @ViewBuilder let actions: () -> Actions
    @ViewBuilder let content: () -> Content

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 10) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(title)
                        .font(.system(size: 15.5, weight: .semibold))
                        .foregroundStyle(Brand.ink)
                    if let s = subtitle, !s.isEmpty {
                        Text(s)
                            .font(.system(size: 11.5))
                            .foregroundStyle(Brand.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                Spacer(minLength: 8)
                actions()
            }
            Rectangle().fill(Brand.border).frame(height: 1)
            VStack(alignment: .leading, spacing: 8) { content() }
        }
    }
}

extension SettingsBlock where Actions == EmptyView {
    init(title: String, subtitle: String? = nil, @ViewBuilder content: @escaping () -> Content) {
        self.title = title
        self.subtitle = subtitle
        self.actions = { EmptyView() }
        self.content = content
    }
}

struct LocalModelSettingsSection: View {
    @ObservedObject var appState: AppState
    @State private var busy = false
    @State private var message = ""
    @State private var testSample = ""
    @State private var switchingModel = false
    @State private var switchMessage = ""
    @State private var maxConcSel = 1
    @State private var batchSizeSel = 5
    @State private var speedLoaded = false
    @State private var speedSaving = false
    @State private var showAdvanced = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                Text("本地大模型")
                    .font(.system(size: 20, weight: .semibold))
                    .foregroundStyle(Brand.ink)

                VStack(alignment: .leading, spacing: 8) {
                    Text("本地推理状态")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(Brand.ink)
                    HStack(spacing: 8) {
                        StatusDotView(healthy: appState.backendConnected && (appState.modelStatus?.serverRunning ?? false), detail: appState.modelStatus?.detail ?? "")
                        Text(statusLine)
                            .font(.system(size: 12.5))
                            .foregroundStyle(Brand.secondary)
                    }
                    HStack(spacing: 8) {
                        Text("当前提供方：" + providerLabel)
                            .font(.system(size: 11.5))
                            .foregroundStyle(Brand.muted)
                        if currentProvider != "llama_cpp" {
                            Button("改用本地大模型") {
                                Task { @MainActor in
                                    let ok = await appState.requestProviderSwitch(to: "llama_cpp") { autoStop in
                                        try await appState.api?.updateModelSettings(["provider": "llama_cpp"], autoStopLlama: autoStop)
                                    }
                                    if ok { message = "已启用内置本地 llama.cpp 大模型" }
                                }
                            }
                            .controlSize(.small)
                        }
                    }
                }

                Divider().overlay(Brand.border)

                VStack(alignment: .leading, spacing: 12) {
                    Text("本地模型版本")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(Brand.ink)

                    let catalog = appState.modelStatus?.catalog ?? []
                    if catalog.isEmpty {
                        Text("正在读取本地模型列表…")
                            .font(.system(size: 12))
                            .foregroundStyle(Brand.muted)
                    } else {
                        ForEach(catalog) { item in
                            let providerLocal = (appState.modelStatus?.provider ?? "llama_cpp") == "llama_cpp"
                            let isCurrent = item.selected && providerLocal && !(appState.modelStatus?.customModelActive ?? false)
                            let isDefaultLocalSpec = item.selected && !providerLocal
                            HStack(alignment: .center, spacing: 12) {
                                VStack(alignment: .leading, spacing: 4) {
                                    HStack(spacing: 8) {
                                        Text(item.name)
                                            .font(.system(size: 13.5, weight: .medium))
                                            .foregroundStyle(Brand.ink)
                                        if isCurrent || isDefaultLocalSpec {
                                            Text(isCurrent ? "当前使用" : "默认本地型号")
                                                .font(.system(size: 11, weight: .medium))
                                                .foregroundStyle(Brand.blue)
                                                .padding(.horizontal, 7)
                                                .padding(.vertical, 2)
                                                .background(Brand.blueSoft, in: Capsule())
                                        }
                                    }
                                    Text("\(item.sizeDisplay) · 建议内存 \(item.minRamGb) GB · \(item.installed ? "已下载" : "未下载")")
                                        .font(.system(size: 11.5))
                                        .foregroundStyle(Brand.muted)
                                }
                                Spacer()
                                if !isCurrent {
                                    Button(item.installed && (appState.modelStatus?.binaryInstalled ?? false) ? "切换到此模型" : (item.installed ? "启用到此模型" : "下载并启用")) {
                                        confirmSwitchModel(item)
                                    }
                                    .buttonStyle(.bordered)
                                    .disabled(switchingModel || busy)
                                }
                            }
                            .padding(.vertical, 4)
                        }
                    }

                    if switchingModel || (appState.modelStatus?.downloadActive ?? false) {
                        let pct = appState.modelStatus?.downloadPercent ?? 0
                        VStack(alignment: .leading, spacing: 5) {
                            HStack(spacing: 10) {
                                ProgressView(value: pct, total: 100)
                                    .frame(width: 220)
                                    .tint(Brand.blue)
                                Text("\(Int(pct))%")
                                    .font(.system(size: 11, design: .monospaced))
                                    .foregroundStyle(Brand.secondary)
                            }
                            Text(switchProgressText)
                                .font(.system(size: 11.5))
                                .foregroundStyle(Brand.secondary)
                        }
                    }
                    if !switchMessage.isEmpty {
                        Text(switchMessage)
                            .font(.system(size: 12))
                            .foregroundStyle(Brand.secondary)
                            .textSelection(.enabled)
                    }
                }

                Divider().overlay(Brand.border)

                VStack(alignment: .leading, spacing: 10) {
                    Text("翻译速度与并发")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(Brand.ink)
                    HStack(spacing: 18) {
                        HStack(spacing: 8) {
                            Text("并发批数")
                                .font(.system(size: 12))
                                .foregroundStyle(Brand.secondary)
                            Picker("", selection: $maxConcSel) {
                                Text("1（单批稳妥）").tag(1)
                                Text("2（双批并发）").tag(2)
                            }
                            .pickerStyle(.segmented)
                            .frame(width: 210)
                            .onChange(of: maxConcSel) { _, newVal in saveSpeed(concurrency: newVal, batch: nil) }
                        }
                        HStack(spacing: 8) {
                            Text("每批句数")
                                .font(.system(size: 12))
                                .foregroundStyle(Brand.secondary)
                            Picker("", selection: $batchSizeSel) {
                                Text("5 句").tag(5)
                                Text("8 句").tag(8)
                                Text("10 句").tag(10)
                            }
                            .frame(width: 96)
                            .onChange(of: batchSizeSel) { _, newVal in saveSpeed(concurrency: nil, batch: newVal) }
                        }
                    }
                    Text("PLaMo 默认使用 4 路并发翻译；Hy-MT3 在 16GB 及以上机型推荐「并发 2 + 每批 8 句」。")
                        .font(.system(size: 11))
                        .foregroundStyle(Brand.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }

                Divider().overlay(Brand.border)

                Text("模型控制与自检")
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(Brand.ink)

                HStack(spacing: 10) {
                    Button("启动本地模型") {
                        runLocal { try await appState.api?.startModel(); message = "已启动本地模型" }
                    }
                    Button("停止本地模型") {
                        runLocal { try await appState.api?.stopModel(); message = "已停止本地模型" }
                    }
                    Button("真实翻译自检") {
                        busy = true
                        Task { @MainActor in
                            defer { busy = false }
                            do {
                                let r = try await appState.api?.testModel()
                                message = (r?.ok == true) ? "自检通过（\(Int(r?.latencyMs ?? 0)) ms）" : (r?.message ?? "自检未通过")
                                testSample = r?.sampleZh ?? ""
                            } catch {
                                message = error.localizedDescription
                                testSample = ""
                            }
                        }
                    }
                    .disabled(busy)
                }
                .controlSize(.regular)

                if busy { ProgressView().scaleEffect(0.8) }
                if !message.isEmpty {
                    Text(message)
                        .font(.system(size: 12))
                        .foregroundStyle(Brand.secondary)
                        .textSelection(.enabled)
                }
                if !testSample.isEmpty {
                    Text("译文示例：\(testSample)")
                        .font(.system(size: 12))
                        .foregroundStyle(Brand.ink)
                        .textSelection(.enabled)
                        .padding(10)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 7))
                }

                if BuildCapabilities.supportsLocalLlama {
                    Divider().overlay(Brand.border)
                    DisclosureGroup("高级设置", isExpanded: $showAdvanced) {
                        ProviderAdvancedOCRPanel(appState: appState, route: "llama")
                    }
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(Brand.ink)
                }
            }
            .padding(28)
        }
        .onAppear {
            loadSpeedSettings()
        }
    }

    private var currentProvider: String {
        appState.modelStatus?.provider ?? "llama_cpp"
    }

    private var providerLabel: String {
        switch currentProvider {
        case "ct2_nmt": return "CTranslate2 + OPUS-MT 本地机翻"
        case "external_api": return "第三方 API"
        case "ollama": return "本地 Ollama"
        default: return "内置 llama.cpp 本地大模型"
        }
    }

    private var statusLine: String {
        guard let ms = appState.modelStatus else { return "正在读取本地模型状态…" }
        if ms.provider == "ct2_nmt" { return "本地 llama 已停止（当前默认使用 CTranslate2 本地机翻）" }
        if ms.provider == "external_api" { return "本地 llama 已停止（当前正使用第三方 API）" }
        if ms.customModelActive { return "当前使用自定义模型路径文件" }
        if ms.serverRunning { return "本地模型运行中" }
        return "本地模型未运行（翻译任务触发或点击启动时按需加载）"
    }

    private var switchProgressText: String {
        if let ms = appState.modelStatus, !ms.downloadFilename.isEmpty { return ms.downloadFilename }
        return switchMessage.isEmpty ? "正在下载/加载模型并执行真实翻译自检…" : switchMessage
    }

    private func loadSpeedSettings() {
        guard !speedLoaded else { return }
        speedLoaded = true
        Task { @MainActor in
            if let env = try? await appState.api?.fetchSettingsEnvelope() {
                if let mc = env.settings.model.maxConcurrency { maxConcSel = mc }
                if let bs = env.settings.model.batchSentences { batchSizeSel = bs }
            }
        }
    }

    private func saveSpeed(concurrency: Int?, batch: Int?) {
        guard !speedSaving else { return }
        speedSaving = true
        Task { @MainActor in
            defer { speedSaving = false }
            var patch: [String: Any] = [:]
            if let c = concurrency { patch["max_concurrency"] = c }
            if let b = batch { patch["batch_sentences"] = b }
            do {
                try await appState.api?.updateModelSettings(patch)
                message = "翻译速度设置已保存（对后续翻译任务立即生效；并发切换在下次启动本地模型时应用槽位数）"
            } catch {
                message = error.localizedDescription
                if concurrency != nil { maxConcSel = 1 }
            }
        }
    }

    private func confirmSwitchModel(_ item: ModelCatalogEntry) {
        let alert = NSAlert()
        alert.messageText = "切换到 \(item.shortName)？"
        let hasBinary = appState.modelStatus?.binaryInstalled ?? false
        if item.installed && hasBinary {
            alert.informativeText = "将卸载当前模型并加载所选模型（约需 10–30 秒），完成后自动执行翻译自检。正在排队的翻译任务会自动继续。"
        } else if item.installed {
            alert.informativeText = "本机尚未安装 llama.cpp 推理运行时，将自动下载推理运行时（约 18 MB）并加载该模型、执行自检。"
        } else {
            alert.informativeText = "所选模型尚未下载（约 \(item.sizeDisplay)）\(hasBinary ? "" : "，且将一并下载推理运行时")，会自动下载、校验 SHA-256、启动并自检。"
        }
        alert.addButton(withTitle: item.installed && hasBinary ? "切换模型" : "下载并启用")
        alert.addButton(withTitle: "取消")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        startModelSwitch(item, includeRuntime: !hasBinary || !item.installed)
    }

    private func startModelSwitch(_ item: ModelCatalogEntry, includeRuntime: Bool) {
        Task { @MainActor in
            let accepted = await appState.requestProviderSwitch(to: "llama_cpp") { autoStop in
                try await appState.api?.updateModelSettings(["provider": "llama_cpp"], autoStopLlama: autoStop)
            }
            guard accepted else {
                switchMessage = "已取消切换。"
                return
            }
            switchingModel = true
            switchMessage = "正在准备本地模型 \(item.shortName)…"
            do {
                if includeRuntime {
                    try await appState.api?.installModel(modelKey: item.key)
                } else {
                    try await appState.api?.switchLocalModel(modelKey: item.key)
                }
                await appState.refreshModelStatus()
                for _ in 0..<300 {
                    try? await Task.sleep(nanoseconds: 1_500_000_000)
                    await appState.refreshModelStatus()
                    let ms = appState.modelStatus
                    let active = ms?.downloadActive ?? false
                    let st = ms?.state ?? ""
                    if !active && st != "starting" && st != "installing" {
                        switchingModel = false
                        if st == "running" {
                            switchMessage = "本地模型已就绪（\(item.shortName)），自检通过。"
                        } else if let err = ms?.lastError, !err.isEmpty {
                            switchMessage = "模型准备未完成：\(err)"
                        } else {
                            switchMessage = "本地模型已安装完成（当前状态：\(st)）。"
                        }
                        return
                    }
                }
                switchingModel = false
                switchMessage = "模型任务仍在后台进行，可稍后查看进度。"
            } catch {
                switchingModel = false
                switchMessage = error.localizedDescription
            }
        }
    }

    private func runLocal(_ op: @escaping () async throws -> Void) {
        busy = true
        Task { @MainActor in
            defer { busy = false }
            do {
                try await op()
                await appState.refreshModelStatus()
            } catch {
                message = error.localizedDescription
            }
        }
    }
}

struct ExternalAPISettingsSection: View {
    @State private var showAdvanced = false
    @ObservedObject var appState: AppState
    @State private var baseURL = ""
    @State private var modelName = ""
    @State private var apiKey = ""
    @State private var keySet = false
    @State private var availModels: [String] = []
    @State private var probeMessage = ""
    @State private var message = ""
    @State private var selfTestMessage = ""
    @State private var sampleZh = ""
    @State private var busy: String?
    @State private var loaded = false
    @State private var isExternalActive = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                Text("第三方 API")
                    .font(.system(size: 20, weight: .semibold))
                    .foregroundStyle(Brand.ink)

                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        Circle()
                            .fill(isExternalActive ? Brand.blue : Color.gray.opacity(0.5))
                            .frame(width: 8, height: 8)
                        Text(isExternalActive
                             ? (BuildCapabilities.supportsLocalLlama ? "第三方 API 已启用（本地 llama 已停止）" : "第三方 API 已启用")
                             : "第三方 API 当前未启用（当前未接管翻译）")
                            .font(.system(size: 12.5))
                            .foregroundStyle(Brand.secondary)
                    }
                    Text(BuildCapabilities.supportsLocalLlama
                         ? "仅在点击「保存并启用」后启用第三方接口并自动停止本地 llama；「检测连接并获取模型」仅测试接口连通性，不会切换模型。"
                         : "仅在点击「保存并启用」后启用第三方接口；「检测连接并获取模型」仅测试接口连通性，不会切换翻译方式。")
                        .font(.system(size: 11.5))
                        .foregroundStyle(Brand.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }

                SettingsBlock(title: "接口配置") {
                    VStack(alignment: .leading, spacing: 5) {
                        Text("第三方 API 地址（Base URL）")
                            .font(.system(size: 12.5, weight: .medium))
                            .foregroundStyle(Brand.ink)
                        TextField("http://192.168.1.100:8888/v1", text: $baseURL)
                            .textFieldStyle(.roundedBorder)
                            .font(.system(size: 12.5))
                            .disabled(!loaded)
                    }

                    VStack(alignment: .leading, spacing: 5) {
                        Text("模型名称（model id）")
                            .font(.system(size: 12.5, weight: .medium))
                            .foregroundStyle(Brand.ink)
                        TextField("Hy-MT3-7B-Q4_K_M", text: $modelName)
                            .textFieldStyle(.roundedBorder)
                            .font(.system(size: 12.5))
                            .disabled(!loaded)
                    }

                    if !availModels.isEmpty {
                        HStack {
                            Text("接口返回的可用模型")
                                .font(.system(size: 12))
                                .foregroundStyle(Brand.secondary)
                            Spacer()
                            Picker("", selection: $modelName) {
                                ForEach(Array(Set([modelName] + availModels).filter { !$0.isEmpty }).sorted(), id: \.self) { m in
                                    Text(m).tag(m)
                                }
                            }
                            .labelsHidden()
                            .frame(maxWidth: 280, alignment: .leading)
                            .disabled(!loaded)
                        }
                    }

                    VStack(alignment: .leading, spacing: 5) {
                        Text(keySet ? "API Key（已保存）" : "API Key")
                            .font(.system(size: 12.5, weight: .medium))
                            .foregroundStyle(Brand.ink)
                        HStack {
                            SecureField(keySet ? "留空保持原密钥不变" : "输入 Bearer 密钥（可选）", text: $apiKey)
                                .textFieldStyle(.roundedBorder)
                                .disabled(!loaded)
                            if keySet {
                                Button("清除") {
                                    runBusy("clear") {
                                        try await appState.api?.updateModelSettings(["external_api_key_clear": true])
                                        keySet = false
                                        apiKey = ""
                                        message = "已清除保存的第三方密钥"
                                    }
                                }
                                .disabled(busy != nil || !loaded)
                            }
                        }
                        Text("密钥仅保存在本机数据库，界面不回显明文。")
                            .font(.system(size: 11))
                            .foregroundStyle(Brand.muted)
                    }
                }

                VStack(alignment: .leading, spacing: 12) {
                    HStack(spacing: 10) {
                        Button("保存并启用") {
                            let trimmedURL = baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
                            guard !trimmedURL.isEmpty else { message = "请先填写第三方 API 地址（Base URL）"; return }
                            busy = "save"
                            Task { @MainActor in
                                defer { busy = nil }
                                let ok = await appState.requestProviderSwitch(to: "external_api") { autoStop in
                                    try await self.savePatch(enableExternal: true, autoStopLlama: autoStop)
                                }
                                if ok {
                                    isExternalActive = true
                                    message = BuildCapabilities.supportsLocalLlama
                                        ? "已保存并启用第三方 API（本地 llama 已按选择处理）"
                                        : "已保存并启用第三方 API"
                                } else {
                                    message = "已取消启用第三方 API。"
                                }
                            }
                        }
                        .buttonStyle(BluePrimaryButtonStyle())
                        .disabled(busy != nil || !loaded)

                        Button("检测连接并获取模型") {
                            let trimmedURL = baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
                            guard !trimmedURL.isEmpty else { message = "请先填写第三方 API 地址（Base URL）"; return }
                            busy = "probe"
                            Task { @MainActor in
                                defer { busy = nil }
                                do {
                                    let r = try await appState.api?.probeExternalAPI(baseURL: trimmedURL, model: modelName.trimmingCharacters(in: .whitespaces), apiKey: apiKey)
                                    probeMessage = r?.message ?? ""
                                    if let models = r?.models { availModels = models }
                                    if r?.ok == true {
                                        try await savePatch(enableExternal: false)
                                    }
                                    apiKey = ""
                                } catch {
                                    probeMessage = error.localizedDescription
                                }
                            }
                        }
                        .disabled(busy != nil || !loaded)

                        Button("真实翻译自检") {
                            guard !baseURL.trimmingCharacters(in: .whitespaces).isEmpty else { message = "请先填写第三方 API 地址（Base URL）"; return }
                            busy = "selftest"
                            Task { @MainActor in
                                defer { busy = nil }
                                let ok = await appState.requestProviderSwitch(to: "external_api") { autoStop in
                                    try await self.savePatch(enableExternal: true, autoStopLlama: autoStop)
                                }
                                guard ok else { return }
                                do {
                                    let r = try await appState.api?.testModel()
                                    selfTestMessage = (r?.ok == true) ? "自检通过（\(Int(r?.latencyMs ?? 0)) ms）" : (r?.message ?? "自检未通过")
                                    sampleZh = r?.sampleZh ?? ""
                                } catch {
                                    selfTestMessage = error.localizedDescription
                                    sampleZh = ""
                                }
                            }
                        }
                        .disabled(busy != nil || !loaded)
                    }

                    if !probeMessage.isEmpty {
                        Text(probeMessage)
                            .font(.system(size: 12))
                            .foregroundStyle(Brand.secondary)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if !message.isEmpty {
                        Text(message)
                            .font(.system(size: 12))
                            .foregroundStyle(Brand.secondary)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if !selfTestMessage.isEmpty {
                        VStack(alignment: .leading, spacing: 8) {
                            Text(selfTestMessage)
                                .font(.system(size: 12))
                                .foregroundStyle(Brand.secondary)
                            if !sampleZh.isEmpty {
                                Text("译文：\(sampleZh)")
                                    .font(.system(size: 12))
                                    .foregroundStyle(Brand.ink)
                                    .textSelection(.enabled)
                                    .padding(10)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 7))
                            }
                        }
                    }
                }

                if BuildCapabilities.supportsLocalLlama {
                    Divider().overlay(Brand.border)
                    DisclosureGroup("高级设置", isExpanded: $showAdvanced) {
                        ProviderAdvancedOCRPanel(appState: appState, route: "api")
                    }
                    .font(.system(size: 15.5, weight: .semibold))
                    .foregroundStyle(Brand.ink)
                }
            }
            .padding(28)
            .frame(maxWidth: 680, alignment: .leading)
        }
        .background(Color.white)
        .onAppear { loadIfNeeded() }
    }

    private func loadIfNeeded() {
        guard !loaded, let api = appState.api else { return }
        Task { @MainActor in
            if let env = try? await api.fetchSettingsEnvelope() {
                baseURL = env.settings.model.externalBaseUrl ?? ""
                modelName = env.settings.model.externalModel ?? ""
                keySet = env.settings.model.externalApiKeySet ?? false
                isExternalActive = (env.settings.model.provider == "external_api") || (appState.modelStatus?.provider == "external_api")
                if let stObj = try? await api.getJSON("/api/model/status"),
                   let ext = stObj["external_api"] as? [String: Any],
                   let models = ext["models"] as? [String] {
                    availModels = models
                }
                loaded = true
            }
        }
    }

    private func savePatch(enableExternal: Bool, autoStopLlama: Bool = true) async throws {
        var patch: [String: Any] = [
            "external_base_url": baseURL.trimmingCharacters(in: .whitespacesAndNewlines),
            "external_model": modelName.trimmingCharacters(in: .whitespacesAndNewlines),
        ]
        if enableExternal { patch["provider"] = "external_api" }
        if !apiKey.isEmpty { patch["external_api_key"] = apiKey }
        try await appState.api?.updateModelSettings(patch, autoStopLlama: autoStopLlama)
        if !apiKey.isEmpty { keySet = true }
        apiKey = ""
        await appState.refreshModelStatus()
    }

    private func runBusy(_ key: String, op: @escaping () async throws -> Void) {
        busy = key
        Task { @MainActor in
            defer { busy = nil }
            do {
                try await op()
            } catch {
                message = error.localizedDescription
            }
        }
    }
}

struct TranslationPrefsSection: View {
    @ObservedObject var appState: AppState
    @State private var preserveReferences = true
    @State private var loaded = false
    @State private var message = ""

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                Text("翻译偏好")
                    .font(.system(size: 20, weight: .semibold))
                    .foregroundStyle(Brand.ink)

                SettingsBlock(title: "内容规则") {
                    HStack(alignment: .center, spacing: 16) {
                        VStack(alignment: .leading, spacing: 5) {
                            Text("参考文献列表默认保留原文")
                                .font(.system(size: 13.5, weight: .medium))
                                .foregroundStyle(Brand.ink)
                            Text("参考文献不送模型翻译，保留作者、期刊与 DOI，仍可手动编辑。")
                                .font(.system(size: 12))
                                .foregroundStyle(Brand.muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 12)
                        Toggle("", isOn: Binding(
                            get: { preserveReferences },
                            set: { v in
                                preserveReferences = v
                                save(v)
                            }
                        ))
                        .labelsHidden()
                        .toggleStyle(.switch)
                        .disabled(!loaded)
                    }
                    .padding(.vertical, 4)

                    if !message.isEmpty {
                        Text(message)
                            .font(.system(size: 11.5))
                            .foregroundStyle(Brand.secondary)
                    }
                }
            }
            .padding(28)
            .frame(maxWidth: 680, alignment: .leading)
        }
        .background(Color.white)
        .task { await load() }
    }

    private func load() async {
        guard !loaded, let api = appState.api else { return }
        if let obj = try? await api.getJSON("/api/settings"),
           let s = obj["settings"] as? [String: Any],
           let tr = s["translation"] as? [String: Any] {
            preserveReferences = (tr["preserve_references"] as? Bool) ?? true
            loaded = true
        }
    }

    private func save(_ value: Bool) {
        guard let api = appState.api else { return }
        Task { @MainActor in
            do {
                try await api.updateTranslationSettings(["preserve_references": value])
                message = "已保存，对后续翻译立即生效。"
            } catch {
                message = error.localizedDescription
            }
        }
    }
}

struct DataSettingsSection: View {
    @ObservedObject var appState: AppState
    @State private var dataDirText = "读取中…"
    @State private var storage: [String: Any]?
    @State private var backups: [[String: Any]] = []
    @State private var backupBusy = false
    @State private var restoreBusy: String?
    @State private var verifiedMsg: [String: String] = [:]

    @State private var targetDir = ""
    @State private var includeModels = true
    @State private var trashOld = false
    @State private var migrateBusy = false
    @State private var migrateResult: [String: Any]?
    @State private var message = ""

    private func fmtBytes(_ v: Any?) -> String {
        let n = (v as? NSNumber)?.int64Value ?? 0
        return ByteCountFormatter.string(fromByteCount: n, countStyle: .file)
    }

    private func shortDate(_ s: String) -> String {
        var t = s.replacingOccurrences(of: "T", with: " ")
        if let dot = t.firstIndex(of: ".") { t = String(t[..<dot]) }
        return String(t.prefix(16))
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 26) {
                Text("数据与存储")
                    .font(.system(size: 20, weight: .semibold))
                    .foregroundStyle(Brand.ink)

                if restoreBusy != nil {
                    HStack(spacing: 8) {
                        ProgressView().scaleEffect(0.7).frame(width: 14, height: 14)
                        Text("正在执行备份恢复与完整性校验，请勿关闭应用…")
                            .font(.system(size: 12))
                            .foregroundStyle(Brand.ink)
                    }
                }

                SettingsBlock(title: "存储位置与健康状态") {
                    HStack(alignment: .center, spacing: 12) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text("当前数据目录")
                                .font(.system(size: 13, weight: .medium))
                                .foregroundStyle(Brand.ink)
                            Text(dataDirText)
                                .font(.system(size: 11.5, design: .monospaced))
                                .foregroundStyle(Brand.muted)
                                .textSelection(.enabled)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer()
                        Button("在访达中打开") {
                            Task { await appState.revealDataDirectory() }
                        }
                        .controlSize(.small)
                    }
                    .padding(.vertical, 4)

                    let sb = storage?["size_bytes"] as? [String: Any] ?? [:]
                    let disk = storage?["disk"] as? [String: Any] ?? [:]
                    HStack(spacing: 28) {
                        storageTile("文献 PDF", fmtBytes(sb["pdfs"]))
                        storageTile("本地模型", fmtBytes(sb["models"]))
                        storageTile("备份文件", fmtBytes(sb["backups"]))
                        storageTile("磁盘剩余", fmtBytes(disk["free_bytes"]))
                    }
                    .padding(.vertical, 4)

                    if (storage?["locked_by_env"] as? Bool) == true {
                        Text("当前数据目录由环境变量锁定，迁移前请先移除该环境变量。")
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(Brand.ink)
                    }

                    let counts = storage?["counts"] as? [String: Any] ?? [:]
                    let health = storage?["health"] as? [String: Any] ?? [:]
                    let healthOk = (health["ok"] as? Bool) ?? true
                    HStack {
                        Text("共 \((counts["documents"] as? NSNumber)?.intValue ?? 0) 篇文献，\((counts["sentences"] as? NSNumber)?.intValue ?? 0) 句，\((counts["edit_history"] as? NSNumber)?.intValue ?? 0) 条修改记录")
                            .font(.system(size: 12))
                            .foregroundStyle(Brand.muted)
                        Spacer()
                        Text(healthOk ? "数据库完整性检查通过" : "数据库异常，请立即备份/恢复")
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(healthOk ? Brand.blue : Brand.ink)
                    }

                    Divider().overlay(Brand.border)

                    HStack(alignment: .center, spacing: 12) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text("临时缓存")
                                .font(.system(size: 13, weight: .medium))
                                .foregroundStyle(Brand.ink)
                            Text("清理导出文件与 PDF 预览缓存，不影响原文与译文。")
                                .font(.system(size: 11.5))
                                .foregroundStyle(Brand.muted)
                        }
                        Spacer()
                        Button("清理预览与导出缓存") {
                            guard let api = appState.api else { return }
                            Task { @MainActor in
                                try? await api.clearExportCache()
                                message = "导出缓存已清理"
                                await refreshAll()
                            }
                        }
                        .controlSize(.small)
                    }
                }

                SettingsBlock(title: "备份与恢复", actions: {
                    HStack(spacing: 8) {
                        Button(backupBusy ? "正在创建…" : "立即创建备份") { createBackup() }
                            .controlSize(.small)
                            .disabled(backupBusy || restoreBusy != nil)
                        Button("从电脑选择备份恢复 (.zip)") { pickBackupZip() }
                            .controlSize(.small)
                            .disabled(restoreBusy != nil)
                    }
                }) {
                    if backups.isEmpty {
                        Text("尚未创建本地备份。备份包含原始 PDF、译文、修改历史与设置（不含模型权重）。")
                            .font(.system(size: 12))
                            .foregroundStyle(Brand.muted)
                            .padding(.vertical, 4)
                            .fixedSize(horizontal: false, vertical: true)
                    } else {
                        ForEach(backups.indices, id: \.self) { idx in
                            let b = backups[idx]
                            let fn = (b["filename"] as? String) ?? ""
                            VStack(alignment: .leading, spacing: 6) {
                                HStack(alignment: .center, spacing: 10) {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(fn)
                                            .font(.system(size: 12, weight: .medium))
                                            .foregroundStyle(Brand.ink)
                                            .textSelection(.enabled)
                                            .fixedSize(horizontal: false, vertical: true)
                                        Text(backupSubtitle(b))
                                            .font(.system(size: 11))
                                            .foregroundStyle(Brand.muted)
                                    }
                                    Spacer()
                                    Button("校验") { verifyBackupFile(fn) }
                                        .controlSize(.small)
                                    Button("恢复") { confirmRestore(fn) }
                                        .controlSize(.small)
                                        .disabled(restoreBusy != nil)
                                }
                                if let vm = verifiedMsg[fn], !vm.isEmpty {
                                    Text(vm)
                                        .font(.system(size: 11))
                                        .foregroundStyle(Brand.blue)
                                }
                            }
                            .padding(.vertical, 4)
                            if idx < backups.count - 1 {
                                Divider().overlay(Brand.border)
                            }
                        }
                    }
                }

                SettingsBlock(title: "迁移数据目录") {
                    TextField("输入新数据目录的绝对路径（须为空文件夹或尚不存在）", text: $targetDir)
                        .textFieldStyle(.roundedBorder)
                        .font(.system(size: 12, design: .monospaced))
                    Toggle("同时复制本地模型权重（约 1.3–1.8 GiB）", isOn: $includeModels)
                        .toggleStyle(.checkbox)
                        .font(.system(size: 12))
                        .foregroundStyle(Brand.secondary)
                    Toggle("迁移后把原位置副本移入 macOS 废纸篓（可恢复）", isOn: $trashOld)
                        .toggleStyle(.checkbox)
                        .font(.system(size: 12))
                        .foregroundStyle(Brand.secondary)
                    HStack {
                        Spacer()
                        Button(migrateBusy ? "正在复制与验证…" : "开始安全迁移") { confirmMigrate() }
                            .controlSize(.small)
                            .buttonStyle(BluePrimaryButtonStyle())
                            .disabled(targetDir.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || migrateBusy)
                    }

                    if let mr = migrateResult {
                        Divider().overlay(Brand.border)
                        VStack(alignment: .leading, spacing: 4) {
                            Text("迁移完成并已切换到新位置")
                                .font(.system(size: 12, weight: .medium))
                                .foregroundStyle(Brand.blue)
                            Text("新位置：\(mr["new_data_dir"] as? String ?? "")")
                                .font(.system(size: 11.5))
                                .foregroundStyle(Brand.ink)
                                .textSelection(.enabled)
                            if (mr["old_moved_to_trash"] as? Bool) == true {
                                Text("原位置副本已移入废纸篓：\((mr["trash_path"] as? String) ?? (mr["previous_data_dir"] as? String) ?? "")")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(Brand.muted)
                                    .textSelection(.enabled)
                            } else {
                                Text("旧副本仍保留在：\(mr["previous_data_dir"] as? String ?? "")（确认无误后可手动删除）")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(Brand.muted)
                                    .textSelection(.enabled)
                            }
                        }
                        .fixedSize(horizontal: false, vertical: true)
                    }
                }

                SettingsBlock(title: "纯本地与隐私说明") {
                    Text(BuildCapabilities.supportsLocalLlama
                         ? "纯本地模式下，正文翻译与图内 OCR 都在本机运行，本地 llama-server 只监听 127.0.0.1 并使用随机鉴权密钥。论文与译文数据库保存在上述数据目录中。"
                         : "文献 PDF 与译文数据库均保存在上述数据目录中，本地推理在本机完成，不依赖外部进程。")
                        .font(.system(size: 12))
                        .foregroundStyle(Brand.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }

                if !message.isEmpty {
                    Text(message)
                        .font(.system(size: 12))
                        .foregroundStyle(Brand.secondary)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(28)
            .frame(maxWidth: 720, alignment: .leading)
        }
        .background(Color.white)
        .task { await refreshAll() }
    }

    private func storageTile(_ title: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.system(size: 11)).foregroundStyle(Brand.muted)
            Text(value).font(.system(size: 13, weight: .semibold)).foregroundStyle(Brand.ink)
        }
    }

    private func backupSubtitle(_ b: [String: Any]) -> String {
        let date = shortDate((b["created_at"] as? String) ?? (b["modified_at"] as? String) ?? "")
        var s = "\(date) · \(fmtBytes(b["size_bytes"]))"
        if let dc = (b["document_count"] as? NSNumber)?.intValue {
            s += " · \(dc) 篇文献"
        }
        if (b["is_pre_restore"] as? Bool) == true {
            s += " · 恢复前自动备份"
        }
        return s
    }

    private func refreshAll() async {
        guard let api = appState.api else { return }
        if let st = try? await api.fetchStorageInfo() { storage = st }
        if let bk = try? await api.fetchBackups() { backups = bk }
        if let env = try? await api.fetchSettingsEnvelope(), let d = env.app.dataDir {
            dataDirText = d
        } else if let st = storage, let d = st["data_dir"] as? String {
            dataDirText = d
        }
    }

    private func createBackup() {
        guard let api = appState.api, !backupBusy else { return }
        backupBusy = true
        Task { @MainActor in
            defer { backupBusy = false }
            do {
                let r = try await api.createBackup()
                let dc = (r["document_count"] as? NSNumber)?.intValue ?? 0
                let sc = (r["sentence_count"] as? NSNumber)?.intValue ?? 0
                message = "备份创建成功：\(dc) 篇文献、\(sc) 个句子已备份并通过完整性校验（\(fmtBytes(r["size_bytes"]))）。"
                await refreshAll()
            } catch {
                message = error.localizedDescription
            }
        }
    }

    private func verifyBackupFile(_ filename: String) {
        guard let api = appState.api, !filename.isEmpty else { return }
        Task { @MainActor in
            do {
                let r = try await api.verifyBackup(filename: filename)
                let fc = (r["file_count"] as? NSNumber)?.intValue ?? 0
                verifiedMsg[filename] = "校验通过：\(fc) 个 PDF，数据库与哈希完整。"
            } catch {
                message = "备份校验未通过：\(error.localizedDescription)"
            }
        }
    }

    private func confirmRestore(_ filename: String) {
        Task { @MainActor in
            let alert = NSAlert()
            alert.messageText = "从此备份恢复数据？"
            alert.informativeText = "备份文件：\(filename)\n\n恢复会先完整校验压缩包哈希与数据库完整性，并自动为当前数据创建一份安全备份。随后用备份内容还原文献库、译文、人工修改与设置。还原期间后台翻译短暂暂停。\n\n如果恢复过程中出现异常，应用会自动回滚到当前数据。"
            alert.addButton(withTitle: "校验并恢复")
            alert.addButton(withTitle: "取消")
            guard alert.runModal() == .alertFirstButtonReturn, let api = appState.api else { return }
            restoreBusy = filename
            defer { restoreBusy = nil }
            do {
                let r = try await api.restoreBackup(filename: filename)
                message = "数据恢复成功：\(r["message"] as? String ?? "已恢复")"
                await refreshAll()
                await appState.refreshLibrary(silent: false)
                await appState.refreshModelStatus()
            } catch {
                message = "恢复未完成：\(error.localizedDescription)"
            }
        }
    }

    private func pickBackupZip() {
        Task { @MainActor in
            let panel = NSOpenPanel()
            panel.allowedContentTypes = [UTType.zip]
            panel.canChooseFiles = true
            panel.canChooseDirectories = false
            panel.allowsMultipleSelection = false
            guard panel.runModal() == .OK, let url = panel.url, let api = appState.api else { return }
            var sizeStr = ""
            if let attrs = try? FileManager.default.attributesOfItem(atPath: url.path), let sz = attrs[.size] as? NSNumber {
                sizeStr = fmtBytes(sz)
            }
            let alert = NSAlert()
            alert.messageText = "从电脑上的备份文件恢复？"
            alert.informativeText = "已选择文件：\(url.lastPathComponent)（\(sizeStr)）。应用会先进行 SHA-256 与数据库完整性校验，全部通过且自动备份当前数据后才会切换恢复；损坏或不兼容的备份会被直接拒绝，不影响当前数据。"
            alert.addButton(withTitle: "上传并安全恢复")
            alert.addButton(withTitle: "取消")
            guard alert.runModal() == .alertFirstButtonReturn else { return }
            restoreBusy = "upload"
            defer { restoreBusy = nil }
            do {
                let r = try await api.uploadRestoreBackup(fileURL: url)
                message = "备份恢复成功：\(r["message"] as? String ?? "")"
                await refreshAll()
                await appState.refreshLibrary(silent: false)
            } catch {
                message = "备份恢复失败：\(error.localizedDescription)"
            }
        }
    }

    private func confirmMigrate() {
        let trimmed = targetDir.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        Task { @MainActor in
            let alert = NSAlert()
            alert.messageText = "迁移数据目录到新位置？"
            let modelNote = includeModels ? "（含模型文件）" : "（不含模型文件，之后可重新下载）"
            let trashNote = trashOld
                ? "你已选择：切换成功后自动把原位置旧副本移入 macOS 废纸篓（可恢复，清倒废纸篓后释放空间）。"
                : "未勾选“移入废纸篓”：原位置的旧副本会继续保留在磁盘上（方便反悔核对），确认新位置无误后可自行删除。"
            alert.informativeText = "当前位置：\(dataDirText)\n新位置：\(trimmed)\n\n应用会自动复制\(modelNote)到新位置的暂存目录，校验所有文件哈希、数据库完整性与各表记录数，全部通过后才切换新位置。任何一步失败都会保留原位置不动；切换成功后所有数据库、PDF、模型路径与位置指针都会指向新目录。\n\(trashNote)"
            alert.addButton(withTitle: "开始复制与验证迁移")
            alert.addButton(withTitle: "取消")
            guard alert.runModal() == .alertFirstButtonReturn, let api = appState.api else { return }
            migrateBusy = true
            migrateResult = nil
            defer { migrateBusy = false }
            do {
                let r = try await api.migrateData(targetDir: trimmed, includeModels: includeModels, trashOld: trashOld)
                migrateResult = r
                message = r["message"] as? String ?? ""
                targetDir = ""
                await refreshAll()
                await appState.refreshModelStatus()
            } catch {
                message = "迁移未完成（原位置数据已保留）：\(error.localizedDescription)"
            }
        }
    }
}

private struct IssueEntry: Identifiable {
    let id: String
    let title: String
    let status: String
    let statusLabel: String
    let covText: String
    let incomplete: Int
    let reasons: [String]
    let sampleCount: Int
    let pageErrors: [[String: Any]]
    let lastTaskError: String
    let samples: [[String: Any]]
}

struct AdvancedIssuesSection: View {
    @ObservedObject var appState: AppState
    @State private var entries: [IssueEntry] = []
    @State private var logText = "暂无相关错误日志记录。"
    @State private var busy = false
    @State private var loaded = false
    @State private var message = ""

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                Text("高级")
                    .font(.system(size: 20, weight: .semibold))
                    .foregroundStyle(Brand.ink)

                SettingsBlock(title: "翻译未成功句原因与日志", actions: {
                    Button(busy ? "正在刷新…" : "刷新日志") {
                        Task { await load() }
                    }
                    .controlSize(.small)
                    .disabled(busy)
                }) {
                    if entries.isEmpty {
                        Text("当前没有未成功的翻译句子。")
                            .font(.system(size: 12))
                            .foregroundStyle(Brand.muted)
                            .padding(.vertical, 4)
                    } else {
                        ForEach(entries.indices, id: \.self) { idx in
                            let e = entries[idx]
                            VStack(alignment: .leading, spacing: 8) {
                                HStack(spacing: 8) {
                                    Text(e.title)
                                        .font(.system(size: 13.5, weight: .medium))
                                        .foregroundStyle(Brand.ink)
                                        .lineLimit(1)
                                        .help(e.title)
                                    Text(e.statusLabel)
                                        .font(.system(size: 11, weight: .medium))
                                        .foregroundStyle(Brand.secondary)
                                        .padding(.horizontal, 7)
                                        .padding(.vertical, 2)
                                        .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 5))
                                        .overlay(RoundedRectangle(cornerRadius: 5).stroke(Brand.border, lineWidth: 1))
                                    Spacer()
                                    Text("句级覆盖率 \(e.covText)%")
                                        .font(.system(size: 12))
                                        .foregroundStyle(Brand.secondary)
                                    Text("未成功 \(e.incomplete) 句")
                                        .font(.system(size: 12))
                                        .foregroundStyle(Brand.muted)
                                }

                                HStack(spacing: 8) {
                                    Button("重试失败页") { retryDoc(e.id) }
                                        .controlSize(.small)
                                    if e.status == "needs_review" {
                                        Button("确认视为已完成") { confirmDoc(e.id) }
                                            .controlSize(.small)
                                    }
                                }

                                DisclosureGroup("查看失败原因与未成功句记录（\(e.sampleCount) 条句子记录）") {
                                    VStack(alignment: .leading, spacing: 8) {
                                        if !e.reasons.isEmpty {
                                            Text("原因摘要：").font(.system(size: 11)).foregroundStyle(Brand.muted)
                                            ForEach(e.reasons, id: \.self) { r in
                                                Text("• \(r)")
                                                    .font(.system(size: 12))
                                                    .foregroundStyle(Brand.secondary)
                                                    .fixedSize(horizontal: false, vertical: true)
                                            }
                                        }
                                        if !e.pageErrors.isEmpty {
                                            Text("页级说明：").font(.system(size: 11)).foregroundStyle(Brand.muted)
                                            ForEach(e.pageErrors.indices, id: \.self) { pi in
                                                let pe = e.pageErrors[pi]
                                                Text("第 \((pe["page"] as? NSNumber)?.intValue ?? 0) 页：\(pe["error"] as? String ?? "")")
                                                    .font(.system(size: 12))
                                                    .foregroundStyle(Brand.secondary)
                                                    .fixedSize(horizontal: false, vertical: true)
                                            }
                                        }
                                        if !e.lastTaskError.isEmpty {
                                            Text("最近任务信息：\(e.lastTaskError)")
                                                .font(.system(size: 11))
                                                .foregroundStyle(Brand.secondary)
                                                .fixedSize(horizontal: false, vertical: true)
                                        }
                                        if !e.samples.isEmpty {
                                            VStack(alignment: .leading, spacing: 6) {
                                                ForEach(e.samples.indices, id: \.self) { si in
                                                    let s = e.samples[si]
                                                    let warn = (s["warning"] as? String) ?? ""
                                                    VStack(alignment: .leading, spacing: 3) {
                                                        Text("第 \((s["page"] as? NSNumber)?.intValue ?? 0) 页，\(s["translation_status"] as? String ?? "")，已重试 \((s["retry_count"] as? NSNumber)?.intValue ?? 0) 次")
                                                            .font(.system(size: 11))
                                                            .foregroundStyle(Brand.muted)
                                                        Text(s["source_text"] as? String ?? "")
                                                            .font(.system(size: 12))
                                                            .foregroundStyle(Brand.ink)
                                                            .fixedSize(horizontal: false, vertical: true)
                                                        if !warn.isEmpty {
                                                            Text(warn)
                                                                .font(.system(size: 11.5))
                                                                .foregroundStyle(Brand.secondary)
                                                                .fixedSize(horizontal: false, vertical: true)
                                                        }
                                                    }
                                                    .padding(8)
                                                    .frame(maxWidth: .infinity, alignment: .leading)
                                                    .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 6))
                                                }
                                            }
                                        }
                                    }
                                    .padding(.top, 6)
                                }
                                .font(.system(size: 12))
                                .foregroundStyle(Brand.secondary)
                            }
                            .padding(.vertical, 6)
                            if idx < entries.count - 1 {
                                Divider().overlay(Brand.border)
                            }
                        }
                    }
                }

                SettingsBlock(title: "后端近期异常与重试日志") {
                    Text(logText)
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(Brand.secondary)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(12)
                        .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 8))
                }

                if !message.isEmpty {
                    Text(message)
                        .font(.system(size: 11.5))
                        .foregroundStyle(Brand.secondary)
                }
            }
            .padding(28)
            .frame(maxWidth: 720, alignment: .leading)
        }
        .background(Color.white)
        .task {
            await load()
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 10_000_000_000)
                if Task.isCancelled { break }
                await load(silent: true)
            }
        }
    }

    private func fmtCov(_ anyVal: Any?) -> String {
        let d = (anyVal as? NSNumber)?.doubleValue ?? 0
        if d.truncatingRemainder(dividingBy: 1) == 0 { return String(Int(d)) }
        return String(format: "%.2f", d)
    }

    private func load(silent: Bool = false) async {
        guard let api = appState.api else { return }
        if !silent { busy = true }
        defer { if !silent { busy = false } }
        guard let d = try? await api.fetchTranslationIssues() else {
            if !silent {
                entries = []
                logText = "暂无相关错误日志记录。"
            }
            loaded = true
            return
        }
        let rawItems = (d["items"] as? [[String: Any]]) ?? []
        entries = rawItems.map { r in
            let reasons = (r["reasons"] as? [String]) ?? []
            let pErrs = (r["page_errors"] as? [[String: Any]]) ?? []
            let samps = (r["sample_sentences"] as? [[String: Any]]) ?? []
            return IssueEntry(
                id: r["id"] as? String ?? UUID().uuidString,
                title: r["title"] as? String ?? "",
                status: r["status"] as? String ?? "",
                statusLabel: r["status_label"] as? String ?? "已完成",
                covText: fmtCov(r["sentence_coverage"]),
                incomplete: (r["incomplete_sentences"] as? NSNumber)?.intValue ?? 0,
                reasons: reasons,
                sampleCount: samps.count,
                pageErrors: pErrs,
                lastTaskError: r["last_task_error"] as? String ?? "",
                samples: samps
            )
        }
        let lines = (d["log_lines"] as? [String]) ?? []
        logText = lines.isEmpty ? "暂无相关错误日志记录。" : lines.joined(separator: "\n")
        loaded = true
    }

    private func retryDoc(_ id: String) {
        guard let api = appState.api else { return }
        Task { @MainActor in
            do {
                try await api.retryDocumentTask(docId: id)
                message = "已加入失败页重试队列"
                await load(silent: true)
            } catch {
                message = "重试请求未提交成功：\(error.localizedDescription)"
            }
        }
    }

    private func confirmDoc(_ id: String) {
        guard let api = appState.api else { return }
        Task { @MainActor in
            do {
                try await api.confirmDocumentCompletion(docId: id, confirmed: true)
                message = "已确认视为已完成"
                await load(silent: true)
            } catch {
                message = "确认操作未完成：\(error.localizedDescription)"
            }
        }
    }
}
