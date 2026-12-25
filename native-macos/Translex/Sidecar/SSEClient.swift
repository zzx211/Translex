import Foundation

/// Pure SSE frame parser fed with raw byte chunks.
///
/// Why NOT `URLSession.AsyncBytes.lines`: on macOS `bytes.lines` silently SKIPS empty lines, which breaks
/// SSE frame delimiters (`\n\n`) completely — any consumer waiting for `line.isEmpty` never dispatches.
/// This parser splits raw bytes on `\n` (stripping optional `\r`), treats empty lines as frame boundaries,
/// handles multi-line `data:`, ignores `: comment` heartbeats, and works across arbitrary chunk boundaries.
struct SSEFrameParser {
    private var raw = Data()
    private var eventName = "message"
    private var dataLines: [String] = []

    mutating func feed(_ chunk: Data) -> [(event: String, dataText: String)] {
        guard !chunk.isEmpty else { return [] }
        raw.append(chunk)
        var out: [(String, String)] = []
        var lineStart = 0
        var i = 0
        let count = raw.count
        while i < count {
            if raw[raw.startIndex + i] == 0x0A {  // '\n'
                let endIdx = raw.startIndex + i
                var slice = raw[raw.startIndex + lineStart ..< endIdx]
                if slice.last == 0x0D {  // '\r'
                    slice = slice.dropLast()
                }
                let line = String(data: Data(slice), encoding: .utf8) ?? ""
                if let frame = consumeLine(line) { out.append(frame) }
                lineStart = i + 1
            }
            i += 1
        }
        if lineStart > 0 {
            raw.removeSubrange(0 ..< (raw.startIndex + lineStart))
        }
        return out
    }

    /// Flush any trailing un-terminated frame when a stream reaches EOF.
    mutating func finish() -> [(event: String, dataText: String)] {
        var out: [(String, String)] = []
        if !raw.isEmpty {
            let line = String(data: raw, encoding: .utf8) ?? ""
            raw.removeAll()
            if let f = consumeLine(line) { out.append(f) }
        }
        if !dataLines.isEmpty {
            out.append((eventName, dataLines.joined(separator: "\n")))
        }
        resetFrame()
        return out
    }

    private mutating func consumeLine(_ line: String) -> (String, String)? {
        if line.isEmpty {
            guard !dataLines.isEmpty else {
                eventName = "message"
                dataLines = []
                return nil
            }
            let ev = eventName
            let payload = dataLines.joined(separator: "\n")
            resetFrame()
            return (ev, payload)
        }
        if line.hasPrefix(":") {
            return nil  // SSE comment / heartbeat
        }
        if line.hasPrefix("event:") {
            eventName = String(line.dropFirst(6)).trimmingCharacters(in: .whitespaces)
        } else if line.hasPrefix("data:") {
            var piece = String(line.dropFirst(5))
            if piece.hasPrefix(" ") { piece.removeFirst() }
            dataLines.append(piece)
        }
        // Ignore id: and retry: fields (not needed for our JSON event broker).
        return nil
    }

    private mutating func resetFrame() {
        eventName = "message"
        dataLines = []
    }
}

/// Subscribes to backend SSE /api/events stream and forwards decoded inner payloads to the main actor.
final class SSEClient: @unchecked Sendable {
    private let baseURL: URL
    private var task: Task<Void, Never>?

    init(baseURL: URL) {
        self.baseURL = baseURL
    }

    /// EventBroker wraps user payload as {"id":..., "type":..., "timestamp":..., "data": {...}}.
    /// Unwrap to inner payload dict (same as Web's `outer.data ?? outer`).
    static func extractPayload(_ obj: [String: Any]) -> [String: Any] {
        (obj["data"] as? [String: Any]) ?? obj
    }

    func start(onEvent: @escaping @MainActor @Sendable (String, [String: Any]) -> Void) {
        stop()
        task = Task.detached(priority: .utility) { [baseURL] in
            var retryDelay: UInt64 = 1_000_000_000
            let cfg = URLSessionConfiguration.ephemeral
            cfg.timeoutIntervalForRequest = 3600
            cfg.timeoutIntervalForResource = 24 * 3600
            let session = URLSession(configuration: cfg)
            defer { session.invalidateAndCancel() }

            while !Task.isCancelled {
                do {
                    var req = URLRequest(url: baseURL.appendingPathComponent("api/events"))
                    req.setValue("text/event-stream", forHTTPHeaderField: "Accept")
                    req.setValue("TranslexNative/1.0", forHTTPHeaderField: "X-Requested-With")
                    let (bytes, resp) = try await session.bytes(for: req)
                    guard let http = resp as? HTTPURLResponse, http.statusCode == 200 else {
                        throw URLError(.badServerResponse)
                    }
                    retryDelay = 1_000_000_000

                    var parser = SSEFrameParser()
                    var byteBatch: [UInt8] = []
                    byteBatch.reserveCapacity(4096)

                    func flushBatch() async {
                        guard !byteBatch.isEmpty else { return }
                        let frames = parser.feed(Data(byteBatch))
                        byteBatch.removeAll(keepingCapacity: true)
                        for (ev, text) in frames {
                            guard let d = text.data(using: .utf8),
                                  let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { continue }
                            let unwrapped = Self.extractPayload(obj)
                            await MainActor.run { onEvent(ev, unwrapped) }
                        }
                    }

                    for try await byte in bytes {
                        if Task.isCancelled { break }
                        byteBatch.append(byte)
                        if byteBatch.count >= 4096 {
                            await flushBatch()
                        }
                    }
                    // Stream ended cleanly: flush remaining bytes and any final frame before reconnecting.
                    await flushBatch()
                    for (ev, text) in parser.finish() {
                        guard let d = text.data(using: .utf8),
                              let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { continue }
                        await MainActor.run { onEvent(ev, Self.extractPayload(obj)) }
                    }
                    if !Task.isCancelled {
                        throw URLError(.networkConnectionLost)
                    }
                } catch {
                    if Task.isCancelled { break }
                }
                if Task.isCancelled { break }
                try? await Task.sleep(nanoseconds: retryDelay)
                retryDelay = min(retryDelay * 2, 10_000_000_000)
            }
        }
    }

    func stop() {
        task?.cancel()
        task = nil
    }
}
