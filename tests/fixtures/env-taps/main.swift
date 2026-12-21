// Plan 7 step 3's runtime check without the app: the runtime's files, a `LiveEditEnvKeys.swift` staged for `contentMargin`
// (this fixture's key; Tidepool's is hard-wired nowhere else), and this file, compiled together and run offscreen. Prints
// one JSON object of `env` answers for tests/helper/test_envkeys.py.
import AppKit
import SwiftUI

extension EnvironmentValues {
    @Entry var contentMargin: CGFloat = 20
}

nonisolated(unsafe) var serials: [String: Int] = [:]

/// `__src`, keeping the serial each key got.
func tagged<V: View>(_ view: V, _ id: String) -> some View {
    let out = __src(view, id)
    serials[id] = LiveEditRegistry.lastSerial
    return out
}

extension View {
    /// Like Tidepool's `typeStyle`: a custom modifier whose tagged body sets the font, as the tagged copy has it.
    func typeStyleLike() -> some View {
        __body { tagged(font(.system(size: 17, weight: .semibold)).lineSpacing(3), "Kit/LineHeight.swift:42:16") }
    }
}

struct Screen: View {
    var body: some View {
        tagged(
            HStack {
                tagged(
                    VStack {
                        tagged(
                            Text("12:30").typeStyleLike().foregroundStyle(Color(red: 0.2, green: 0.6, blue: 0.4)),
                            "Kit/ComposerBar.swift:178:9")
                        tagged(Text("plain").font(.system(size: 11)), "Kit/Plain.swift:5:9")
                        tagged(Text("missing").font(.custom("No Such Face", size: 24).weight(.semibold)), "Kit/Missing.swift:7:9")
                    }
                    .environment(\.contentMargin, 12),
                    "App/PanelFrame.swift:38:9")
                tagged(Text("page"), "Kit/ProjectSnapshotPage.swift:35:25")
            }
            .multilineTextAlignment(.trailing),
            "App/Root.swift:1:1")
    }
}

let app = NSApplication.shared
let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 400, height: 200), styleMask: [.borderless], backing: .buffered,
                      defer: false)
window.contentView = NSHostingView(rootView: Screen())
window.contentView?.layoutSubtreeIfNeeded()
RunLoop.main.run(until: Date().addingTimeInterval(0.5))

func chain(_ keys: [String]) -> [LiveEditEnv.Tag] {
    keys.map { LiveEditEnv.Tag(key: $0, name: $0, serial: serials[$0] ?? -1, value: LiveEditRegistry.values[serials[$0] ?? -1]) }
}

let dock = chain(["Kit/ComposerBar.swift:178:9", "App/PanelFrame.swift:38:9", "App/Root.swift:1:1"])
let plain = chain(["Kit/Plain.swift:5:9", "App/PanelFrame.swift:38:9", "App/Root.swift:1:1"])
let missing = chain(["Kit/Missing.swift:7:9", "App/PanelFrame.swift:38:9", "App/Root.swift:1:1"])
let page = chain(["Kit/ProjectSnapshotPage.swift:35:25", "App/Root.swift:1:1"])
var out: [String: Any] = [
    "pointsAvailable": LiveEditEnv.pointsAvailable,
    "dockFont": LiveEditEnv.answer(key: "font", chain: dock),
    "dockLineSpacing": LiveEditEnv.answer(key: "lineSpacing", chain: dock),
    "dockGutter": LiveEditEnv.answer(key: "\\.contentMargin", chain: dock),
    "dockForeground": LiveEditEnv.answer(key: "foreground", chain: dock),
    "dockAlignment": LiveEditEnv.answer(key: "multilineTextAlignment", chain: dock),
    "plainFont": LiveEditEnv.answer(key: "font", chain: plain),
    "missingFont": LiveEditEnv.answer(key: "font", chain: missing),
    "pageGutter": LiveEditEnv.answer(key: "contentMargin", chain: page),
    "pageControlSize": LiveEditEnv.answer(key: "controlSize", chain: page),
    "unknown": LiveEditEnv.answer(key: "nope", chain: page),
    "all": LiveEditEnv.answer(key: nil, chain: page),
    "tapped": LiveEditEnvStore.count,
]
LiveEditEnv.resolvesFonts = false
out["oldMacFont"] = LiveEditEnv.answer(key: "font", chain: dock)
LiveEditEnvStore.tapsOn = false
out["off"] = LiveEditEnv.answer(key: "font", chain: dock)
let data = try JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])
print(String(decoding: data, as: UTF8.self))
