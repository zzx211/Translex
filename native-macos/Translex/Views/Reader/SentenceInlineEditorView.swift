import SwiftUI

/// Draft & persistence state machine for the inline editor (pure, directly unit-testable).
@MainActor
final class EditorDraftController: ObservableObject {
    @Published var draft: String
    @Published var lastSaved: String
    @Published var feedback: String = ""
    @Published var isSaving: Bool = false

    init(initial: String) {
        self.draft = initial
        self.lastSaved = initial
    }

    var isDirty: Bool {
        draft.trimmingCharacters(in: .whitespacesAndNewlines) != lastSaved.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    @discardableResult
    func save(saveFn: (String) async throws -> String) async -> Bool {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else {
            feedback = "译文不能为空（如需还原机翻请点击「恢复机翻」）"
            return false
        }
        if !isDirty {
            feedback = "已保存"
            return true
        }
        isSaving = true
        defer { isSaving = false }
        do {
            feedback = "正在保存…"
            let saved = try await saveFn(text)
            lastSaved = saved
            draft = saved
            feedback = "已保存"
            return true
        } catch {
            // Never overwrite draft on error so user's typed text is never lost
            feedback = error.localizedDescription
            return false
        }
    }

    /// Returns true if safe to close (no unsaved changes or saved successfully).
    @discardableResult
    func closeSavingChanges(saveFn: (String) async throws -> String) async -> Bool {
        guard isDirty else { return true }
        return await save(saveFn: saveFn)
    }

    func discardUnsaved() {
        draft = lastSaved
        feedback = ""
    }
}

import SwiftUI

/// Inline bottom-docked editor card inside the main window (NO NSPopover).
/// Lives in the main window's view hierarchy so Chinese IME candidate windows never dismiss it,
/// keyboard focus is always native, and draft text is NEVER overwritten by background auto-save while typing.
struct SentenceInlineEditorView: View {
    @ObservedObject var model: ReaderTabModel
    let initialTarget: EditTarget
    let onClose: () -> Void

    init(model: ReaderTabModel, initialTarget: EditTarget, onClose: @escaping () -> Void) {
        self.model = model
        self.initialTarget = initialTarget
        self.onClose = onClose
        let initialText = initialTarget.item?.translation ?? initialTarget.label?.translation ?? ""
        _ctrl = StateObject(wrappedValue: EditorDraftController(initial: initialText))
    }

    @StateObject private var ctrl: EditorDraftController
    @State private var busyAction: String?
    @State private var showHistory = false
    @State private var historyItems: [HistoryEntry] = []
    @State private var showSplit = false
    @State private var splitText = ""
    @FocusState private var editorFocused: Bool

