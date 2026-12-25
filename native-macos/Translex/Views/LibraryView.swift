import UniformTypeIdentifiers
import SwiftUI
import AppKit

struct LibraryView: View {
    @ObservedObject var appState: AppState
    @State private var selectedDocId: String?
    @State private var showCreateFolder = false
    @State private var newFolderName = ""
    @State private var detailDoc: DocumentItem?
    @State private var pendingDeleteDoc: DocumentItem?
    @State private var isDropTarget = false

    var body: some View {
        HStack(spacing: 0) {
            sidebar
            Divider().overlay(Brand.border)
            mainArea
        }
        .background(Brand.surface)
        .onDrop(of: [.fileURL], isTargeted: $isDropTarget) { providers in
            handleDrop(providers)
        }
        .overlay {
            if isDropTarget {
                RoundedRectangle(cornerRadius: 10)
                    .stroke(Brand.blue, style: StrokeStyle(lineWidth: 2, dash: [6]))
                    .background(Brand.blue.opacity(0.06), in: RoundedRectangle(cornerRadius: 10))
                    .padding(10)
                    .allowsHitTesting(false)
                    .overlay(Text("松开鼠标导入 PDF 文献").font(.headline).foregroundStyle(Brand.blue))
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: .translexQuickImportPDF)) { _ in
            Task { await pickAndUploadFromMain() }
        }
        .sheet(isPresented: $showCreateFolder) {
            VStack(alignment: .leading, spacing: 14) {
                Text("新建文件夹")
                    .font(.headline)
                TextField("文件夹名称", text: $newFolderName)
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 260)
                    .onSubmit { createFolderAndClose() }
                HStack {
                    Spacer()
                    Button("取消") { showCreateFolder = false }
                    Button("创建") { createFolderAndClose() }
                        .keyboardShortcut(.defaultAction)
                        .buttonStyle(.borderedProminent)
                        .tint(Brand.blue)
                        .disabled(newFolderName.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .padding(22)
            .frame(width: 320)
        }
        .sheet(item: $detailDoc) { doc in
            DocumentDetailSheet(doc: doc, appState: appState)
        }
        .alert(item: $pendingDeleteDoc) { doc in
            Alert(
                title: Text("永久删除这篇文献？"),
                message: Text("\(doc.displayTitle)\n\n此操作不可撤销，将同时删除本地原始 PDF、全部机器译文、人工修改记录和阅读记录。建议先确认已有备份。"),
                primaryButton: .default(Text("永久删除")) {
                    Task { await performPermanentDelete(doc) }
                },
                secondaryButton: .cancel(Text("取消"))
            )
        }
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                BrandLogoView(size: 32)
                Text("Translex")
                    .font(.system(size: 18, weight: .semibold, design: .rounded))
                    .foregroundStyle(Brand.ink)
                Spacer()
            }
            .padding(.horizontal, 16)
            .padding(.top, 22)
            .padding(.bottom, 20)

            Divider().overlay(Brand.border).padding(.horizontal, 14)
            Spacer().frame(height: 12)

            VStack(spacing: 3) {
                navRow(title: "全部文献", icon: "books.vertical", selected: appState.scope == .all, badge: appState.librarySummary.all) {
                    appState.selectScope(.all)
                }
                navRow(title: "最近阅读", icon: "clock", selected: appState.scope == .recent, badge: nil) {
                    appState.selectScope(.recent)
                }
            }
            .padding(.horizontal, 10)

            HStack {
                Text("文件夹")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(Brand.muted)
                Spacer()
                Button {
                    newFolderName = ""
                    showCreateFolder = true
                } label: {
                    Image(systemName: "plus")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(Brand.secondary)
                        .frame(width: 22, height: 22)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("新建文件夹")
            }
            .padding(.horizontal, 18)
            .padding(.top, 18)
            .padding(.bottom, 6)

            ScrollView {
                LazyVStack(spacing: 3) {
                    ForEach(appState.folders) { folder in
                        HStack(spacing: 6) {
                            Button {
                                appState.selectScope(.folder(folder.id))
                            } label: {
                                HStack(spacing: 9) {
                                    FolderIconBlock(size: 24)
                                    Text(folder.name)
                                        .font(.system(size: 12.5))
                                        .foregroundStyle(appState.scope == .folder(folder.id) ? Brand.blue : Brand.ink)
                                        .lineLimit(1)
                                        .truncationMode(.tail)
                                    Spacer(minLength: 4)
                                    Text("\(folder.documentCount)")
                                        .font(.system(size: 10.5, weight: .medium))
                                        .foregroundStyle(Brand.secondary)
                                        .padding(.horizontal, 7)
                                        .padding(.vertical, 2)
                                        .background(Brand.canvas, in: Capsule())
                                }
                                .padding(.horizontal, 10)
                                .padding(.vertical, 6)
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .background(
                                appState.scope == .folder(folder.id) ? Brand.blueSoft : Color.clear,
                                in: RoundedRectangle(cornerRadius: 7)
                            )
                            .contextMenu {
                                Button("打开文件夹") { appState.selectScope(.folder(folder.id)) }
                                Divider()
                                Button("删除文件夹（保留文献）", role: .destructive) {
                                    Task {
                                        try? await appState.api?.deleteFolder(id: folder.id)
                                        await appState.refreshLibrary()
                                        if appState.scope == .folder(folder.id) { appState.selectScope(.all) }
                                    }
                                }
                            }
                        }
                        .padding(.horizontal, 8)
                    }
                }
            }

            Divider().overlay(Brand.border).padding(.horizontal, 14)
            Spacer().frame(height: 6)

            VStack(spacing: 6) {
                navRow(title: "回收站", icon: "trash", selected: appState.scope == .trash, badge: appState.librarySummary.trash > 0 ? appState.librarySummary.trash : nil) {
                    appState.selectScope(.trash)
                }
                .padding(.horizontal, 8)

                HStack(spacing: 8) {
                    Button {
                        NotificationCenter.default.post(name: .translexOpenSettings, object: nil)
                    } label: {
                        HStack(spacing: 6) {
                            Image(systemName: "gearshape")
                                .font(.system(size: 12.5))
                            Text("设置")
                                .font(.system(size: 12.5))
                        }
                        .foregroundStyle(Brand.secondary)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 6)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)

                    StatusDotView(
                        healthy: appState.backendConnected,
                        detail: statusTooltip,
                        diameter: 8
                    )
                    Spacer()
                }
                .padding(.horizontal, 10)
                .padding(.bottom, 8)
            }
        }
        .frame(width: 218)
        .background(Brand.sidebar)
    }

    private var statusTooltip: String {
        if !appState.backendConnected {
            return "本地服务未连接"
        }
        if let ms = appState.modelStatus {
            if ms.provider == "ct2_nmt" {
                return "本地服务连接正常\n当前翻译路线：CTranslate2 + OPUS-MT 本地机翻（\(ms.nmtInstalled ? "模型已就绪" : "首次翻译自动下载模型")）"
            }
            if ms.provider == "external_api" {
                return "本地服务连接正常\n当前使用第三方 API 翻译模型"
            }
            return "本地服务连接正常\n本地推理模型：\(ms.serverRunning ? "运行中" : "按需待命")"
        }
        return "本地服务连接正常"
    }

    private func navRow(title: String, icon: String, selected: Bool, badge: Int?, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 9) {
                Image(systemName: icon)
                    .font(.system(size: 12.5))
                    .foregroundStyle(selected ? Brand.blue : Brand.secondary)
                    .frame(width: 17)
                Text(title)
                    .font(.system(size: 12.5, weight: selected ? .medium : .regular))
                    .foregroundStyle(selected ? Brand.blue : Brand.ink)
                Spacer()
                if let badge {
                    Text("\(badge)")
                        .font(.system(size: 10.5))
                        .foregroundStyle(selected ? Brand.blue : Brand.secondary)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 1.5)
                        .background(Color.white.opacity(0.8), in: Capsule())
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .background(selected ? Brand.blueSoft : Color.clear, in: RoundedRectangle(cornerRadius: 7))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    private func createFolderAndClose() {
        let name = newFolderName
        Task {
            if await appState.createFolder(name: name) {
                showCreateFolder = false
            }
        }
    }

    private var mainArea: some View {
        VStack(spacing: 0) {
            if let err = sidecarErrorBanner {
                sidecarBanner(err)
            }

            if appState.showOnboardingBanner {
                onboardingBanner
            }

            toolbarRow

            Divider().overlay(Brand.border)

            if appState.scope == .all && appState.searchText.trimmingCharacters(in: .whitespaces).isEmpty && !appState.folders.isEmpty {
                foldersStrip
            }

            columnHeader

            if appState.documents.isEmpty {
                emptyState
            } else {
                papersList
            }
        }
        .background(Brand.surface)
        .onDrop(of: [.fileURL], isTargeted: $isDropTarget) { providers in
            handleDrop(providers)
        }
    }

    private var sidecarErrorBanner: String? {
        if case .failed(let msg) = appState.sidecarState { return msg }
        return nil
    }

    private func sidecarBanner(_ msg: String) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("本地服务启动未完成")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(Brand.ink)
                Spacer()
                Button("重试启动") { appState.retrySidecar() }
                    .controlSize(.small)
            }
            Text(msg)
                .font(.system(size: 11))
                .foregroundStyle(Brand.secondary)
                .lineLimit(5)
        }
        .padding(14)
        .background(Brand.canvas)
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Brand.border))
        .padding(12)
    }

    private var onboardingBanner: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 3) {
                Text("准备本地翻译模型，开箱即可离线翻译")
                    .font(.system(size: 12.5, weight: .medium))
                    .foregroundStyle(Brand.ink)
                Text(appState.installingModel
                     ? (appState.modelStatus?.downloadPercent.map { "正在下载模型权重：\(Int($0))%" } ?? "正在校验模型并启动本地推理服务…")
                     : "将自动识别本机已有模型缓存，或从官方仓库下载并做 SHA-256 校验；翻译模型完全在本机运行。")
                    .font(.system(size: 11))
                    .foregroundStyle(Brand.secondary)
            }
            Spacer()
            if appState.installingModel {
                ProgressView()
                    .scaleEffect(0.7)
            } else {
                Button("跳过") { Task { await appState.skipOnboardingBanner() } }
                    .buttonStyle(.borderless)
                    .font(.system(size: 12))
                    .foregroundStyle(Brand.secondary)
                Button("一键准备模型") { Task { await appState.installLocalModel() } }
                    .buttonStyle(BluePrimaryButtonStyle())
                    .controlSize(.regular)
            }
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 11)
        .background(Brand.blueSoft.opacity(0.65))
        .overlay(alignment: .bottom) { Divider().overlay(Brand.border) }
    }

    private var toolbarRow: some View {
        VStack(spacing: 12) {
            HStack(spacing: 10) {
                Text(scopeTitle)
                    .font(.system(size: 19, weight: .semibold))
                    .foregroundStyle(Brand.ink)
                Text("\(appState.documents.count) 篇")
                    .font(.system(size: 11.5, weight: .medium))
                    .foregroundStyle(Brand.secondary)
                    .padding(.horizontal, 9)
                    .padding(.vertical, 3)
                    .background(Brand.canvas, in: Capsule())
                    .overlay(Capsule().stroke(Brand.border, lineWidth: 0.8))
                Spacer()
            }

            HStack(spacing: 10) {
                HStack(spacing: 6) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 12))
                        .foregroundStyle(Brand.muted)
                    TextField("搜索标题、原始文件名、作者、DOI…", text: Binding(
                        get: { appState.searchText },
                        set: { appState.setSearch($0) }
                    ))
                    .textFieldStyle(.plain)
                    .font(.system(size: 12.5))
                    if !appState.searchText.isEmpty {
                        Button { appState.setSearch("") } label: {
                            Image(systemName: "xmark.circle.fill")
                                .font(.system(size: 11))
                                .foregroundStyle(Brand.muted)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.horizontal, 10)
                .frame(maxWidth: .infinity)
                .frame(height: 32)
                .background(Color.white, in: RoundedRectangle(cornerRadius: 7))
                .overlay(RoundedRectangle(cornerRadius: 7).stroke(Brand.border, lineWidth: 1))

                Picker("", selection: $appState.statusFilter) {
                    Text("全部状态").tag("all")
                    Text("已完成").tag("completed")
                    Text("待确认").tag("needs_review")
                    Text("翻译中").tag("translating")
                    Text("未开始").tag("not_started")
                }
                .labelsHidden()
                .frame(width: 112)
                .onChange(of: appState.statusFilter) { _, _ in
                    Task { await appState.refreshLibrary() }
                }

                Picker("", selection: Binding(
                    get: { appState.sortBy },
                    set: { appState.sortBy = $0; Task { await appState.refreshLibrary() } }
                )) {
                    Text("创建时间").tag("created_at")
                    Text("最近阅读").tag("last_read_at")
                    Text("标题").tag("title")
                }
                .labelsHidden()
                .frame(width: 106)
                .onChange(of: appState.sortBy) { _, _ in
                    Task { await appState.refreshLibrary() }
                }

                Button {
                    appState.sortOrder = appState.sortOrder == "desc" ? "asc" : "desc"
                    Task { await appState.refreshLibrary() }
                } label: {
                    Text(appState.sortOrder == "desc" ? "降序 ↓" : "升序 ↑")
                        .font(.system(size: 12))
                        .foregroundStyle(Brand.secondary)
                        .frame(width: 54)
                        .frame(height: 30)
                        .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 6))
                }
                .buttonStyle(.plain)

                Button {
                    Task { await pickAndUploadFromMain() }
                } label: {
                    Label("上传 PDF", systemImage: "plus")
                        .font(.system(size: 12.5, weight: .medium))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 14)
                        .frame(height: 32)
                        .background(Brand.blue, in: RoundedRectangle(cornerRadius: 7))
                }
                .buttonStyle(.plain)
            }
        }
        .padding(.horizontal, 22)
        .padding(.top, 18)
        .padding(.bottom, 14)
    }

    private var scopeTitle: String {
        switch appState.scope {
        case .all: return "全部文献"
        case .recent: return "最近阅读"
        case .trash: return "回收站"
        case .folder(let fid): return appState.folders.first(where: { $0.id == fid })?.name ?? "文件夹"
        }
    }

    private var foldersStrip: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("分类文件夹")
                .font(.system(size: 11.5, weight: .medium))
                .foregroundStyle(Brand.secondary)
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 10) {
                    ForEach(appState.folders) { folder in
                        Button {
                            appState.selectScope(.folder(folder.id))
                        } label: {
                            HStack(spacing: 9) {
                                FolderIconBlock(size: 28)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(folder.name)
                                        .font(.system(size: 12.5, weight: .medium))
                                        .foregroundStyle(Brand.ink)
                                        .lineLimit(1)
                                    Text("\(folder.documentCount) 篇")
                                        .font(.system(size: 10.5))
                                        .foregroundStyle(Brand.muted)
                                }
                                Spacer(minLength: 8)
                            }
                            .padding(10)
                            .frame(width: 178, height: 50)
                            .background(Brand.sidebar, in: RoundedRectangle(cornerRadius: 8))
                            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Brand.border, lineWidth: 1))
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
        }
        .padding(.horizontal, 22)
        .padding(.bottom, 12)
    }

    private var columnHeader: some View {
        HStack(spacing: 0) {
            Text("文献")
                .frame(maxWidth: .infinity, alignment: .leading)
            Text("翻译进度与状态")
                .frame(width: 168, alignment: .leading)
            Text("最近阅读")
                .frame(width: 112, alignment: .leading)
            Text("操作")
                .frame(width: appState.scope == .trash ? 144 : 54, alignment: .trailing)
        }
        .font(.system(size: 11, weight: .medium))
        .foregroundStyle(Brand.muted)
        .padding(.horizontal, 22)
        .padding(.vertical, 8)
        .background(Brand.sidebar)
        .overlay(alignment: .top) { Divider().overlay(Brand.border) }
        .overlay(alignment: .bottom) { Divider().overlay(Brand.border) }
    }

    private var papersList: some View {
        List(appState.documents) { doc in
            PaperRowView(
                doc: doc,
                folders: appState.folders,
                selected: selectedDocId == doc.id,
                isTrash: appState.scope == .trash,
                onOpen: { appState.openDocument(doc) },
                onSelect: { selectedDocId = doc.id },
                onConfirm: { Task { await appState.confirmDocument(doc) } },
                onRetry: { Task { await appState.retryDocumentTask(doc) } },
                onResume: { Task { await appState.resumeDocument(doc) } },
                onPause: { Task { await appState.pauseDocument(doc) } },
                onTrash: { Task { await appState.trashDocument(doc) } },
                onRestore: { Task { await appState.restoreDocument(doc) } },
                onPermanentDelete: { pendingDeleteDoc = doc },
                onDetail: { detailDoc = doc },
                onMove: { folderId in Task { await appState.moveDocument(doc, toFolder: folderId) } }
            )
            .listRowInsets(EdgeInsets(top: 0, leading: 0, bottom: 0, trailing: 0))
            .listRowSeparator(.hidden)
            .listRowBackground(selectedDocId == doc.id ? Brand.blueSoft.opacity(0.55) : Color.white)
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
    }

    private var emptyState: some View {
        VStack(spacing: 12) {
            Spacer()
            Image(systemName: appState.scope == .trash ? "trash" : "doc.text")
                .font(.system(size: 34, weight: .light))
                .foregroundStyle(Brand.muted)
            Text(appState.scope == .trash ? "回收站为空" : (appState.searchText.isEmpty ? "这里还没有文献" : "没有匹配的文献"))
                .font(.system(size: 14, weight: .medium))
                .foregroundStyle(Brand.secondary)
            if appState.scope != .trash {
                Text("点击右上角「上传 PDF」或将 PDF 文件拖进窗口即可开始")
                    .font(.system(size: 12))
                    .foregroundStyle(Brand.muted)
            }
            Spacer()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color.white)
    }

    private func performPermanentDelete(_ doc: DocumentItem) async {
        await appState.permanentlyDeleteDocument(doc)
        if selectedDocId == doc.id { selectedDocId = nil }
        if detailDoc?.id == doc.id { detailDoc = nil }
    }

    private func pickAndUploadFromMain() async {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [UTType.pdf]
        panel.canChooseFiles = true
        panel.allowsMultipleSelection = true
        if panel.runModal() == .OK {
            await appState.uploadPDFs(panel.urls)
        }
    }

    private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        let group = DispatchGroup()
        var urls: [URL] = []
        for p in providers {
            group.enter()
            p.loadItem(forTypeIdentifier: "public.file-url", options: nil) { item, _ in
                if let data = item as? Data, let url = URL(dataRepresentation: data, relativeTo: nil) {
                    urls.append(url)
                } else if let url = item as? URL {
                    urls.append(url)
                }
                group.leave()
            }
        }
        group.notify(queue: .main) {
            Task { await appState.uploadPDFs(urls) }
        }
        return true
    }
}

