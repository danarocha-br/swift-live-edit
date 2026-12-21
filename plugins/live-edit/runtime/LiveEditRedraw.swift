// live-edit runtime: how a reload reaches the screen, and loading InjectionNext's client (spec 4.3, 4.4).
// Copy only, Debug only. Ported from the spikes' SpikeRedraw (observer route) and SpikeReload.
#if DEBUG
    import AppKit
    import Foundation
    import Observation
    import SwiftUI

    /// Counts injections and resets. Every tag reads `generation`, so after an injection every tagged body runs again with
    /// its identity and state kept (the observer route). `resets` is the root's identity: only a reset rebuilds the root.
    @MainActor @Observable public final class LiveEditReload {
        public static let shared = LiveEditReload()
        public private(set) var generation = 0
        public private(set) var resets = 0

        private init() {
            NotificationCenter.default.addObserver(
                forName: Notification.Name("INJECTION_BUNDLE_NOTIFICATION"), object: nil, queue: .main
            ) { _ in
                MainActor.assumeIsolated {
                    LiveEditReload.shared.generation += 1
                    // The helper counts reloads from this line on the app's stdout.
                    print("[live-edit] injected generation \(LiveEditReload.shared.generation)")
                }
            }
        }

        /// Rebuilds the root (the reset route, Part B).
        public func resetRoot() -> Int {
            resets += 1
            return resets
        }

        /// The `reload-start` entry point. Loads InjectionNext's client bundle from the path the helper passes, and only then.
        public static func start() {
            _ = shared
            guard LiveEditInspector.isOn else { return }
            LiveEditBridge.start()
            guard let path = ProcessInfo.processInfo.environment["LIVE_EDIT_INJECTION_BUNDLE"] else {
                print("[live-edit] no injection bundle: reloads are off")
                return
            }
            let loaded = Bundle(path: path)?.load() ?? false
            print("[live-edit] injection bundle loaded: \(loaded)")
        }
    }

    public enum LiveEditRedraw {
        /// The root's identity, read inside the root's body (the `root-id` entry point).
        @MainActor public static var rootID: Int {
            _ = LiveEditReload.shared.generation
            return LiveEditReload.shared.resets
        }

        /// What a tag does for the observer route. Runs while a body is evaluated, so Observation records the dependency.
        nonisolated static func touch() {
            guard Thread.isMainThread else { return }
            MainActor.assumeIsolated { _ = LiveEditReload.shared.generation }
        }
    }
#endif
