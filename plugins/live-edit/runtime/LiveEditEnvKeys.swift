// live-edit runtime: the app's own environment keys the environment tap reads (plan 7 step 3, #6). Copy only, Debug only.
// This is the empty default. At setup the helper writes this file again, in the copy only, with one reader per key path it
// was given (`helper/envkeys.py`), so the runtime reads a custom key through the app's own key path, which the copy compiles.
#if DEBUG
    import SwiftUI

    enum LiveEditEnvKeys {
        /// The custom keys' names, as the helper gave them.
        nonisolated static let names: [String] = []

        /// Each custom key's value in `env`, by name.
        @MainActor static func read(_ env: EnvironmentValues) -> [String: Any] { [:] }
    }
#endif