struct PaperRowView: View {
    let doc: DocumentItem
    let folders: [FolderItem]
    let selected: Bool
    let isTrash: Bool
    let onOpen: () -> Void
    let onSelect: () -> Void
    let onConfirm: () -> Void
    let onRetry: () -> Void
    let onResume: () -> Void
    let onPause: () -> Void
    let onTrash: () -> Void
    let onRestore: () -> Void
    var onPermanentDelete: () -> Void = {}
    let onDetail: () -> Void
    let onMove: (String?) -> Void

    var body: some View {
        HStack(spacing: 0) {
            HStack(spacing: 11) {
                PDFIconBlock(size: 32)
                VStack(alignment: .leading, spacing: 3) {
                    Text(doc.displayTitle)
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(Brand.ink)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    Text(doc.originalFilename)
                        .font(.system(size: 11))
                        .foregroundStyle(Brand.muted)
                        .lineLimit(1)
                }
                Spacer(minLength: 8)
            }
            .frame(maxWidth: .infinity, alignment: .leading)

            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    if doc.isPausedTask {
                        Button(action: onResume) { GreyCapsule(text: "已暂停 · 继续") }
                            .buttonStyle(.plain)
                            .help(doc.pauseReasonText ?? "已暂停（悬停查看原因），点击继续翻译")
                    } else if doc.isTranslating || doc.isParsing {
                        GreyCapsule(text: doc.statusText)
                        ProgressView(value: doc.progress, total: 100)
                            .frame(width: 48)
                            .scaleEffect(x: 1, y: 0.65, anchor: .center)
                            .tint(Brand.blue)
                    } else if doc.needsReview && !isTrash {
                        Button(action: onConfirm) { GreyCapsule(text: "待确认") }
                            .buttonStyle(.plain)
                            .help("点击确认视为已完成（句级覆盖率低于 90%）")
                    } else {
                        GreyCapsule(text: doc.statusText)
                    }
                }
                if doc.status == "translating" {
                    Text("\(Int(doc.progress.rounded()))%")
                        .font(.system(size: 10))
                        .foregroundStyle(Brand.muted)
                }
            }
            .frame(width: 168, alignment: .leading)

