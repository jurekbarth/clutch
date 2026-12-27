import SwiftUI

struct MenuView: View {
    @Bindable var model: AppModel
    @State private var confirmsClearAll = false
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label(model.title, systemImage: model.symbol).font(.headline)

            if let steer = model.steer {
                if steer.kind == .approve {
                    ApprovalView(steer: steer) { model.answer(steer, $0) }
                } else {
                    steering(steer)
                }
            }
            if !model.hasEngine {
                notice("This copy of Clutch is incomplete. Download it again.")
            } else if !model.hasChrome {
                notice("Clutch needs Google Chrome to open pages for you.")
                Link("Get Google Chrome", destination: URL(string: "https://www.google.com/chrome/")!)
            }
            if let message = model.errorMessage { notice(message) }
            updates

            Divider()
            clients
            Divider()
            sessions
            Divider()
            footer
        }
        .padding(16)
        .frame(width: 320)
        // The system's glass lets dark windows show through, which makes the small text unreadable.
        .background(Color(nsColor: .windowBackgroundColor).opacity(0.9), ignoresSafeAreaEdges: .all)
        .task { await model.refresh() }
        .onDisappear { confirmsClearAll = false }
    }

    private func steering(_ steer: Steer) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Finish on \(steer.domain) in the browser window, then hand back.")
                .fixedSize(horizontal: false, vertical: true)
            HStack {
                Button("Hand Back to AI") { model.answer(steer, .handback) }.buttonStyle(.borderedProminent)
                Button("Cancel") { model.answer(steer, .cancel) }
            }
        }
    }

    private func notice(_ text: String) -> some View {
        Label(text, systemImage: "exclamationmark.triangle")
            .font(.callout)
            .foregroundStyle(.orange)
            .fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder private var updates: some View {
        if let version = model.updater.availableVersion {
            HStack {
                Text("Clutch \(version) is available")
                Spacer()
                Button("Update…") { model.updater.checkNow() }.buttonStyle(.borderedProminent).controlSize(.small)
            }
        } else if model.updater.justUpdated {
            HStack(alignment: .firstTextBaseline) {
                Text("Clutch was updated. Restart your AI apps so they use the new version.")
                    .fixedSize(horizontal: false, vertical: true)
                Spacer()
                Button("OK") { model.updater.dismissUpdatedNote() }.controlSize(.small)
            }
        }
    }

    private var clients: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Use Clutch in").font(.subheadline).foregroundStyle(.secondary)
            ForEach(model.clients) { client in
                HStack {
                    VStack(alignment: .leading, spacing: 1) {
                        Text(client.name)
                        if client.error != nil {
                            caption("Its config file could not be read")
                        } else if client.enabled, client.stale == true {
                            caption("Points to another copy of Clutch")
                        } else if !client.detected {
                            caption("Not found on this Mac")
                        }
                    }
                    Spacer()
                    if client.enabled, client.stale == true {
                        Button("Repair") { model.setClient(client, enabled: true) }.controlSize(.small)
                    }
                    Toggle(client.name, isOn: Binding { client.enabled } set: { model.setClient(client, enabled: $0) })
                        .toggleStyle(.switch).controlSize(.small).labelsHidden()
                        .disabled(client.error != nil || (!client.detected && !client.enabled))
                }
            }
            if model.clients.contains(where: \.enabled) { caption("Restart an app after changing its switch.") }
        }
    }

    private var sessions: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("Saved sessions").font(.subheadline).foregroundStyle(.secondary)
                Spacer()
                if !model.sessions.isEmpty {
                    if confirmsClearAll {
                        Button("Delete all", role: .destructive) {
                            model.clearSession("all")
                            confirmsClearAll = false
                        }
                        Button("Keep") { confirmsClearAll = false }
                    } else {
                        Button("Clear…") { confirmsClearAll = true }
                    }
                }
            }
            .controlSize(.small)

            if model.sessions.isEmpty {
                caption("Sites you sign in to through Clutch appear here.")
            } else {
                ScrollView {
                    VStack(spacing: 6) { ForEach(model.sessions, content: row) }
                }
                .frame(maxHeight: 180)
                .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func row(_ session: SavedSession) -> some View {
        HStack {
            Image(systemName: session.signedInByUser ? "person.crop.circle.badge.checkmark" : "globe")
                .foregroundStyle(.secondary)
                .help(session.signedInByUser ? "You steered this site" : "Saved while browsing")
            VStack(alignment: .leading, spacing: 1) {
                Text(session.name).lineLimit(1).truncationMode(.middle)
                if let date = session.savedAt { caption(date.formatted(.relative(presentation: .named))) }
            }
            Spacer()
            Button("Delete the session for \(session.name)", systemImage: "trash") { model.clearSession(session.id) }
                .labelStyle(.iconOnly).buttonStyle(.borderless)
        }
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 10) {
            Toggle("Open at login", isOn: $model.opensAtLogin)
            if model.updater.isAvailable {
                @Bindable var updater = model.updater
                Toggle("Check for updates daily", isOn: $updater.checksAutomatically)
                HStack {
                    caption("Version \(Updater.version)")
                    Spacer()
                    Button("Check Now") { updater.checkNow() }.controlSize(.small)
                }
            }
            HStack {
                Button(copied ? "Copied" : "Copy HTTP Config") {
                    model.copyHTTPConfig()
                    copied = true
                    Task {
                        try? await Task.sleep(for: .seconds(2))
                        copied = false
                    }
                }
                .disabled(model.status == nil)
                .help("For MCP clients that connect over HTTP. Contains an access key, so keep it private.")
                Spacer()
                Button("Quit") { NSApp.terminate(nil) }
            }
        }
    }

    private func caption(_ text: String) -> some View {
        Text(text).font(.caption).foregroundStyle(.secondary)
    }
}
