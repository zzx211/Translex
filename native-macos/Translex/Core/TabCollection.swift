import Foundation

struct OpenTab: Identifiable, Equatable {
    let id: String
    let docId: String?
    var title: String
    var isPinned: Bool

    var isHome: Bool { docId == nil }
}

/// Pure tab state machine matching reference design:
/// - Leftmost "首页" is permanently fixed and has no pin/close buttons.
/// - Document tabs deduplicate by docId (opening an already-open document activates its existing tab).
/// - Pinned document tabs sort ahead of unpinned document tabs, preserving relative order.
/// - Closing the active tab activates its nearest remaining neighbor (preferring the left tab).
struct TabCollection: Equatable {
    static let homeID = "home"
    private(set) var tabs: [OpenTab] = [OpenTab(id: homeID, docId: nil, title: "首页", isPinned: true)]
    private(set) var selectedID: String = homeID

    var selectedTab: OpenTab {
        tabs.first(where: { $0.id == selectedID }) ?? tabs[0]
    }

    var documentTabs: [OpenTab] {
        tabs.filter { !$0.isHome }
    }

    func tab(forDoc docId: String) -> OpenTab? {
        tabs.first(where: { $0.docId == docId })
    }

    @discardableResult
    mutating func openDocument(docId: String, title: String) -> String {
        let cleanTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        if let idx = tabs.firstIndex(where: { $0.docId == docId }) {
            if !cleanTitle.isEmpty { tabs[idx].title = cleanTitle }
            selectedID = tabs[idx].id
            return tabs[idx].id
        }
        let id = "doc:\(docId)"
        let newTab = OpenTab(id: id, docId: docId, title: cleanTitle.isEmpty ? "未命名文献" : cleanTitle, isPinned: false)
        tabs.append(newTab)
        selectedID = id
        normalizeOrder()
        return id
    }

    mutating func updateTitle(docId: String, title: String) {
        guard !title.isEmpty, let idx = tabs.firstIndex(where: { $0.docId == docId }) else { return }
        tabs[idx].title = title
    }

    mutating func select(_ id: String) {
        guard tabs.contains(where: { $0.id == id }) else { return }
        selectedID = id
    }

    mutating func togglePin(id: String) {
        guard let idx = tabs.firstIndex(where: { $0.id == id }), !tabs[idx].isHome else { return }
        tabs[idx].isPinned.toggle()
        normalizeOrder()
    }

    mutating func closeTab(id: String) {
        guard let idx = tabs.firstIndex(where: { $0.id == id }), !tabs[idx].isHome else { return }
        let wasSelected = (selectedID == id)
        tabs.remove(at: idx)
        if wasSelected {
            // Prefer the tab to the left of the removed one; otherwise the next (now at idx).
            let fallbackIndex = max(0, min(idx - 1, tabs.count - 1))
            selectedID = tabs[fallbackIndex].id
        } else if !tabs.contains(where: { $0.id == selectedID }) {
            selectedID = Self.homeID
        }
    }

    mutating func closeOtherTabs(keeping id: String) {
        let keep = tabs.filter { $0.isHome || $0.id == id || $0.isPinned }
        tabs = keep
        normalizeOrder()
        if tabs.contains(where: { $0.id == id }) {
            selectedID = id
        } else if !tabs.contains(where: { $0.id == selectedID }) {
            selectedID = Self.homeID
        }
    }

    mutating func closeTabsToRight(of id: String) {
        guard let idx = tabs.firstIndex(where: { $0.id == id }) else { return }
        let toClose = tabs[(idx + 1)...].filter { !$0.isHome && !$0.isPinned }.map { $0.id }
        for cid in toClose {
            tabs.removeAll { $0.id == cid }
        }
        if !tabs.contains(where: { $0.id == selectedID }) {
            selectedID = id
        }
    }

    mutating func closeAllDocuments() {
        tabs = tabs.filter { $0.isHome }
        selectedID = Self.homeID
    }

    private mutating func normalizeOrder() {
        // Stable sort by pin priority keeps relative order inside pinned/unpinned groups.
        let home = tabs.filter { $0.isHome }
        let docs = tabs.filter { !$0.isHome }
        let pinned = docs.filter { $0.isPinned }
        let unpinned = docs.filter { !$0.isPinned }
        tabs = home + pinned + unpinned
    }
}
