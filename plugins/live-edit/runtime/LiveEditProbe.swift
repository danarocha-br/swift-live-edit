// live-edit runtime: the setup proof's probe (spec 3.2 step 11). It lives in the tagged copy only, inside the runtime,
// and reaches the screen through `LiveEditRoot`, so the real tree is never touched (plan 9.2).
//
// Setup edits the marker below in the copy; once the reload compiled, loaded, interposed and redrew, the probe's body
// writes the new line to the file the helper named. That is the proof that an edit reaches the screen.
#if DEBUG
    import SwiftUI

    struct LiveEditProbe: View {
        var body: some View {
            let line = "live-edit-probe marker=base generation=\(LiveEditReload.shared.generation)"
            let _ = Self.publish(line)
            Color.clear.frame(width: 1, height: 1).allowsHitTesting(false)
        }

        private static func publish(_ line: String) -> Bool {
            guard let path = ProcessInfo.processInfo.environment["LIVE_EDIT_PROBE"] else { return false }
            try? line.write(toFile: path, atomically: true, encoding: .utf8)
            return true
        }
    }
#endif
