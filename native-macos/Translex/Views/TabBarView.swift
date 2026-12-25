import UniformTypeIdentifiers
import SwiftUI

/// Multi-document horizontal tab bar matching the reference screenshot:
/// [首页] [Doc A (pin ×)] [Doc B (pin ×)] ... [+ ⌄]
struct TabBarView: View {
    @ObservedObject var appState: AppState
    @State private var hoveredTabId: String?

    var body: some View {
        HStack(spacing: 0) {
            // Traffic-light safe inset on hidden title bar
            Color.clear.frame(width: 72, height: 1)
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 0) {
                    homeTab
                    ForEach(appState.tabCollection.documentTabs) { tab in
                        docTab(tab)
                    }
                }
            }

            Spacer(minLength: 4)

            Button {
                Task { await pickAndUpload() }
            } label: {
                Image(systemName: "plus")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(Brand.secondary)
                    .frame(width: 28, height: 30)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("导入 PDF 到新标签")

            Menu {
                ForEach(appState.tabCollection.documentTabs) { tab in
                    Button {
                        appState.selectTab(id: tab.id)
                    } label: {
                        HStack {
                            if tab.id == appState.tabCollection.selectedID {
                                Image(systemName: "checkmark")
                            }
                            if tab.isPinned {
                                Image(systemName: "pin.fill")
                            }
                            Text(tab.title)
                        }
                    }
                }
                if !appState.tabCollection.documentTabs.isEmpty {
                    Divider()
                    Button("关闭当前标签") {
                        appState.closeTab(id: appState.tabCollection.selectedID)
                    }
                    .disabled(appState.tabCollection.selectedID == TabCollection.homeID)
                    Button("关闭其他未固定标签") {
                        let target = appState.tabCollection.selectedID == TabCollection.homeID
                            ? (appState.tabCollection.documentTabs.first?.id ?? TabCollection.homeID)
                            : appState.tabCollection.selectedID
                        appState.closeOtherTabs(keeping: target)
                    }
                    Button("全部关闭文献标签") {
                        appState.closeAllDocuments()
                    }
                }
            } label: {
                Image(systemName: "chevron.down")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(Brand.secondary)
                    .frame(width: 28, height: 30)
                    .contentShape(Rectangle())
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .help("查看全部已打开标签")
            .padding(.trailing, 8)
        }
        .frame(height: 38)
        .background(Color(red: 0.965, green: 0.969, blue: 0.976))
        .overlay(alignment: .bottom) {
            Rectangle().fill(Brand.border).frame(height: 0.8)
        }
    }

    private var homeTab: some View {
        let selected = appState.tabCollection.selectedID == TabCollection.homeID
        return Text("首页")
            .font(.system(size: 12.5, weight: selected ? .medium : .regular))
            .foregroundStyle(selected ? Brand.ink : Brand.secondary)
            .padding(.horizontal, 22)
            .frame(height: 31)
            .background(selected ? Color.white : Color.clear, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
            .padding(.horizontal, 5)
            .frame(maxHeight: .infinity)
            .contentShape(Rectangle())
            .onTapGesture { appState.selectTab(id: TabCollection.homeID) }
    }

    private func docTab(_ tab: OpenTab) -> some View {
        let selected = appState.tabCollection.selectedID == tab.id
        return HStack(spacing: 5) {
            Text(tab.title)
                .font(.system(size: 12.5, weight: selected ? .medium : .regular))
                .foregroundStyle(selected ? Brand.ink : Brand.secondary)
                .lineLimit(1)
                .truncationMode(.tail)
                .frame(minWidth: 40, maxWidth: 168, alignment: .leading)

            Spacer(minLength: 4)

            Button {
                appState.togglePinTab(id: tab.id)
            } label: {
                Image(systemName: tab.isPinned ? "pin.fill" : "pin")
                    .font(.system(size: 10.5))
                    .foregroundStyle(tab.isPinned ? Brand.blue : (hoveredTabId == tab.id ? Brand.secondary : Brand.muted.opacity(0.8)))
                    .frame(width: 20, height: 22)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help(tab.isPinned ? "取消固定标签" : "固定标签（固定在左侧，不受批量关闭影响）")

            Button {
                appState.closeTab(id: tab.id)
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 9.5, weight: .medium))
                    .foregroundStyle(Brand.secondary)
                    .frame(width: 18, height: 22)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("关闭标签")
        }
        .padding(.leading, 14)
        .padding(.trailing, 7)
        .frame(width: 205, height: 31)
        .background(
            selected
                ? Color(red: 0.878, green: 0.890, blue: 0.910)
                : (hoveredTabId == tab.id ? Color(red: 0.925, green: 0.933, blue: 0.945) : Color(red: 0.965, green: 0.969, blue: 0.976)),
            in: RoundedRectangle(cornerRadius: 6, style: .continuous)
        )
        .padding(.horizontal, 2)
        .frame(maxHeight: .infinity)
        .contentShape(Rectangle())
        .onTapGesture { appState.selectTab(id: tab.id) }
        .onHover { inside in
            hoveredTabId = inside ? tab.id : (hoveredTabId == tab.id ? nil : hoveredTabId)
        }
        .contextMenu {
            Button(tab.isPinned ? "取消固定标签" : "固定标签") {
                appState.togglePinTab(id: tab.id)
            }
            Divider()
            Button("关闭标签") { appState.closeTab(id: tab.id) }
            Button("关闭其他未固定标签") { appState.closeOtherTabs(keeping: tab.id) }
            Button("关闭右侧标签") { appState.closeTabsToRight(of: tab.id) }
            Divider()
            Button("全部关闭文献标签") { appState.closeAllDocuments() }
        }
    }

    private func pickAndUpload() async {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [UTType.pdf]
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = true
        if panel.runModal() == .OK {
            await appState.uploadPDFs(panel.urls)
        }
    }
}
