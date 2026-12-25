import Foundation
import Darwin

enum SidecarState: Equatable {
    case idle
    case starting(String)
    case ready(URL)
    case failed(String)
}

@MainActor
final class SidecarManager: ObservableObject {
    @Published private(set) var state: SidecarState = .idle
    @Published private(set) var baseURL: URL?
    @Published private(set) var ownsProcess: Bool = false

    private var process: Process?
    private var logHandle: FileHandle?
    private var startTask: Task<Void, Never>?
    private var intentionalStop = false

    private(set) var targetDataDir: URL = SidecarManager.resolveTargetDataDir()

    var logFileURL: URL {
        if ProcessInfo.processInfo.environment["TRANSLEX_DATA_DIR"] != nil {
            return targetDataDir.appendingPathComponent("logs/native-sidecar.log")
        }
        let logs = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0].appendingPathComponent("Logs/Translex", isDirectory: true)
        return logs.appendingPathComponent("sidecar.log")
    }

    static func resolveTargetDataDir(env: [String: String] = ProcessInfo.processInfo.environment) -> URL {
        let fm = FileManager.default
        if let d = env["TRANSLEX_DATA_DIR"], !d.isEmpty {
            return URL(fileURLWithPath: d).standardizedFileURL
        }
        if let d = env["ACADEMIC_TRANSLATOR_DATA_DIR"], !d.isEmpty {
            return URL(fileURLWithPath: d).standardizedFileURL
        }
        let ptrPath: String = env["ACADEMIC_TRANSLATOR_POINTER_FILE"] ?? (NSHomeDirectory() + "/.academic-translator/data-location.json")
        if let data = fm.contents(atPath: ptrPath),
           let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let dir = obj["data_dir"] as? String, !dir.isEmpty {
            return URL(fileURLWithPath: (dir as NSString).expandingTildeInPath).standardizedFileURL
        }
        return URL(fileURLWithPath: NSHomeDirectory() + "/Library/Application Support/AcademicTranslator")
    }

    func startIfNeeded() {
        if startTask != nil { return }
        targetDataDir = SidecarManager.resolveTargetDataDir()
        startTask = Task { [weak self] in await self?.runStartSequence() }
    }

    func retryStart() {
        Task {
            await stopAsync(timeout: 8)
            startTask = nil
            intentionalStop = false
            startIfNeeded()
        }
    }

    private func setState(_ s: SidecarState) {
        state = s
    }

    private func runStartSequence() async {
        intentionalStop = false
        setState(.starting("正在检测本地引擎…"))

        // 1. Discover an already running backend for the SAME data directory (mirrors scripts/instance_query.py).
        if let existing = await findExistingInstance() {
            let client = APIClient(baseURL: existing)
            let hasNative = await client.hasNativeVectorEndpoint()
            if hasNative {
                self.process = nil
                self.ownsProcess = false
                self.baseURL = existing
                self.ownsProcess = false
                setState(.ready(existing))
                return
            }
            // Running backend predates vector PDF endpoint. Gracefully restart OUR app's backend service
            // so native rendering works without touching any user data or saved task progress.
            if let oldPid = readInstancePidAndPort()?.pid, isSameAppProcess(pid_t(oldPid)) {
                setState(.starting("正在重启本地引擎以启用原生矢量阅读（任务进度自动保留）…"))
                kill(pid_t(oldPid), SIGTERM)
                let deadline = Date().addingTimeInterval(28)
                while Date() < deadline {
                    if kill(pid_t(oldPid), 0) != 0 { break }
                    try? await Task.sleep(nanoseconds: 300_000_000)
                }
                if kill(pid_t(oldPid), 0) == 0 {
                    kill(pid_t(oldPid), SIGKILL)
                    try? await Task.sleep(nanoseconds: 500_000_000)
                }
            }
        }

        // 2. Spawn our own sidecar.
        do {
            let spec = try resolveLaunchSpec()
            let port = try Self.allocateLoopbackPort()
            setState(.starting("正在启动本地引擎（端口 \(port)）…"))

            let logURL = logFileURL
            try FileManager.default.createDirectory(at: logURL.deletingLastPathComponent(), withIntermediateDirectories: true)
            if !FileManager.default.fileExists(atPath: logURL.path) {
                FileManager.default.createFile(atPath: logURL.path, contents: nil)
            }
            let handle = try FileHandle(forWritingTo: logURL)
            handle.seekToEndOfFile()
            let banner = "\n\n===== Translex native sidecar start \(Date()) =====\n".data(using: .utf8)!
            handle.write(banner)
            self.logHandle = handle

            let proc = Process()
            proc.executableURL = spec.pythonURL
            let asgiTarget = ProcessInfo.processInfo.environment["TRANSLEX_ASGI_MODULE"] ?? "app.asgi:app"
            proc.arguments = [
                "-m", "uvicorn", asgiTarget,
                "--app-dir", spec.backendDir.path,
                "--host", "127.0.0.1",
                "--port", "\(port)",
                "--no-access-log",
                "--timeout-graceful-shutdown", "5",
            ]
            proc.currentDirectoryURL = spec.backendDir
            proc.standardOutput = handle
            proc.standardError = handle

            var env = ProcessInfo.processInfo.environment
            for k in ["PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONINSPECT", "PYTHONUSERBASE", "VIRTUAL_ENV", "PYTHONPYCACHEPREFIX"] {
                env.removeValue(forKey: k)
            }
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:" + (env["PATH"] ?? "")
            env["PYTHONNOUSERSITE"] = "1"
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PYTHONUNBUFFERED"] = "1"
            env["PYTHONUTF8"] = "1"
            env["ACADEMIC_TRANSLATOR_PORT"] = "\(port)"

            let userEnv = ProcessInfo.processInfo.environment
            if let dd = userEnv["TRANSLEX_DATA_DIR"], !dd.isEmpty {
                env["ACADEMIC_TRANSLATOR_DATA_DIR"] = dd
                env["ACADEMIC_TRANSLATOR_POINTER_FILE"] = URL(fileURLWithPath: dd).appendingPathComponent(".native-test-pointer.json").path
            }
            // Never preload local llama model on app launch by default (reading-first, instant startup).
            env["ACADEMIC_TRANSLATOR_WARMUP_MODEL"] = userEnv["TRANSLEX_WARMUP_MODEL"] ?? "0"
            if let aw = userEnv["TRANSLEX_AUTO_WORKER"] { env["ACADEMIC_TRANSLATOR_AUTO_WORKER"] = aw }

            if spec.embeddedSitePackagesURL != nil, let spp = spec.embeddedSitePackagesURL {
                env["PYTHONPATH"] = spp.path
                env["PYTHONHOME"] = spec.pythonHomeURL?.path
            }
            proc.environment = env

            intentionalStop = false
            proc.terminationHandler = { [weak self, weak proc] finished in
                Task { @MainActor [weak self, weak proc] in
                    guard let self, let proc else { return }
                    if self.process !== proc { return }
                    self.process = nil
                    let wasIntentional = self.intentionalStop
                    if !wasIntentional {
                        let tail = self.readLogTail()
                        self.baseURL = nil
                        self.ownsProcess = false
                        self.setState(.failed("本地引擎意外退出（代码 \(finished.terminationStatus)）。\n\(tail)"))
                    }
                }
            }

            try proc.run()
            self.process = proc
            self.ownsProcess = true

            let candidateURL = URL(string: "http://127.0.0.1:\(port)")!
            let pollClient = APIClient(baseURL: candidateURL)
            let deadline = Date().addingTimeInterval(90)
            while Date() < deadline {
                if intentionalStop { return }
                if !proc.isRunning {
                    let tail = readLogTail()
                    throw NSError(domain: "TranslexSidecar", code: 1, userInfo: [NSLocalizedDescriptionKey: "本地引擎进程提前退出（代码 \(proc.terminationStatus)）。\n\(tail)"])
                }
                if let data = try? await pollClient.getData("/api/health", timeout: 3),
                   let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                   (obj["ok"] as? Bool) == true, (obj["name"] as? String) == "Academic Translator" {
                    let hasNative = await pollClient.hasNativeVectorEndpoint()
                    if !hasNative {
                        throw NSError(domain: "TranslexSidecar", code: 2, userInfo: [NSLocalizedDescriptionKey: "本地引擎未包含原生矢量接口，请确认 backend 代码已更新。"])
                    }
                    self.baseURL = candidateURL
                    self.ownsProcess = true
                    setState(.ready(candidateURL))
                    return
                }
                try? await Task.sleep(nanoseconds: 250_000_000)
            }
            throw NSError(domain: "TranslexSidecar", code: 3, userInfo: [NSLocalizedDescriptionKey: "本地引擎启动超时（90 秒）。请查看日志：\n\(logURL.path)\n\(readLogTail())"])
        } catch {
            setState(.failed(error.localizedDescription))
        }
    }

    private struct LaunchSpec {
        let pythonURL: URL
        let pythonHomeURL: URL?
        let backendDir: URL
        let embeddedSitePackagesURL: URL?
    }

    private func resolveLaunchSpec() throws -> LaunchSpec {
        let fm = FileManager.default
        let userEnv = ProcessInfo.processInfo.environment

        var backendDir: URL? = nil
        if let b = userEnv["TRANSLEX_BACKEND_DIR"], !b.isEmpty {
            backendDir = URL(fileURLWithPath: b)
        } else if let bundledBackend = Bundle.main.resourceURL?.appendingPathComponent("backend"),
                  fm.fileExists(atPath: bundledBackend.appendingPathComponent("app/asgi.py").path) {
            backendDir = bundledBackend
        } else {
            // Walk up from .app location (e.g. <repo>/native-macos/build/Translex.app) to locate backend/.
            var cursor = Bundle.main.bundleURL
            for _ in 0..<7 {
                let cand = cursor.appendingPathComponent("backend")
                if fm.fileExists(atPath: cand.appendingPathComponent("app/asgi.py").path) {
                    backendDir = cand
                    break
                }
                let parentRepo = cursor.appendingPathComponent("backend")
                if fm.fileExists(atPath: parentRepo.appendingPathComponent("app/asgi.py").path) {
                    backendDir = parentRepo
                    break
                }
                cursor.deleteLastPathComponent()
            }
            // Also check sibling directory of .app bundle (e.g. Translex.app next to backend/)
            if backendDir == nil, let res = Bundle.main.resourceURL {
                let sibling = res.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("backend")
                if fm.fileExists(atPath: sibling.appendingPathComponent("app/asgi.py").path) {
                    backendDir = sibling
                }
            }
        }
        guard let backend = backendDir else {
            throw NSError(domain: "TranslexSidecar", code: 10, userInfo: [NSLocalizedDescriptionKey: "未找到后端代码目录（backend/app/asgi.py）。请使用完整 .app 包或在项目目录中运行。"])
        }

        // Embedded relocatable Python inside .app (download-and-run mode).
        if let res = Bundle.main.resourceURL {
            let pyHome = res.appendingPathComponent("runtime/python")
            let pyBin = pyHome.appendingPathComponent("bin/python3")
            let sitePkgs = res.appendingPathComponent("runtime/site-packages")
            if fm.isExecutableFile(atPath: pyBin.path) {
                return LaunchSpec(
                    pythonURL: pyBin,
                    pythonHomeURL: pyHome,
                    backendDir: backend,
                    embeddedSitePackagesURL: sitePkgs
                )
            }
        }

        if let py = userEnv["TRANSLEX_PYTHON"], !py.isEmpty {
            return LaunchSpec(pythonURL: URL(fileURLWithPath: py), pythonHomeURL: nil, backendDir: backend, embeddedSitePackagesURL: nil)
        }

        // Repo dev .venv next to backend/
        let repoRoot = backend.deletingLastPathComponent()
        let venvPy = repoRoot.appendingPathComponent(".venv/bin/python")
        if fm.isExecutableFile(atPath: venvPy.path) {
            return LaunchSpec(pythonURL: venvPy, pythonHomeURL: nil, backendDir: backend, embeddedSitePackagesURL: nil)
        }

        throw NSError(domain: "TranslexSidecar", code: 11, userInfo: [NSLocalizedDescriptionKey: "未找到可用的 Python 运行时（未找到内嵌 runtime 或项目 .venv）。"])
    }

    private static func allocateLoopbackPort() throws -> Int {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno)) }
        defer { close(fd) }
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))
        let bindResult = withUnsafePointer(to: &addr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
                bind(fd, sa, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bindResult == 0 else { throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno)) }
        var outAddr = sockaddr_in()
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let nameResult = withUnsafeMutablePointer(to: &outAddr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
                getsockname(fd, sa, &len)
            }
        }
        guard nameResult == 0 else { throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno)) }
        return Int(UInt16(bigEndian: outAddr.sin_port))
    }

    private func resolveDataDirFilePath(_ relative: String) -> URL {
        targetDataDir.appendingPathComponent(relative)
    }

    private func readInstancePidAndPort() -> (pid: Int, port: Int)? {
        let infoURL = resolveDataDirFilePath("instance-info.json")
        guard let data = try? Data(contentsOf: infoURL),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let pid = (obj["pid"] as? NSNumber)?.intValue,
              let port = (obj["port"] as? NSNumber)?.intValue,
              pid > 0, port > 0 else { return nil }
        return (pid, port)
    }

    private func isSameAppProcess(_ pid: pid_t) -> Bool {
        guard kill(pid, 0) == 0 || errno == EPERM else { return false }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/ps")
        p.arguments = ["-p", "\(pid)", "-o", "command="]
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = Pipe()
        do {
            try p.run()
            p.waitUntilExit()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            let s = String(data: data, encoding: .utf8) ?? ""
            return s.contains("uvicorn") || s.contains("app.asgi:app")
        } catch {
            return false
        }
    }

    private func findExistingInstance() async -> URL? {
        guard let info = readInstancePidAndPort() else { return nil }
        let pid = pid_t(info.pid)
        guard isSameAppProcess(pid) else { return nil }
        let candidate = URL(string: "http://127.0.0.1:\(info.port)")!
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 2
        let session = URLSession(configuration: cfg)
        defer { session.invalidateAndCancel() }
        guard let (data, resp) = try? await session.data(from: candidate.appendingPathComponent("api/health")),
              let http = resp as? HTTPURLResponse, http.statusCode == 200,
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              (obj["ok"] as? Bool) == true, (obj["name"] as? String) == "Academic Translator" else {
            return nil
        }
        return candidate
    }

    private func readLogTail() -> String {
        let url = logFileURL
        guard let fh = try? FileHandle(forReadingFrom: url) else { return "" }
        defer { try? fh.close() }
        let size = fh.seekToEndOfFile()
        let offset = size > 3000 ? size - 3000 : 0
        fh.seek(toFileOffset: offset)
        let data = fh.readDataToEndOfFile()
        return String(data: data, encoding: .utf8) ?? ""
    }


    /// Returns PID of sidecar only when this manager spawned and still owns a running process.
    func ownedProcessPIDForTermination() -> Int32? {
        if intentionalStop { return nil }
        guard ownsProcess, let p = process, p.isRunning else { return nil }
        return p.processIdentifier
    }

    /// Pure POSIX blocking termination (no Swift Concurrency MainActor dependency — safe during NSApp.terminate).
    nonisolated static func terminatePidBlocking(pid: Int32, timeout: TimeInterval) {
        guard pid > 1 else { return }
        kill(pid, SIGTERM)
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if kill(pid, 0) != 0 { return }
            usleep(120_000)
        }
        if kill(pid, 0) == 0 {
            kill(pid, SIGKILL)
            usleep(200_000)
        }
    }

    func stopAsync(timeout: TimeInterval = 10) async {
        intentionalStop = true
        let proc = self.process
        let owns = self.ownsProcess
        self.process = nil

        guard owns, let proc, proc.isRunning else {
            closeLogHandle()
            baseURL = nil
            ownsProcess = false
            state = .idle
            return
        }

        let pid = proc.processIdentifier
        await Task.detached(priority: .userInitiated) {
            kill(pid, SIGTERM)
            let deadline = Date().addingTimeInterval(timeout)
            while Date() < deadline {
                if kill(pid, 0) != 0 { return }
                usleep(150_000)
            }
            kill(pid, SIGKILL)
        }.value

        closeLogHandle()
        baseURL = nil
        ownsProcess = false
        startTask = nil
        state = .idle
    }

    private func closeLogHandle() {
        let h = logHandle
        logHandle = nil
        try? h?.close()
    }
}
