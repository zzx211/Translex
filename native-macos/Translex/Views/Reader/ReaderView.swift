import UniformTypeIdentifiers
import SwiftUI
import AppKit

struct ReaderView: View {
    @ObservedObject var model: ReaderTabModel
    var isActiveTab: Bool = true
    @State private var stageController = ReaderStageController()
    @State private var showSearch = false
    @State private var searchQuery = ""
    @State private var searchResults: [SearchHit] = []
    @State private var searchBusy = false

    var body: some View {
        VStack(spacing: 0) {
            toolbar
            Divider().overlay(Brand.border)
            subheader
            stageContent
            statusBar
        }
        .background(Brand.surface)
        .overlay(alignment: .bottom) {
            if let msg = model.statusMessage, !msg.isEmpty {
                Text(msg)
                    .font(.system(size: 12))
                    .foregroundStyle(Brand.secondary)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 7)
                    .background(Color.white.opacity(0.97), in: Capsule())
                    .overlay(Capsule().stroke(Brand.border, lineWidth: 1))
                    .shadow(color: Color.black.opacity(0.08), radius: 8, y: 2)
                    .padding(.bottom, 34)
                    .transition(.opacity)
            }
        }
        .animation(.easeInOut(duration: 0.18), value: model.statusMessage)
        .onReceive(NotificationCenter.default.publisher(for: .translexZoomAction)) { note in
            guard isActiveTab, let action = note.userInfo?["action"] as? String else { return }
            switch action {
            case "in": stageController.zoomIn()
            case "out": stageController.zoomOut()
            default: stageController.fitWidth()
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: .translexFindInDoc)) { _ in
            guard isActiveTab else { return }
            showSearch = true
        }
    }

    private var toolbar: some View {
        HStack(spacing: 10) {
            Text(model.doc.displayTitle)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(Brand.ink)
                .lineLimit(1)
                .truncationMode(.tail)
                .frame(maxWidth: 300, alignment: .leading)

            statusBadge

            Spacer(minLength: 8)

            Button {
                showSearch.toggle()
            } label: {
                Label("搜索", systemImage: "magnifyingglass")
                    .font(.system(size: 12))
            }
            .buttonStyle(.borderless)
            .help("搜索原文与译文（⌘F）")
            .popover(isPresented: $showSearch, arrowEdge: .bottom) {
                searchPopover
            }

            Button("重译本页") {
                Task { try? await model.retranslatePage(page: model.currentPage) }
            }
            .buttonStyle(.borderless)
            .font(.system(size: 12))
            .foregroundStyle(Brand.secondary)
            .help("重译当前页（默认保留人工修改）")

            exportMenu

            if model.isEditMode {
                Button("退出编辑模式") { model.isEditMode.toggle() }
                    .buttonStyle(BluePrimaryButtonStyle())
                    .help("切换到阅读模式：可框选复制原文、点击超链接")
            } else {
                Button("进入编辑模式") { model.isEditMode.toggle() }
                    .buttonStyle(.bordered)
                    .font(.system(size: 12, weight: .medium))
                    .help("切换到编辑模式：点击句子即可修改译文")
            }
        }
        .padding(.horizontal, 14)
        .frame(height: 46)
        .background(Brand.surface)
    }

    private var statusBadge: some View {
        Group {
            if model.doc.isPausedTask {
                Button {
                    Task { try? await model.resumeTranslation() }
                } label: {
                    GreyCapsule(text: "已暂停 · 点击继续")
                }
                .buttonStyle(.plain)
                .help(model.doc.pauseReasonText ?? "翻译已暂停，点击继续")
            } else if model.doc.isParsing || model.doc.isTranslating {
                HStack(spacing: 5) {
                    GreyCapsule(text: model.doc.statusText)
                    ProgressView(value: model.doc.progress, total: 100)
                        .frame(width: 56)
                        .tint(Brand.blue)
                    Button("暂停") { Task { try? await model.pauseTranslation() } }
                        .buttonStyle(.borderless)
                        .font(.system(size: 11))
                        .foregroundStyle(Brand.secondary)
                }
            } else if model.doc.needsReview {
                Button {
                    Task { try? await model.confirmDocCompleted() }
                } label: {
                    GreyCapsule(text: "待确认 · 点击确认")
                }
                .buttonStyle(.plain)
                .help("句级覆盖率低于 90%，点击确认视为已完成")
            } else {
                GreyCapsule(text: model.doc.statusText)
            }
        }
        .fixedSize()
    }

    private var exportMenu: some View {
        Menu {
            Button("中英对照 PDF（重排版）") { doExport(format: "pdf", mode: "bilingual") }
            Button("纯中文 PDF（重排版）") { doExport(format: "pdf", mode: "zh") }
            Button("纯英文 PDF（重排版）") { doExport(format: "pdf", mode: "en") }
            Divider()
            Button("版式对照双页 PDF（左原页+右译文）") { doExport(format: "pdf", mode: "bilingual", layoutPDF: true) }
            Divider()
            Button("Word 文档（.docx）") { doExport(format: "docx", mode: "bilingual") }
            Button("Markdown（.md）") { doExport(format: "markdown", mode: "bilingual") }
        } label: {
            Label("导出", systemImage: "square.and.arrow.up")
                .font(.system(size: 12))
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()
    }

    private func doExport(format: String, mode: String, layoutPDF: Bool = false) {
        model.showStatus("正在生成导出文件…")
        Task { @MainActor in
            do {
                let tempFile = try await model.api.exportFile(docId: model.docId, format: format, mode: mode, layoutPDF: layoutPDF)
                let panel = NSSavePanel()
                panel.canCreateDirectories = true
                let ext = tempFile.pathExtension
                let baseName = "\(model.doc.displayTitle)_\(mode).\(ext)"
                panel.nameFieldStringValue = baseName.replacingOccurrences(of: "/", with: "_")
                panel.allowedContentTypes = [UTType(filenameExtension: ext) ?? .data]
                if panel.runModal() == .OK, let url = panel.url {
                    if FileManager.default.fileExists(atPath: url.path) {
                        try FileManager.default.removeItem(at: url)
                    }
                    try FileManager.default.copyItem(at: tempFile, to: url)
                    model.showStatus("已导出到：\(url.lastPathComponent)")
                    NSWorkspace.shared.activateFileViewerSelecting([url])
                }
            } catch {
                model.showStatus(error.localizedDescription)
            }
        }
    }

    private var subheader: some View {
        HStack {
            Text("第 \(model.currentPage) 页 / 共 \(model.pageCount) 页 · 原页 PDF")
                .font(.system(size: 11))
                .foregroundStyle(Brand.secondary)
            Spacer()
            Text(model.rightLoading ? model.rightStatusText : "译文矢量版式页（第 \(model.currentPage) 页）")
                .font(.system(size: 11))
                .foregroundStyle(Brand.muted)
        }
        .padding(.horizontal, 22)
        .frame(height: 26)
        .background(Brand.surface)
    }

    private var pageNavPill: some View {
        HStack(spacing: 4) {
            Button { jumpPage(delta: -1) } label: {
                Image(systemName: "chevron.left").font(.system(size: 10, weight: .medium))
                    .frame(width: 22, height: 22).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            Text("\(model.currentPage) / \(model.pageCount)")
                .font(.system(size: 11, design: .monospaced))
                .foregroundStyle(Brand.secondary)
                .frame(minWidth: 56)
            Button { jumpPage(delta: 1) } label: {
                Image(systemName: "chevron.right").font(.system(size: 10, weight: .medium))
                    .frame(width: 22, height: 22).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 2)
        .background(Color.white.opacity(0.95), in: RoundedRectangle(cornerRadius: 7))
        .overlay(RoundedRectangle(cornerRadius: 7).stroke(Brand.border, lineWidth: 0.8))
    }

    private var zoomCapsule: some View {
        HStack(spacing: 2) {
            Button { stageController.zoomOut() } label: {
                Image(systemName: "minus")
                    .font(.system(size: 11, weight: .medium))
                    .frame(width: 26, height: 24)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            Text("\(Int((model.zoom * 100).rounded()))%")
                .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                .frame(width: 50, alignment: .center)
                .foregroundStyle(Brand.ink)

            Button { stageController.zoomIn() } label: {
                Image(systemName: "plus")
                    .font(.system(size: 11, weight: .medium))
                    .frame(width: 26, height: 24)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            Divider().frame(height: 14).padding(.horizontal, 3)

            Button("适应宽度") { stageController.fitWidth() }
                .buttonStyle(.plain)
                .font(.system(size: 11.5))
                .padding(.horizontal, 7)
                .frame(height: 24)
        }
        .foregroundStyle(Brand.secondary)
        .padding(.horizontal, 6)
        .padding(.vertical, 2)
        .background(Color.white.opacity(0.96), in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Brand.border, lineWidth: 1))
    }

    private var stageContent: some View {
        ZStack {
            ReaderStageRepresentable(model: model, controller: stageController)
                .background(Color(nsColor: Brand.stageBackground))
        }
        .overlay(alignment: .topTrailing) {
            VStack(spacing: 8) {
                pageNavPill
                zoomCapsule
            }
            .shadow(color: Color.black.opacity(0.08), radius: 8, y: 2)
            .padding(.trailing, 20)
            .padding(.top, 12)
        }
        .overlay(alignment: .bottom) {
            if let target = model.editingTarget {
                SentenceInlineEditorView(
                    model: model,
                    initialTarget: target,
                    onClose: {
                        model.editingTarget = nil
                    }
                )
                .id(model.editorSessionID)
                .padding(.bottom, 12)
                .transition(.move(edge: .bottom).combined(with: .opacity))
            }
        }
        .animation(.easeOut(duration: 0.16), value: model.editingTarget?.id)
    }

    private func jumpPage(delta: Int) {
        let next = max(1, min(model.pageCount, model.currentPage + delta))
        stageController.scrollToPage(next)
        model.currentPage = next
    }

    private var statusBar: some View {
        HStack(spacing: 8) {
            Circle()
                .fill(model.loadError == nil ? Brand.blue : Color.gray)
                .frame(width: 6, height: 6)
                .help(model.loadError ?? "原生 PDFKit 矢量渲染引擎就绪")
            Text(model.loadError ?? "PDFKit 原生矢量渲染 · 纯本地")
                .font(.system(size: 10.5))
                .foregroundStyle(Brand.muted)
            Spacer()
            Text("⌘/Ctrl + 滚轮 或 触控板捏合：从光标处缩放 · ⌘= / ⌘- / ⌘0")
                .font(.system(size: 10.5))
                .foregroundStyle(Brand.muted)
        }
        .padding(.horizontal, 14)
        .frame(height: 24)
        .background(Brand.surface)
        .overlay(alignment: .top) { Divider().overlay(Brand.border) }
    }

    private struct SearchHit: Identifiable {
        let id = UUID()
        let page: Int
        let text: String
    }

    private var searchPopover: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Image(systemName: "magnifyingglass").foregroundStyle(Brand.muted)
                TextField("搜索本论文原文或译文…", text: $searchQuery)
                    .textFieldStyle(.plain)
                    .onSubmit { runSearch() }
                if searchBusy { ProgressView().scaleEffect(0.6).frame(width: 16, height: 16) }
            }
            .padding(8)
            .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(Brand.border, lineWidth: 1))

            if searchResults.isEmpty {
                Text(searchQuery.isEmpty ? "输入关键词后按回车搜索" : "未找到匹配内容")
                    .font(.system(size: 11.5))
                    .foregroundStyle(Brand.muted)
                    .padding(.vertical, 10)
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 4) {
                        ForEach(searchResults) { hit in
                            Button {
                                stageController.scrollToPage(hit.page)
                                model.currentPage = hit.page
                                showSearch = false
                            } label: {
                                HStack(alignment: .top, spacing: 8) {
                                    Text("第 \(hit.page) 页")
                                        .font(.system(size: 11, weight: .medium))
                                        .foregroundStyle(Brand.blue)
                                        .frame(width: 46, alignment: .leading)
                                    Text(hit.text)
                                        .font(.system(size: 11.5))
                                        .foregroundStyle(Brand.ink)
                                        .lineLimit(3)
                                        .multilineTextAlignment(.leading)
                                }
                                .padding(6)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 5))
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                .frame(maxHeight: 280)
            }
        }
        .padding(12)
        .frame(width: 380)
        .onChange(of: searchQuery) { _, q in
            if q.isEmpty { searchResults = [] }
        }
    }

    private func runSearch() {
        let q = searchQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else { return }
        searchBusy = true
        Task { @MainActor in
            defer { searchBusy = false }
            guard let obj = try? await model.api.searchDocument(docId: model.docId, query: q) else { return }
            var hits: [SearchHit] = []
            if let items = obj["items"] as? [[String: Any]] {
                for it in items {
                    let page = (it["page_number"] as? NSNumber)?.intValue ?? (it["page"] as? NSNumber)?.intValue ?? 1
                    let snippet = (it["snippet"] as? String) ?? (it["text"] as? String) ?? (it["source_text"] as? String) ?? (it["translation"] as? String) ?? ""
                    hits.append(SearchHit(page: page, text: snippet))
                }
            } else if let arr = obj["results"] as? [[String: Any]] {
                for it in arr {
                    let page = (it["page_number"] as? NSNumber)?.intValue ?? 1
                    let snippet = (it["snippet"] as? String) ?? (it["text"] as? String) ?? ""
                    hits.append(SearchHit(page: page, text: snippet))
                }
            }
            searchResults = hits
        }
    }
}

struct ReaderStageRepresentable: NSViewRepresentable {
    @ObservedObject var model: ReaderTabModel
    let controller: ReaderStageController

    func makeNSView(context: Context) -> BilingualStageNSView {
        let v = BilingualStageNSView()
        v.model = model
        controller.stage = v
        v.syncDocuments()
        return v
    }

    func updateNSView(_ nsView: BilingualStageNSView, context: Context) {
        nsView.model = model
        controller.stage = nsView
        nsView.syncDocuments()
        nsView.syncPageMetas()
        nsView.syncEditMode()
        nsView.syncEditorHighlight()
        if abs(nsView.zoomFactor - model.zoom) > 0.0001 {
            nsView.setZoomFactor(model.zoom)
        }
    }

    static func dismantleNSView(_ nsView: BilingualStageNSView, coordinator: ()) {
        nsView.teardown()
    }
}

final class ReaderStageController {
    weak var stage: BilingualStageNSView?
    func zoomIn() { stage?.zoomIn() }
    func zoomOut() { stage?.zoomOut() }
    func fitWidth() { stage?.fitWidth() }
    func scrollToPage(_ p: Int) { stage?.scrollToPage(p) }
}
