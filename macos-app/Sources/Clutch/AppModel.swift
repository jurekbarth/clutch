import AppKit
import Observation
import ServiceManagement

@MainActor
@Observable
final class AppModel {
    private(set) var status: EngineStatus?
    private(set) var sessions: [SavedSession] = []
    private(set) var clients: [MCPClient] = []
    /// Steering requests the user already answered, until the engine confirms they are gone.
    private(set) var answered: Set<String> = []
    private(set) var hasEngine = true
    private(set) var hasChrome = true
    var errorMessage: String?
    let updater = Updater()

    var steer: Steer? { status?.steers.first { !answered.contains($0.id) } }

    @ObservationIgnored private let supervisor = EngineSupervisor()
    @ObservationIgnored private lazy var panel = SteeringPanel(model: self)

    var title: String {
        guard hasEngine else { return "Engine missing" }
        if steer?.kind == .approve { return "Waiting for your OK" }
        return status?.state.rawValue ?? "Starting…"
    }

    var symbol: String {
        switch status?.state {
        case .steering: "hand.raised.fill"
        case .fetching: "arrow.down.circle"
        case .cruising: updater.availableVersion == nil ? "steeringwheel" : "steeringwheel.badge.exclamationmark"
        case nil: "steeringwheel.slash"
        }
    }

    func start() {
        checkChrome()
        hasEngine = supervisor.start()
        Task {
            while !Task.isCancelled {
                await poll()
                try? await Task.sleep(for: .milliseconds(steer == nil ? 1000 : 400))
            }
        }
    }

    func stop() { supervisor.stop() }

    private func poll() async {
        let wasSteering = status?.state == .steering
        let new = try? await supervisor.api?.status()
        if new != status { status = new }
        answered.formIntersection(new?.steers.map(\.id) ?? [])
        panel.update(for: steer)
        if wasSteering, new?.state != .steering { await refresh() }
    }

    /// Called when the menu opens.
    func refresh() async {
        checkChrome()
        await perform { api in
            sessions = try await api.sessions()
            clients = try await api.clients()
        }
    }

    func answer(_ steer: Steer, _ answer: Steer.Answer) {
        answered.insert(steer.id)
        panel.update(for: self.steer)
        Task {
            await perform { try await $0.complete(steer, answer) }
            // If that failed, the request is still pending and must become visible again.
            if errorMessage != nil { answered.remove(steer.id) }
        }
    }

    func setClient(_ client: MCPClient, enabled: Bool) {
        Task { await perform { clients = try await $0.setClient(client.id, enabled: enabled) } }
    }

    func clearSession(_ domain: String) {
        Task {
            await perform { api in
                try await api.clearSession(domain)
                sessions = try await api.sessions()
            }
        }
    }

    func copyHTTPConfig() {
        guard let endpoint = supervisor.api?.endpoint else { return }
        let config = """
        {
          "mcpServers": {
            "clutch": {
              "url": "http://127.0.0.1:\(endpoint.port)/mcp",
              "headers": { "Authorization": "Bearer \(endpoint.token)" }
            }
          }
        }
        """
        let item = NSPasteboardItem()
        item.setString(config, forType: .string)
        // Asks clipboard managers not to keep the token.
        item.setString("", forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
        NSPasteboard.general.clearContents()
        NSPasteboard.general.writeObjects([item])
    }

    var opensAtLogin: Bool {
        get {
            access(keyPath: \.opensAtLogin)
            return SMAppService.mainApp.status == .enabled
        }
        set {
            withMutation(keyPath: \.opensAtLogin) {
                do {
                    if newValue { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
                } catch {
                    errorMessage = error.localizedDescription
                }
            }
        }
    }

    private func checkChrome() {
        hasChrome = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.google.Chrome") != nil
    }

    private func perform(_ work: (EngineAPI) async throws -> Void) async {
        guard let api = supervisor.api else { return }
        do {
            try await work(api)
            errorMessage = nil
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}