            Text(doc.lastReadAt == nil ? "—" : Formatters.displayTime(doc.lastReadAt))
                .font(.system(size: 11.5))
                .foregroundStyle(Brand.secondary)
                .frame(width: 112, alignment: .leading)

            if isTrash {
                HStack(spacing: 8) {
                    Button {
                        onRestore()
                    } label: {
                        Label("恢复", systemImage: "arrow.clockwise")
                            .font(.system(size: 11.5, weight: .medium))
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .help("从回收站恢复这篇文献")

                    Button {
                        onPermanentDelete()
                    } label: {
                        Text("彻底删除")
                            .font(.system(size: 11.5, weight: .medium))
                            .foregroundStyle(Brand.secondary)
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .help("永久删除这篇文献（不可撤销）")
                }
                .frame(width: 144, alignment: .trailing)
            } else {
                HStack {
                    Spacer()
                    Menu {
                        Button("在新标签页打开") { onOpen() }
                        Button("文献详情") { onDetail() }
                        Divider()
                        // Page counts live inside the secondary menu (never in main status column outside progress).
                        Text("已翻译 \(doc.completedPages)/\(doc.pageCount) 页")
                        if doc.isPausedTask {
                            Button("查看暂停原因…") {
                                let a = NSAlert()
                                a.messageText = "翻译暂停原因"
                                a.informativeText = doc.pauseReasonText ?? "未提供具体原因"
                                a.addButton(withTitle: "知道了")
                                a.runModal()
                            }
                            Button("继续翻译") { onResume() }
                        } else if doc.isTranslating {
                            Button("暂停翻译") { onPause() }
                        } else {
                            Button("重试失败页 / 继续翻译") { onRetry() }
                        }
                        if doc.folderId != nil || !folders.isEmpty {
                            Divider()
                            Menu("移动到文件夹") {
                                Button("未分类（移出文件夹）") { onMove(nil) }
                                ForEach(folders) { f in
                                    Button(f.name) { onMove(f.id) }
                                }
                            }
                        }
                        Divider()
                        if doc.status == "needs_review" {
                            Button("确认视为已完成") { onConfirm() }
                        }
                        Button("移入回收站") { onTrash() }
                    } label: {
                        Image(systemName: "ellipsis")
                            .font(.system(size: 13, weight: .medium))
                            .foregroundStyle(Brand.secondary)
                            .frame(width: 28, height: 26)
                            .contentShape(Rectangle())
                    }
                    .menuStyle(.borderlessButton)
                    .menuIndicator(.hidden)
                    .fixedSize()
                }
                .frame(width: 54, alignment: .trailing)
            }
        }
        .padding(.horizontal, 22)
        .frame(minHeight: 56)
        .background(selected ? Brand.blueSoft.opacity(0.55) : Color.white)
        .overlay(alignment: .bottom) {
            Rectangle().fill(Brand.border.opacity(0.6)).frame(height: 0.6).padding(.leading, 22)
        }
        .contentShape(Rectangle())
        .onTapGesture(count: 2) { if !isTrash { onOpen() } }
        .onTapGesture(count: 1) { onSelect() }
        .contextMenu {
            if isTrash {
                Button("从回收站恢复") { onRestore() }
                Button("永久删除…") { onPermanentDelete() }
            } else {
                Button("在新标签页打开") { onOpen() }
                Button("文献详情") { onDetail() }
            }
        }
    }
}