    /// Fresh target for CAS base_revision lookups, without ever mutating draft from outside edits.
    private var liveTarget: EditTarget {
        if let item = initialTarget.item,
           let found = model.pageMetas[initialTarget.page]?.items.first(where: { $0.id == item.id }) {
            return .group(found)
        }
        if let label = initialTarget.label,
           let found = model.pageMetas[initialTarget.page]?.figureLabels.first(where: { $0.labelId == label.labelId }) {
            return .figure(found, page: initialTarget.page)
        }
        return initialTarget
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 8) {
                Text(liveTarget.label != nil ? "编辑图内文字译文" : "编辑译文")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(Brand.ink)
                if liveTarget.isCustomGroup {
                    Text("组合句")
                        .font(.system(size: 10.5))
                        .foregroundStyle(Brand.secondary)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(Brand.canvas, in: Capsule())
                }
                Text(ctrl.feedback.isEmpty ? "⌘S 保存并关闭 · Esc 放弃未保存输入" : ctrl.feedback)
                    .font(.system(size: 11))
                    .foregroundStyle(Brand.secondary)
                    .lineLimit(1)
                Spacer()
                Button {
                    closeSavingChanges()
                } label: {
                    Text("关闭")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(Brand.secondary)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 4)
                        .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 6))
                }
                .buttonStyle(.plain)
            }

            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("原文（第 \(initialTarget.page) 页）")
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundStyle(Brand.muted)
                    ScrollView {
                        Text(sourceText)
                            .font(.system(size: 11.5))
                            .foregroundStyle(Brand.secondary)
                            .lineSpacing(2)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .padding(7)
                    .frame(width: 218, height: 86)
                    .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 6))
                }

                VStack(alignment: .leading, spacing: 4) {
                    Text("译文")
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundStyle(Brand.muted)
                    TextEditor(text: $ctrl.draft)
                        .font(.system(size: 13))
                        .accessibilityIdentifier("inline-draft-editor")
                        .focused($editorFocused)
                        .scrollContentBackground(.hidden)
                        .background(Color.white)
                        .padding(5)
                        .frame(height: 86)
                        .overlay(RoundedRectangle(cornerRadius: 6).stroke(Brand.blue.opacity(0.55), lineWidth: 1.2))
                        .background(RoundedRectangle(cornerRadius: 6).fill(Color.white))
                }
                .frame(maxWidth: .infinity)
            }

            HStack(spacing: 7) {
                Button("保存") { saveExplicitly() }
                    .accessibilityIdentifier("inline-save-btn")
                    .buttonStyle(BluePrimaryButtonStyle())
                    .keyboardShortcut("s", modifiers: .command)
                    .disabled(busyAction != nil)

                Button("撤销") {
                    runBusy("undo") { try await model.undoEdit(target: liveTarget); adoptServerValue() }
                }
                .disabled(busyAction != nil || liveTarget.label != nil)

                Button("历史") { toggleHistory() }
                    .disabled(busyAction != nil || liveTarget.label != nil)

                Button("恢复机翻") {
                    runBusy("restore") { try await model.restoreMachine(target: liveTarget); adoptServerValue() }
                }
                .disabled(busyAction != nil || liveTarget.label != nil)

                Menu("重译") {
                    Button("重译（保留人工修改）") {
                        runBusy("retranslate") { try await model.retranslate(target: liveTarget, replaceManual: false) }
                    }
                    Button("重译（允许覆盖本次修改）") {
                        runBusy("retranslate") { try await model.retranslate(target: liveTarget, replaceManual: true) }
                    }
                }
                .fixedSize()
                .disabled(busyAction != nil)

                if liveTarget.item != nil {
                    Button("合并下一句") {
                        runBusy("merge") { _ = try? await model.mergeWithNext(item: liveTarget.item!) }
                    }
                    .disabled(busyAction != nil)
                    if liveTarget.isCustomGroup {
                        Button(showSplit ? "收起拆分" : "拆分") {
                            showSplit.toggle()
                            if showSplit { splitText = ctrl.draft }
                        }
                        .disabled(busyAction != nil)
                    }
                }

                Spacer()
            }
            .controlSize(.small)

            if showSplit, liveTarget.item != nil {
                HStack(spacing: 8) {
                    TextEditor(text: $splitText)
                        .font(.system(size: 12))
                        .frame(height: 56)
                        .overlay(RoundedRectangle(cornerRadius: 5).stroke(Brand.border, lineWidth: 1))
                    Button("确认拆分") {
                        runBusy("split") {
                            try await model.split(item: liveTarget.item!, parts: splitText.components(separatedBy: "\n"))
                            adoptServerValue()
                            showSplit = false
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(Brand.blue)
                    .controlSize(.small)
                }
            }

            if showHistory {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 4) {
                        if historyItems.isEmpty {
                            Text("暂无历史修改记录")
                                .font(.system(size: 11))
                                .foregroundStyle(Brand.muted)
                                .padding(4)
                        }
                        ForEach(historyItems) { h in
                            HStack(spacing: 8) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("\(h.sourceLabel) · \(Formatters.displayTime(h.createdAt))")
                                        .font(.system(size: 10, weight: .medium))
                                        .foregroundStyle(Brand.muted)
                                    Text(h.newFinalTranslation ?? h.newText ?? "")
                                        .font(.system(size: 11))
                                        .foregroundStyle(Brand.ink)
                                        .lineLimit(2)
                                }
                                Spacer()
                                Button("恢复此版本") {
                                    runBusy("hist-\(h.id)") {
                                        try await model.restoreHistory(target: liveTarget, historyId: h.id)
                                        adoptServerValue()
                                        loadHistoryList()
                                    }
                                }
                                .controlSize(.mini)
                            }
                            .padding(5)
                            .background(Brand.canvas, in: RoundedRectangle(cornerRadius: 5))
                        }
                    }
                }
                .frame(maxHeight: 110)
            }
        }
        .padding(14)
        .frame(width: 700, alignment: .leading)
        .background(Color.white, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Brand.border, lineWidth: 1))
        .shadow(color: Color.black.opacity(0.14), radius: 18, x: 0, y: 6)
        .onAppear {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.08) {
                editorFocused = true
            }
        }
        .onExitCommand {
            ctrl.discardUnsaved()
            onClose()
        }
        .onChange(of: model.retranslateRefreshTick) {
            // Auto-fill freshly retranslated sentence into the editor only when user has no unsaved edits.
            guard !ctrl.isSaving, !ctrl.isDirty, let item = liveTarget.item else { return }
            ctrl.draft = item.translation
            ctrl.lastSaved = item.translation
            ctrl.feedback = "已同步最新重译译文"
        }
    }

    private var sourceText: String {
        liveTarget.label?.sourceText ?? liveTarget.item?.sourceText ?? initialTarget.item?.sourceText ?? initialTarget.label?.sourceText ?? ""
    }

    private func saveExplicitly() {
        guard busyAction == nil else { return }
        busyAction = "save"
        Task { @MainActor in
            let ok = await ctrl.save { try await model.saveEditAndRefreshAsync(target: liveTarget, text: $0) }
            busyAction = nil
            if ok { onClose() }
        }
    }

    private func closeSavingChanges() {
        editorFocused = false
        // Never block closing on background/retranslate busyAction: only guard against duplicate in-flight saves.
        if ctrl.isSaving { return }
        busyAction = "close-save"
        Task { @MainActor in
            let ok = await ctrl.closeSavingChanges { try await model.saveEditAndRefreshAsync(target: liveTarget, text: $0) }
            busyAction = nil
            if ok { onClose() }
        }
    }

    private func adoptServerValue() {
        if let fresh = model.pageMetas[initialTarget.page]?.items.first(where: { $0.id == initialTarget.item?.id })?.translation {
            ctrl.draft = fresh
            ctrl.lastSaved = fresh
            ctrl.feedback = "已同步"
        } else if let freshL = model.pageMetas[initialTarget.page]?.figureLabels.first(where: { $0.labelId == initialTarget.label?.labelId })?.translation {
            ctrl.draft = freshL
            ctrl.lastSaved = freshL
            ctrl.feedback = "已同步"
        }
    }

    private func runBusy(_ key: String, op: @escaping () async throws -> Void) {
        if busyAction != nil { return }
        busyAction = key
        Task { @MainActor in
            do {
                try await op()
            } catch {
                ctrl.feedback = error.localizedDescription
            }
            if busyAction == key { busyAction = nil }
        }
    }

    private func toggleHistory() {
        showHistory.toggle()
        if showHistory { loadHistoryList() }
    }

    private func loadHistoryList() {
        Task { @MainActor in
            historyItems = (try? await model.history(for: liveTarget)) ?? []
        }
    }
}
