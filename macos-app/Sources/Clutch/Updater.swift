import AppKit
import Observation
import Sparkle

/// Looks for new GitHub releases once a day. A found update is shown quietly in the menu, because
/// a window that appears by itself would interrupt someone who is signing in to a site.
@MainActor
@Observable
final class Updater: NSObject {
    /// The version waiting to be installed, if any.
    private(set) var availableVersion: String?
    /// True after the app was replaced by another version, until the user dismisses the note.
    private(set) var justUpdated: Bool

    @ObservationIgnored private var controller: SPUStandardUpdaterController?
    private static let lastVersionKey = "LastVersion"

    static let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "dev"

    /// Only release builds carry an update address.
    var isAvailable: Bool { controller != nil }

    override init() {
        let last = UserDefaults.standard.string(forKey: Self.lastVersionKey)
        justUpdated = last != nil && last != Self.version
        super.init()
        if last == nil { dismissUpdatedNote() }
        guard Bundle.main.object(forInfoDictionaryKey: "SUFeedURL") != nil else { return }
        controller = SPUStandardUpdaterController(startingUpdater: true, updaterDelegate: nil, userDriverDelegate: self)
    }

    var checksAutomatically: Bool {
        get {
            access(keyPath: \.checksAutomatically)
            return controller?.updater.automaticallyChecksForUpdates ?? false
        }
        set { withMutation(keyPath: \.checksAutomatically) { controller?.updater.automaticallyChecksForUpdates = newValue } }
    }

    /// Opens Sparkle's window: the release notes for a waiting update, or the result of a new check.
    func checkNow() {
        NSApp.activate()
        controller?.checkForUpdates(nil)
    }

    func dismissUpdatedNote() {
        UserDefaults.standard.set(Self.version, forKey: Self.lastVersionKey)
        justUpdated = false
    }
}

extension Updater: @preconcurrency SPUStandardUserDriverDelegate {
    var supportsGentleScheduledUpdateReminders: Bool { true }

    func standardUserDriverShouldHandleShowingScheduledUpdate(_: SUAppcastItem, andInImmediateFocus _: Bool) -> Bool { false }

    func standardUserDriverWillHandleShowingUpdate(_ handled: Bool, forUpdate update: SUAppcastItem, state _: SPUUserUpdateState) {
        if !handled { availableVersion = update.displayVersionString }
    }

    func standardUserDriverWillFinishUpdateSession() { availableVersion = nil }
}
