import AppKit
import SwiftUI

/// A panel the app opens itself, beside its menu bar item.
final class FloatingPanel: NSPanel {
    func show() {
        contentView = NSHostingView(rootView: ContentView())
        makeKeyAndOrderFront(nil)
    }
}