struct DocumentDetailSheet: View {
    let doc: DocumentItem
    let appState: AppState
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 12) {
                PDFIconBlock(size: 38)
                VStack(alignment: .leading, spacing: 3) {
                    Text(doc.displayTitle)
                        .font(.headline)
                        .textSelection(.enabled)
                    Text(doc.originalFilename)
                        .font(.caption)
                        .foregroundStyle(Brand.muted)
                }
                Spacer()
            }

            Grid(alignment: .leading, horizontalSpacing: 20, verticalSpacing: 9) {
                GridRow { Text("状态").foregroundStyle(Brand.muted); Text(doc.statusText) }
                GridRow { Text("总页数").foregroundStyle(Brand.muted); Text("\(doc.pageCount) 页") }
                GridRow { Text("句级覆盖率").foregroundStyle(Brand.muted); Text(String(format: "%.1f%%", doc.sentenceCoverage)) }
                GridRow { Text("所属位置").foregroundStyle(Brand.muted); Text(doc.folderName ?? "未分类") }
                GridRow { Text("创建时间").foregroundStyle(Brand.muted); Text(Formatters.displayTime(doc.createdAt)) }
                GridRow { Text("最近阅读").foregroundStyle(Brand.muted); Text(doc.lastReadAt.map { Formatters.displayTime($0) } ?? "—") }
            }
            .font(.system(size: 12.5))

            HStack {
                Spacer()
                Button("打开阅读") {
                    appState.openDocument(doc)
                    dismiss()
                }
                .buttonStyle(.borderedProminent)
                .tint(Brand.blue)
                Button("关闭") { dismiss() }
            }
        }
        .padding(22)
        .frame(width: 440)
    }
}

