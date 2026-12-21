// Slice 9 step 5's runtime check without the app (#37 Q4): ⌥↓ on a row declared in its caller's own file, shaped like
// `InboxActivityRow` in `InboxView`'s file, lands on the row's body, and ⌥↑ goes back. A badge from another file is the
// control. Prints one JSON object of answers for tests/helper/test_walk_definition.py.
import AppKit
import SwiftUI

struct Screen: View {
    var body: some View {
        __src(
            VStack(spacing: 0) {
                __src(ActivityRow(title: "Run"), "App/Today.swift:5:17")
                __src(Badge(), "App/Today.swift:6:17")
            }
            .frame(width: 400, height: 400),
            "App/Today.swift:4:13")
            .modifier(LiveEditRoot())
    }
}

/// Declared in its caller's file, as `InboxActivityRow` is.
struct ActivityRow: View {
    let title: String
    var body: some View {
        __src(
            HStack {
                __src(Text(title).padding(20), "App/Today.swift:25:17")
            }
            .frame(width: 400),
            "App/Today.swift:24:9")
    }
}

/// From another file.
struct Badge: View {
    var body: some View { __src(Text("3").padding(20), "Kit/Badge.swift:3:27") }
}

let app = NSApplication.shared
let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 400, height: 400), styleMask: [.borderless], backing: .buffered,
                      defer: false)
window.contentView = NSHostingView(rootView: Screen())
window.contentView?.layoutSubtreeIfNeeded()
RunLoop.main.run(until: Date().addingTimeInterval(0.6))

@MainActor func run() throws {
    let inspector = LiveEditInspector.shared
    func selected() -> Any { (inspector.answer(["state"], [:])["selected"] as? [String: Any])?["key"] ?? NSNull() }
    var out: [String: Any] = [:]
    for (name, key) in [("row", "App/Today.swift:5:17"), ("badge", "App/Today.swift:6:17")] {
        _ = inspector.answer(["selectkey"], ["key": key])
        _ = inspector.answer(["down"], [:])
        let inside = selected()
        _ = inspector.answer(["up"], [:])
        let back = selected()
        _ = inspector.answer(["down"], [:])
        out[name] = ["down": inside, "up": back, "downAgain": selected()]
    }
    let data = try JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])
    print(String(decoding: data, as: UTF8.self))
}
try MainActor.assumeIsolated { try run() }
