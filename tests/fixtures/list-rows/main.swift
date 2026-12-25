// The runtime's answers about a List's rows, without the app: the runtime's files and this file, compiled together and run
// offscreen. A sidebar List whose rows get a padding and lose it again, as a panel edit and its Undo do, then a change only
// the rows see. A row is laid out after the root's tag tree is collected, so a tree can hold a row's old place, or
// not have the row yet. Prints one JSON array for tests/helper/test_runtime_list_rows.py: after each change, where the tags
// say each row's title is, where SwiftUI put it, and what the first row's tag saw.
import AppKit
import SwiftUI

nonisolated(unsafe) var edited: CGFloat = 0
nonisolated(unsafe) var real: [Int: Double] = [:]

@MainActor @Observable final class Inset {
    static let shared = Inset()
    var value: CGFloat = 0
}

struct Row: View {
    let index: Int

    // A reload swaps the body's code, and with it the row's type. Here a global picks one of the two, read when a reload
    // runs the body again.
    var body: some View {
        edited > 0 ? __bodyOne { __src(line.padding(edited), "App/Row.swift:1:1") } : __bodyOne { __src(line, "App/Row.swift:1:1") }
    }

    private var line: some View {
        HStack(spacing: 10) {
            __src(Image(systemName: "pin.fill"), "App/Row.swift:2:5")
            __src(
                Text("Row \(index)").onGeometryChange(for: Double.self) { $0.frame(in: .global).minX } action: { real[index] = $0 },
                "App/Row.swift:3:5")
        }
        .padding(.leading, Inset.shared.value)
    }
}

struct Screen: View {
    @State private var selection: Int? = 0

    var body: some View { __bodyOne {
        __src(
            NavigationSplitView {
                __src(
                    List(0..<4, id: \.self, selection: $selection) { __src(Row(index: $0).tag($0), "App/Screen.swift:3:9") }
                        .navigationSplitViewColumnWidth(240),
                    "App/Screen.swift:2:5")
            } detail: {
                __src(Text("detail"), "App/Screen.swift:4:5")
            },
            "App/Screen.swift:1:1")
    } }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
_ = LiveEditReload.shared
// Far off every screen, so ordering it in shows nothing to the person at the Mac.
let frame = NSRect(x: -30000, y: -30000, width: 700, height: 400)
let window = NSWindow(contentRect: frame, styleMask: [.borderless], backing: .buffered, defer: false)
let hosting = NSHostingView(rootView: Screen().modifier(LiveEditRoot()))
hosting.sizingOptions = []
window.contentView = hosting
window.setFrame(frame, display: false)
window.orderFrontRegardless()

@MainActor func wait(_ seconds: Double) { RunLoop.main.run(until: Date().addingTimeInterval(seconds)) }

@MainActor func run() throws {
    let title = "App/Row.swift:3:5"
    let inspector = LiveEditInspector.shared
    inspector.attach(to: window)  // needs LIVE_EDIT_BRIDGE_DIR, which the test sets to a folder of its own
    var out: [[String: Any]] = []

    func note(_ change: String) {
        wait(0.6)  // two ticks of the inspector's timer at least, and time for the rows to move
        var tags: [Double] = [], places: [Double] = []
        // A tree that is never sent again stays wrong however long this waits; a slow machine only needs longer.
        for _ in 0..<12 {
            let rects = inspector.answer(["copies"], ["key": title])["rects"] as? [[Double]] ?? []
            tags = rects.sorted { $0[1] < $1[1] }.map { $0[0] }
            places = real.sorted { $0.key < $1.key }.map(\.value)
            if tags == places, !tags.isEmpty { break }
            wait(0.25)
        }
        _ = inspector.answer(["selectkey"], ["key": title])
        let selected = inspector.answer(["state"], [:])["selected"] as? [String: Any] ?? [:]
        out.append(["change": change, "tags": tags, "real": places, "saw": selected["values"] ?? NSNull()])
    }

    wait(1)
    for amount in [4, 0, 6, 0, 8, 0] as [CGFloat] {
        edited = amount
        NotificationCenter.default.post(name: Notification.Name("INJECTION_BUNDLE_NOTIFICATION"), object: nil)
        note("reload to padding \(Int(amount))")
    }
    for amount in [9, 3, 0] as [CGFloat] {
        Inset.shared.value = amount
        note("the rows' own change to \(Int(amount))")
    }
    // Still, the inspector asks for no more trees: some second soon has none.
    var still: [Int] = []
    for _ in 0..<5 where still.last != 0 {
        let before = LiveEditInspector.treesReceived
        wait(1)
        still.append(LiveEditInspector.treesReceived - before)
    }
    out.append(["change": "nothing", "trees": still, "kept": LiveEditRegistry.values.count,
                "live": LiveEditRegistry.live.count])
    print(String(decoding: try JSONSerialization.data(withJSONObject: out), as: UTF8.self))
}
try MainActor.assumeIsolated { try run() }
