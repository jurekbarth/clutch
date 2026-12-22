import AppKit
import SwiftUI

/// The floating "Hand Back to AI" panel. It stays above the browser on every space and never
/// takes keyboard focus, so it cannot interrupt someone typing a password.
@MainActor
final class SteeringPanel {
    private let model: AppModel
    private var panel: NSPanel?
    private var shown: Steer?

    init(model: AppModel) { self.model = model }

    func update(for steer: Steer?) {
        guard steer != shown else { return }
        shown = steer
        guard let steer else {
            panel?.orderOut(nil)
            panel = nil
            return
        }

        let panel = self.panel ?? makePanel()
        self.panel = panel
        let host = FirstClickHostingView(rootView: SteeringHUD(steer: steer) { [model] in model.answer(steer, handBack: $0) })
        panel.contentView = host
        panel.setContentSize(host.fittingSize)
        if !panel.isVisible, let area = NSScreen.main?.visibleFrame {
            // Bottom centre keeps clear of tabs, the address bar and most sign-in forms.
            panel.setFrameOrigin(NSPoint(x: area.midX - panel.frame.width / 2, y: area.minY + 28))
        }
        panel.orderFrontRegardless()
        NSAccessibility.post(element: panel, notification: .created)
    }

    private func makePanel() -> NSPanel {
        let panel = NSPanel(
            contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.title = "Clutch"
        panel.level = .floating
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        panel.hidesOnDeactivate = false
        panel.isMovableByWindowBackground = true
        panel.isReleasedWhenClosed = false
        panel.backgroundColor = .clear
        panel.isOpaque = false
        panel.hasShadow = true
        return panel
    }
}

/// The panel never has focus, so without this the first click would only be swallowed.
final class FirstClickHostingView<Content: View>: NSHostingView<Content> {
    override func acceptsFirstMouse(for _: NSEvent?) -> Bool { true }
}

/// The system's prominent style turns grey in a window without focus, which is always the case
/// here and would make both buttons look the same.
private struct HandBackButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .fontWeight(.semibold)
            .foregroundStyle(.white)
            .padding(.horizontal, 14)
            .padding(.vertical, 6)
            .background(Color(red: 0.07, green: 0.42, blue: 0.40), in: .rect(cornerRadius: 7))
            .opacity(configuration.isPressed ? 0.75 : 1)
    }
}

struct SteeringHUD: View {
    let steer: Steer
    let answer: (_ handBack: Bool) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                Image(systemName: "steeringwheel").font(.title2)
                Text("You're steering \(steer.domain)").font(.headline).lineLimit(1).truncationMode(.middle)
            }
            // The text comes from an AI that may have read a hostile page, so it is quoted
            // and attributed instead of being presented as advice from Clutch.
            VStack(alignment: .leading, spacing: 4) {
                Text("Your AI asks: “\(steer.instruction)”").lineLimit(4)
                Text("It never sees what you type. Clutch keeps you signed in on this Mac.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            .fixedSize(horizontal: false, vertical: true)
            HStack {
                Spacer()
                Button("Cancel", role: .cancel) { answer(false) }
                Button("Hand Back to AI") { answer(true) }.buttonStyle(HandBackButtonStyle())
            }
            .controlSize(.large)
        }
        .padding(18)
        .frame(width: 420)
        .background(Color(nsColor: .windowBackgroundColor), in: .rect(cornerRadius: 16))
        .overlay { RoundedRectangle(cornerRadius: 16).strokeBorder(.separator) }
    }
}
