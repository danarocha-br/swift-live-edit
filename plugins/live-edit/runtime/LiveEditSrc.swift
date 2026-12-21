// live-edit runtime: the view tag, with the environment taps (plan 7 step 3, #6). Copy only, Debug only.
// Setup swaps in `notaps/LiveEditSrc.swift` for an app that dies at launch with a modifier around every tag (slice 7
// step 13: Maccy's list views crash with any non-empty modifier layer there, even one whose body is `content`).
#if DEBUG
    import SwiftUI

    extension LiveEditEnvStore {
        /// The taps are built into this copy.
        nonisolated static let built = true
    }

    /// Plan 7 step 3 (#6): outside the tag, the environment tap records what the expression inherits, by serial.
    public nonisolated func __src<V: View>(_ view: V, _ id: String) -> some View {
        LiveEditRedraw.touch()
        let tail = LiveEditRegistry.keep(view)
        return ModifiedContent(
            content: __designTimeSelection(view, id + tail),
            modifier: LiveEditEnvTap(serial: LiveEditRegistry.lastSerial, on: LiveEditEnvStore.tapsOn))
    }
#endif
