// live-edit runtime: the view tag without the environment taps (slice 7 step 13). Copy only, Debug only.
// Setup stages this in place of `../LiveEditSrc.swift` when the app died at launch with the taps built in: no layer
// around the tag, as in slice 6, so the panel can't trace inherited values in this app.
#if DEBUG
    import SwiftUI

    extension LiveEditEnvStore {
        /// The taps are not built into this copy.
        nonisolated static let built = false
    }

    public nonisolated func __src<V: View>(_ view: V, _ id: String) -> some View {
        LiveEditRedraw.touch()
        let tail = LiveEditRegistry.keep(view)
        return __designTimeSelection(view, id + tail)
    }
#endif
