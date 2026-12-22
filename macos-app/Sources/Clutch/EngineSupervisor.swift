import Foundation

/// Keeps `clutch-mcp serve` running for as long as the app is open.
@MainActor
final class EngineSupervisor {
    private var process: Process?
    private var isStopping = false
    private var failures = 0

    /// Bundled engine, or `$CLUTCH_ENGINE` when running with `swift run`.
    private var executable: URL? {
        if let path = ProcessInfo.processInfo.environment["CLUTCH_ENGINE"] { return URL(filePath: path) }
        let bundled = Bundle.main.bundleURL.appending(path: "Contents/MacOS/clutch-mcp")
        return FileManager.default.isExecutableFile(atPath: bundled.path(percentEncoded: false)) ? bundled : nil
    }

    var api: EngineAPI? {
        guard let process, process.isRunning,
              let endpoint = EngineAPI.endpoint(forPID: process.processIdentifier) else { return nil }
        return EngineAPI(endpoint: endpoint)
    }

    /// Returns false when this copy of the app has no engine at all.
    @discardableResult
    func start() -> Bool {
        guard let executable else { return false }
        let process = Process()
        process.executableURL = executable
        process.arguments = ["serve", "--parent-pid", String(ProcessInfo.processInfo.processIdentifier)]
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice  // the engine writes its own log file
        let startedAt = Date()
        process.terminationHandler = { [weak self] _ in
            Task { @MainActor in self?.didExit(after: Date().timeIntervalSince(startedAt)) }
        }
        do {
            try process.run()
            self.process = process
        } catch {
            didExit(after: 0)
        }
        return true
    }

    private func didExit(after uptime: TimeInterval) {
        process = nil
        guard !isStopping else { return }
        failures = uptime > 60 ? 0 : failures + 1
        let delay = min(pow(2, Double(failures)), 60)
        Task {
            try? await Task.sleep(for: .seconds(delay))
            if !isStopping, process == nil { start() }
        }
    }

    /// Gives the engine a moment to close any browser window it opened.
    func stop() {
        isStopping = true
        guard let process, process.isRunning else { return }
        process.terminate()
        let deadline = Date().addingTimeInterval(6)
        while process.isRunning, Date() < deadline { usleep(50_000) }
        if process.isRunning { kill(process.processIdentifier, SIGKILL) }
    }
}
