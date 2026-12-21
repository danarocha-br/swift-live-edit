// Slice 8 step 15's runtime check without the app: the runtime's files and this file, compiled together and run offscreen.
// A 400 × 260 window whose root is 300 pt tall, so its first row runs past the window's top, and a clipping box 50 pt tall
// that holds a 100 pt view (half shows) and a second one below it (none shows). Prints one JSON object of answers for
// tests/helper/test_runtime_picture.py: the state's window size, each view's `rect` and `visible`, and a shot's facts.
import AppKit
import SwiftUI

struct Screen: View {
    var body: some View {
        __src(
            VStack(spacing: 0) {
                __src(Text("top").frame(width: 400, height: 50), "App/Pic.swift:2:5")
                __src(
                    VStack(spacing: 0) {
                        __src(Color.red.frame(width: 100, height: 100), "App/Pic.swift:5:9")
                        __src(Color.blue.frame(width: 100, height: 100), "App/Pic.swift:6:9")
                    }
                    .frame(width: 400, height: 50, alignment: .top)
                    .clipped(),
                    "App/Pic.swift:4:5")
            }
            .frame(width: 400, height: 300, alignment: .top),
            "App/Pic.swift:1:1")
            .modifier(LiveEditRoot())
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
// Far off every screen, so ordering it in shows nothing to the person at the Mac.
let window = NSWindow(contentRect: NSRect(x: -30000, y: -30000, width: 400, height: 260), styleMask: [.borderless],
                      backing: .buffered, defer: false)
let hosting = NSHostingView(rootView: Screen())
hosting.sizingOptions = []
window.contentView = hosting
window.setFrame(NSRect(x: -30000, y: -30000, width: 400, height: 260), display: false)
window.orderFrontRegardless()
window.contentView?.layoutSubtreeIfNeeded()
RunLoop.main.run(until: Date().addingTimeInterval(0.6))

@MainActor func run() throws {
    let inspector = LiveEditInspector.shared
    inspector.attach(to: window)  // needs LIVE_EDIT_BRIDGE_DIR, which the test sets to a folder of its own
    var out: [String: Any] = ["backingScale": Double(window.backingScaleFactor)]
    out["windowSize"] = inspector.answer(["state"], [:])["windowSize"] ?? NSNull()
    var layers: [String: Any] = [:]
    for key in ["App/Pic.swift:2:5", "App/Pic.swift:5:9", "App/Pic.swift:6:9"] {
        _ = inspector.answer(["selectkey"], ["key": key])
        let selected = inspector.answer(["state"], [:])["selected"] as? [String: Any] ?? [:]
        layers[key] = ["rect": selected["rect"] ?? NSNull(), "visible": selected["visible"] ?? NSNull(),
                       "hasVisible": selected.keys.contains("visible")]
    }
    out["layers"] = layers
    let path = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : NSTemporaryDirectory() + "live-edit-picture.png"
    var shot = inspector.answer(["shot"], ["path": path])
    shot.removeValue(forKey: "path")
    out["shot"] = shot
    let data = try JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])
    print(String(decoding: data, as: UTF8.self))
}
try MainActor.assumeIsolated { try run() }
