import Foundation

/// Something the AI needs from the user: a browser window to finish, or changes to approve.
struct Steer: Decodable, Identifiable, Equatable {
    enum Kind: String, Decodable { case steer, approve }
    enum Answer: String, Encodable { case handback, cancel, allow, allowSite = "allow_site" }

    let id: String
    let domain: String
    let instruction: String
    let kind: Kind
    /// For approvals: what exactly will be done.
    let steps: [String]
}

struct EngineStatus: Decodable, Equatable {
    enum Activity: String, Decodable {
        case cruising = "Cruising"
        case fetching = "Fetching"
        case steering = "Manual Steering"
    }

    let state: Activity
    let steers: [Steer]
    let port: Int
}

struct SavedSession: Decodable, Identifiable, Equatable {
    let id: String
    let domain: String
    /// Set for a regional view, such as "GB".
    let view: String?
    let savedAt: Date?
    let signedInByUser: Bool
    var name: String { view.map { "\(domain) (\($0) view)" } ?? domain }
}

struct MCPClient: Decodable, Identifiable, Equatable {
    let id: String
    let name: String
    let detected: Bool
    let enabled: Bool
    let stale: Bool?
    let error: String?
}

struct EngineError: LocalizedError {
    let message: String
    /// Engine errors read "CODE: Sentence." People only need the sentence.
    var errorDescription: String? {
        guard let colon = message.firstIndex(of: ":"),
              message[..<colon].allSatisfy({ $0.isUppercase || $0 == "_" }) else { return message }
        return message[message.index(after: colon)...].trimmingCharacters(in: .whitespaces)
    }
}

/// The localhost IPC of `clutch-mcp serve`.
struct EngineAPI: Sendable {
    struct Endpoint: Decodable, Sendable, Equatable {
        let port: Int
        let token: String
        let pid: Int32
    }

    let endpoint: Endpoint

    static let supportDirectory = URL.applicationSupportDirectory.appending(path: "Clutch")

    private static let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 45  // changing Claude Code runs its CLI
        configuration.connectionProxyDictionary = [:]
        return URLSession(configuration: configuration)
    }()

    /// Reads the endpoint, but only if it belongs to the engine we started.
    static func endpoint(forPID pid: Int32) -> Endpoint? {
        guard let data = try? Data(contentsOf: supportDirectory.appending(path: "ipc.json")),
              let endpoint = try? JSONDecoder().decode(Endpoint.self, from: data),
              endpoint.pid == pid else { return nil }
        return endpoint
    }

    func status() async throws -> EngineStatus {
        var request = request("ipc/status")
        request.timeoutInterval = 5
        return try await send(request)
    }

    func complete(_ steer: Steer, _ answer: Steer.Answer) async throws {
        struct Body: Encodable { let id: String; let action: Steer.Answer }
        struct Reply: Decodable {}
        let _: Reply = try await call("ipc/steer-complete", Body(id: steer.id, action: answer))
    }

    func sessions() async throws -> [SavedSession] {
        struct Reply: Decodable { let sessions: [SavedSession] }
        let reply: Reply = try await call("ipc/sessions")
        return reply.sessions
    }

    func clearSession(_ domain: String) async throws {
        struct Reply: Decodable {}
        let _: Reply = try await call("ipc/sessions/clear", ["domain": domain])
    }

    func clients() async throws -> [MCPClient] {
        struct Reply: Decodable { let clients: [MCPClient] }
        let reply: Reply = try await call("ipc/clients")
        return reply.clients
    }

    func setClient(_ id: String, enabled: Bool) async throws -> [MCPClient] {
        struct Body: Encodable { let id: String; let enabled: Bool }
        struct Reply: Decodable { let clients: [MCPClient] }
        let reply: Reply = try await call("ipc/clients", Body(id: id, enabled: enabled))
        return reply.clients
    }

    private func call<Reply: Decodable>(_ path: String) async throws -> Reply {
        try await send(request(path))
    }

    private func call<Reply: Decodable>(_ path: String, _ body: some Encodable) async throws -> Reply {
        var request = request(path)
        request.httpMethod = "POST"
        request.httpBody = try JSONEncoder().encode(body)
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        return try await send(request)
    }

    private func request(_ path: String) -> URLRequest {
        var request = URLRequest(url: URL(string: "http://127.0.0.1:\(endpoint.port)/\(path)")!)
        request.setValue("Bearer \(endpoint.token)", forHTTPHeaderField: "Authorization")
        return request
    }

    private func send<Reply: Decodable>(_ request: URLRequest) async throws -> Reply {
        let (data, response) = try await Self.session.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else {
            let message = (try? JSONDecoder().decode([String: String].self, from: data))?["error"]
            throw EngineError(message: message ?? "The Clutch engine did not accept the request.")
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        decoder.dateDecodingStrategy = .iso8601
        return try decoder.decode(Reply.self, from: data)
    }
}
