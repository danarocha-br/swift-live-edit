// Slice 7 step 4's runtime check without the app: the runtime's files and this file, compiled together and run offscreen.
// A Text styled by a custom modifier whose body is tagged (as the tagged copy has `typeStyle`), and a card modifier that
// draws a background. With `LIVE_EDIT_MODIFIERS` naming those bodies, a click on them picks the call site. Prints one JSON
// object of answers for tests/helper/test_modifier_pick.py.
import AppKit
import SwiftUI

extension View {
    /// Like Tidepool's `typeStyle` (`LineHeight.swift` 40–45): its body's chain is tagged at 42:16.
    func typeStyleLike() -> some View {
        __body { __src(font(.system(size: 40, weight: .semibold)).lineSpacing(3).padding(.vertical, 6), "Kit/LineHeight.swift:42:16") }
    }

    /// A modifier that draws: its background shape is tagged inside its body (`Card.swift` 10–14).
    func cardLike() -> some View {
        __body {
            __src(
                padding(30).background { __src(RoundedRectangle(cornerRadius: 8).fill(.gray), "Kit/Card.swift:12:30") },
                "Kit/Card.swift:12:9")
        }
    }
}

struct Screen: View {
    var body: some View {
        __src(
            VStack(spacing: 0) {
                __src(Text("12:30").typeStyleLike(), "Kit/ComposerBar.swift:178:9")
                __src(Text("card").cardLike(), "App/Home.swift:20:13")
            }
            .frame(width: 400, height: 400),
            "App/Root.swift:1:1")
            .modifier(LiveEditRoot())
    }
}

let app = NSApplication.shared
let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 400, height: 400), styleMask: [.borderless], backing: .buffered,
                      defer: false)
window.contentView = NSHostingView(rootView: Screen())
window.contentView?.layoutSubtreeIfNeeded()
RunLoop.main.run(until: Date().addingTimeInterval(0.6))

@MainActor func run() throws {
    let inspector = LiveEditInspector.shared
    let layers = inspector.answer(["layers"], [:])["rows"] as? [[String: Any]] ?? []
    var out: [String: Any] = ["rows": layers.map { "\($0["indent"]!) \($0["key"]!)" }]
    // Every 10 points down the middle column: what each point picks.
    var column: [String] = []
    for y in stride(from: 5, to: 400, by: 10) {
        let a = inspector.answer(["pickat"], ["x": 200, "y": y])
        column.append("\(y) \(a["picked"] as? String ?? "-") | \(a["modifierHit"] as? String ?? "-") | \(a["reason"] ?? "")")
    }
    out["column"] = column
    // ⌥↑ from the shape a card draws: selected through its key, then up.
    _ = inspector.answer(["selectkey"], ["key": "Kit/Card.swift:12:30"])
    _ = inspector.answer(["up"], [:])
    out["upFromShape"] = (inspector.answer(["state"], [:])["selected"] as? [String: Any])?["key"] ?? NSNull()
    let data = try JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])
    print(String(decoding: data, as: UTF8.self))
}
try MainActor.assumeIsolated { try run() }
