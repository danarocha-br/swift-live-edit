// live-edit runtime: the pick and the selection (spec 5.1 to 5.3, 5.9, 7.5). Copy only, Debug only.
// Ported from the spikes' SpikeInspector, keeping the page route only: no native
// Layers or Design window, no verdicts, no benchmark.
#if DEBUG
    import AppKit
    import QuartzCore
    import SwiftUI

    struct LiveEditEntry: Codable, Sendable {
        var key: String
        var path: String
        var line: Int
        var column: Int
        var name: String
        var enclosing: String
        var excerpt: String
        var modifiers: [String]
        var clips: Bool
        var decoration: Bool
    }

    struct LiveEditLayer: Identifiable {
        let id: String  // index path
        let key: String  // Module/File.swift:L:C
        let serial: Int
        /// Where the view is drawn: the tag inside its render effects, when the chain has one.
        let rect: CGRect
        var visible: CGRect  // rect after the clipping ancestors
        let entry: LiveEditEntry?
        var children: [LiveEditLayer]
        let depth: Int
        /// Drawn at opacity 0 or `.hidden()`, by its own modifiers or an ancestor's.
        let hidden: Bool
        /// `.allowsHitTesting(false)`, its own or an ancestor's.
        let passesClicks: Bool
        /// Draws nothing but shapes.
        let onlyShapes: Bool
        /// An AppKit view with no tags inside, or a Canvas.
        let maySeeThrough: Bool

        var name: String { entry?.name ?? key }
        var file: String { String(key.split(separator: ":").first ?? "") }
        var isStackOfLayers: Bool { entry?.name == "ZStack" }
        var isStructure: Bool { ["ForEach", "Group", "ViewThatFits", "AnyView", "EmptyView", "Spacer"].contains(name) }
        var isReference: Bool {
            ["content", "view", "root", "base", "modifier", "label", "configuration.label", "lines", "trailing", "body", "self"]
                .contains(name)
        }
        var isWrapper: Bool {
            let drawn = children.filter { !$0.hidden }
            return drawn.count == 1 && abs(drawn[0].rect.width - rect.width) < 1 && abs(drawn[0].rect.height - rect.height) < 1
        }
        func isAncestor(of other: LiveEditLayer) -> Bool { other.id.hasPrefix(id + "/") }
        var area: CGFloat { visible.width * visible.height }
    }

    struct LiveEditRow {
        let layer: LiveEditLayer
        let indent: Int
    }

    @MainActor public final class LiveEditInspector {
        public static let shared = LiveEditInspector()
        /// On only when the helper launched the app.
        public nonisolated static let isOn = ProcessInfo.processInfo.environment["LIVE_EDIT_BRIDGE_DIR"] != nil
        /// The hold (spec 7.5): the window does not close when it loses the key while Swift Live Edit runs.
        public nonisolated static let keepsOpen = isOn && ProcessInfo.processInfo.environment["LIVE_EDIT_HOLD"] == "1"
        /// Modules whose views are components, for "the component as used here".
        /// Plan 5 step 8 (spec 9.10, H3): the component files, `Module/File.swift` → the rule that made it one, written by the
        /// helper at launch (`helper/components.py`). Replaces slice 1's `LIVE_EDIT_COMPONENT_MODULES`.
        nonisolated static let componentFiles: [String: String] = {
            guard let path = ProcessInfo.processInfo.environment["LIVE_EDIT_COMPONENTS"],
                let data = FileManager.default.contents(atPath: path),
                let map = try? JSONSerialization.jsonObject(with: data) as? [String: String]
            else { return [:] }
            return map
        }()

        /// The `attach-window` entry point fills these when the app names its tabs.
        public var readTab: @MainActor () -> String = { "" }
        public var selectTab: @MainActor (String) -> Void = { _ in }

        private(set) var selected: LiveEditLayer?
        private var chain: [LiveEditLayer] = []
        private var rows: [LiveEditRow] = []
        private var rowsVersion = 0
        private var clickNumber = 0
        private var pickReason = ""
        /// An ⌥-click selected, and no plain click in the app has ended selecting since.
        private var selecting = false
        /// Where tags went in the last reload, and the line to show when a selection clears because of it.
        private var remap: [String: String] = [:]
        private var selectionNote = ""
        /// H7 (plan 5 step 9): an ⌥-click in another of the app's windows, which this version can't inspect.
        private var otherWindowNote = ""
        private var otherWindowAt = 0.0

        private var roots: [LiveEditLayer] = []
        private var signature = ""
        nonisolated(unsafe) private static var latest: _IdentifiedViewTree = .empty
        nonisolated(unsafe) private static var dirty = false
        /// How many trees have come, for `tests/helper/test_runtime_list_rows.py`.
        nonisolated(unsafe) static var treesReceived = 0
        private weak var window: NSWindow?
        /// The attached window, readable from a view's body (which runs on the main thread, but isn't isolated to it).
        nonisolated(unsafe) private static weak var attached: NSWindow?
        /// The attached window has closed: another window of the same kind may take its place (slice 10 step 6).
        private var windowClosed = false
        /// Set once the closed window has been seen hidden. A window that is shown again after that (the same `NSWindow`,
        /// as a single-`Window` scene does) is the attached window again, not a closed one.
        private var closedSeenHidden = false
        private var closeObserver: Any?
        private var timer: Timer?
        /// How many more times to ask the root for its tree (`askForTree`), of `asksPerChange` after each change.
        private var asksLeft = 0
        private static let asksPerChange = 2
        /// A hash of every layer's key and rectangle in the last tree: the `signature` has only the shown rows'.
        private var placesHash = 0
        /// The last serial given out at each of the latest ticks, oldest first.
        private var serialsAtTicks: [Int] = []
        private static let ticksKept = 6
        /// Windows of the same kind that asked to be attached while another one was open, oldest first. When the attached
        /// window closes, the first of them still open takes over.
        private var waiting: [WeakWindow] = []

        private struct WeakWindow {
            weak var window: NSWindow?
        }
        private var outline: LiveEditOutlineWindow?
        /// Plan 5 step 18 (spec 7.9, H8): while a panel field has focus, every drawn, uncovered copy of the selection's key
        /// is outlined in one window over the app's. Cleared on blur (the page), a new selection and a reload.
        private var focusWindow: LiveEditFocusWindow?
        private var focusKey: String?
        private var focusReload = (generation: 0, resets: 0)
        private var focusFrame = CGRect.null
        private var manifest: [String: LiveEditEntry] = [:]
        private var manifestStamp: Date?
        /// Slice 7 step 4 (#10, #11): each custom modifier's body lines, `Module/File.swift` → `[[first, last]]`, written by
        /// the helper from its syntax index (`LIVE_EDIT_MODIFIERS`) and read again when it changes, as edits move lines. A
        /// layer tagged inside one is the modifier's own code: not a row, skipped by ⌥↑/⌥↓, and a click on it is a click on
        /// the view the modifier is applied to.
        private var modifierBodies: [String: [[Int]]] = [:]
        private var modifierStamp: Date?
        private var monitors: [Any] = []
        private var hiddenAncestor = false
        private var passesClicksAncestor = false
        /// The views walked away from, to walk back down to.
        private var walked: [LiveEditLayer] = []
        /// The call ⌥↓ went inside from, so ⌥↑ retraces it (slice 9 step 5).
        private var definitionCaller: LiveEditLayer?
        private var openedAtLaunch = false

        private init() {
            reloadManifestIfChanged()
            reloadModifiersIfChanged()
        }

        nonisolated static func received(_ tree: _IdentifiedViewTree) {
            latest = tree
            dirty = true
            treesReceived += 1
        }

        /// A tree from a root that finds its own window (slice 10 step 6). Only the attached window's tree is kept: a second
        /// window of the same kind (⌘N) builds the same views, and must not overwrite the first one's, and a root whose
        /// window isn't known yet has nothing to say until it is, when its body runs again.
        nonisolated static func received(_ tree: _IdentifiedViewTree, from window: NSWindow?) {
            guard let window, window === attached else { return }
            received(tree)
        }

        private var manifestPath: String? { ProcessInfo.processInfo.environment["LIVE_EDIT_MANIFEST"] }

        private func reloadManifestIfChanged() {
            guard let path = manifestPath,
                let stamp = (try? FileManager.default.attributesOfItem(atPath: path)[.modificationDate]) as? Date,
                stamp != manifestStamp, let data = FileManager.default.contents(atPath: path),
                let decoded = try? JSONDecoder().decode([String: LiveEditEntry].self, from: data)
            else { return }
            manifestStamp = stamp
            manifest = decoded
            Self.dirty = true
        }

        private func reloadModifiersIfChanged() {
            guard let path = ProcessInfo.processInfo.environment["LIVE_EDIT_MODIFIERS"],
                let stamp = (try? FileManager.default.attributesOfItem(atPath: path)[.modificationDate]) as? Date,
                stamp != modifierStamp, let data = FileManager.default.contents(atPath: path),
                let decoded = try? JSONDecoder().decode([String: [[Int]]].self, from: data)
            else { return }
            modifierStamp = stamp
            modifierBodies = decoded
            Self.dirty = true
            signature = ""  // the rows change even when the tree doesn't
        }

        /// The layer is tagged inside a custom modifier's body.
        func inModifierBody(_ layer: LiveEditLayer) -> Bool {
            guard let ranges = modifierBodies[Self.fileKey(layer.key)] else { return false }
            let parts = layer.key.split(separator: ":")
            guard parts.count >= 3, let line = Int(parts[parts.count - 2]) else { return false }
            return ranges.contains { $0.count == 2 && $0[0] <= line && line <= $0[1] }
        }

        /// The click's pick: the hit, lifted out of a custom modifier's body to the view it is applied to, then the component
        /// rule. `lifted` is the modifier layer the hit landed on, when it did.
        private func pick(at point: CGPoint) -> (inner: LiveEditLayer?, picked: LiveEditLayer?, reason: String, lifted: LiveEditLayer?) {
            var inner = hit(at: point)
            var lifted: LiveEditLayer?
            if let first = inner, inModifierBody(first) {
                lifted = first
                inner = ancestors(of: first).last { !inModifierBody($0) }
            }
            let (picked, reason) = componentPick(inner, at: point)
            return (inner, picked, reason, lifted)
        }

        // MARK: Attaching

        /// The `attach-window` entry point, and the root modifier's `attachesWindow` form.
        ///
        /// One window is inspected at a time. A second call for the same window changes nothing. A call for another window
        /// is ignored while the first is open (⌘N: the first stays inspected), and takes over once the first has closed (a
        /// window closed and opened again is a new `NSWindow`), replacing the old window's monitors and timer.
        public func attach(to window: NSWindow) {
            guard Self.isOn else { return }
            // The window is gone but its monitors aren't: let go of them, so nothing is added twice.
            if self.window == nil, !monitors.isEmpty { detach() }
            if let current = self.window {
                if current === window { return }
                guard windowClosed else {
                    waiting.removeAll { $0.window == nil || $0.window === window }
                    waiting.append(WeakWindow(window: window))
                    return
                }
                detach()
            }
            waiting.removeAll { $0.window == nil || $0.window === window }
            self.window = window
            Self.attached = window
            windowClosed = false
            closedSeenHidden = false
            closeObserver = NotificationCenter.default.addObserver(
                forName: NSWindow.willCloseNotification, object: window, queue: .main
            ) { [weak self] _ in
                MainActor.assumeIsolated {
                    self?.windowClosed = true
                    // Once the close is through: another window of the app that asked to be attached takes over.
                    DispatchQueue.main.async {
                        MainActor.assumeIsolated { self?.handOver() }
                    }
                }
            }
            window.acceptsMouseMovedEvents = true
            LiveEditOrderOutTrace.install(for: window)
            outline = LiveEditOutlineWindow()
            focusWindow = LiveEditFocusWindow()
            Self.dirty = true  // the new window's root sends its tree again once it knows its window
            LiveEditAttachment.shared.changed()
            monitors.append(
                NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown]) { [weak self] event in
                    nonisolated(unsafe) let event = event
                    let swallowed = MainActor.assumeIsolated {
                        guard let self else { return false }
                        if event.window !== window {
                            // H7: one inspectable window in v1. The click goes on to the app as usual; the page says why
                            // nothing was selected.
                            if event.modifierFlags.contains(.option), let other = event.window, other.isVisible,
                                !(other is LiveEditOutlineWindow)
                            {
                                let name = window.title.isEmpty ? (ProcessInfo.processInfo.processName) : window.title
                                self.otherWindowNote = "Only `\(name)` can be inspected in this version."
                                self.otherWindowAt = ProcessInfo.processInfo.systemUptime
                                print("[live-edit] other window: \(other.title)")
                            }
                            return false
                        }
                        self.otherWindowNote = ""
                        guard event.modifierFlags.contains(.option) else {
                            // A plain click in the app ends selecting; the app's keys are its own again.
                            self.selecting = false
                            return false
                        }
                        self.click(at: self.point(of: event))
                        return true
                    }
                    return swallowed ? nil : event
                } as Any)
            monitors.append(
                NSEvent.addLocalMonitorForEvents(matching: [.keyDown]) { [weak self] event in
                    nonisolated(unsafe) let event = event
                    let swallowed = MainActor.assumeIsolated { self?.key(event.keyCode, flags: event.modifierFlags) ?? false }
                    return swallowed ? nil : event
                } as Any)
            let timer = Timer(timeInterval: 0.25, repeats: true) { [weak self] _ in
                MainActor.assumeIsolated {
                    self?.reloadManifestIfChanged()
                    self?.reloadModifiersIfChanged()
                    self?.keepFocusOutlines()  // first, so a reload clears the outlines before the new tree draws any
                    self?.refresh()
                    self?.askForTree()
                    self?.noteVisibility()
                    self?.followClosedWindow()
                }
            }
            RunLoop.main.add(timer, forMode: .common)
            self.timer = timer
            print("[live-edit] inspector attached")
        }

        /// While the attached window is closed: it shown again takes back its place, and a waiting window that has become
        /// visible since takes over.
        private func followClosedWindow() {
            guard windowClosed else { return }
            if window?.isVisible == true {
                if closedSeenHidden {
                    windowClosed = false
                    closedSeenHidden = false
                }
            } else {
                closedSeenHidden = true
            }
            handOver()
        }

        /// The attached window has closed: the first window that waited for it and is still open is attached instead.
        private func handOver() {
            guard windowClosed else { return }
            waiting.removeAll { $0.window == nil }
            guard let next = waiting.compactMap(\.window).first(where: { $0.isVisible }) else { return }
            attach(to: next)
        }

        /// Lets go of the closed window: its monitors, timer, outlines and selection, so a new attach starts clean and
        /// nothing is added twice.
        private func detach() {
            monitors.forEach { NSEvent.removeMonitor($0) }
            monitors = []
            timer?.invalidate()
            timer = nil
            if let closeObserver { NotificationCenter.default.removeObserver(closeObserver) }
            closeObserver = nil
            select(nil)  // clears the selection's outline and the focus outlines
            clearFocus("window closed")
            for panel in [outline, focusWindow] as [NSWindow?] {
                if let panel {
                    panel.parent?.removeChildWindow(panel)
                    panel.orderOut(nil)
                }
            }
            outline = nil
            focusWindow = nil
            roots = []
            signature = ""
            otherWindowNote = ""
            lastVisible = nil
            selecting = false
            hiddenAncestor = false
            passesClicksAncestor = false
            Self.latest = .empty
            asksLeft = 0
            placesHash = 0
            serialsAtTicks = []
            window = nil
            Self.attached = nil
            print("[live-edit] inspector detached from a closed window")
        }

        /// The app's own way to show the window, kept so the page can show it again after it was closed.
        private var opener: (@MainActor () -> Void)?

        /// The `attach-window` entry point's `open`: shows the window once at launch, through the app's own method, so no
        /// launch argument is needed (spec 3b.3).
        public func openAtLaunch(_ open: @escaping @MainActor () -> Void) {
            guard Self.isOn, !openedAtLaunch else { return }
            openedAtLaunch = true
            opener = open
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
                MainActor.assumeIsolated {
                    open()
                    print("[live-edit] window opened at launch")
                }
            }
        }

        private var lastVisible: Bool?

        /// One line on the app's stdout each time the window shows or hides, so the hold (spec 7.5) can be checked.
        private func noteVisibility() {
            let visible = window?.isVisible ?? false
            guard visible != lastVisible else { return }
            lastVisible = visible
            print("[live-edit] window visible=\(visible) appActive=\(NSApp.isActive)")
        }

        private func point(of event: NSEvent) -> CGPoint {
            CGPoint(x: event.locationInWindow.x, y: (window?.frame.height ?? 0) - event.locationInWindow.y)
        }

        // MARK: Tree

        private func refresh() {
            guard Self.dirty else { return }
            Self.dirty = false
            var counter = 0
            roots = parse(Self.latest, prefix: "", depth: 0, clip: .infinite, counter: &counter)
            let all = allLayers()
            var places = Hasher()
            for layer in all {
                places.combine(layer.key)
                places.combine(layer.rect.minX)
                places.combine(layer.rect.minY)
                places.combine(layer.rect.width)
                places.combine(layer.rect.height)
            }
            let hash = places.finalize()
            if hash != placesHash { asksLeft = Self.asksPerChange }
            placesHash = hash
            LiveEditRegistry.live = Set(all.map(\.serial))
            // A tag that ran a moment ago may be missing only because this tree is early: the one asked for brings it.
            let settled = serialsAtTicks.count < Self.ticksKept ? 0 : serialsAtTicks[0]
            LiveEditRegistry.prune(live: LiveEditRegistry.live, upTo: settled)
            rebuildRows()
            if focusKey != nil { drawFocusOutlines() }
        }

        /// A `List`'s rows are laid out in views of their own, after the root's tree is collected, so that tree can hold a
        /// row's old place. Often nothing sends another one, and the outline stays where the row was. So after a tag has
        /// run, or a tree in which something moved, the root is asked for its tree again. Twice, a tick apart, as the first
        /// can still come before a slow layout; then not until the next such change.
        private func askForTree() {
            if LiveEditRegistry.next != serialsAtTicks.last ?? 0 { asksLeft = Self.asksPerChange }
            serialsAtTicks = (serialsAtTicks + [LiveEditRegistry.next]).suffix(Self.ticksKept)
            guard asksLeft > 0 else { return }
            asksLeft -= 1
            LiveEditTreeAsk.shared.again()
        }

        /// A proxy is followed by what its view contains: `[proxy, tree, proxy, tree…]`.
        private func parse(_ tree: _IdentifiedViewTree, prefix: String, depth: Int, clip: CGRect, counter: inout Int) -> [LiveEditLayer] {
            switch tree {
            case .empty: return []
            case .proxy(let proxy):
                return [layer(proxy, children: .empty, prefix: prefix, depth: depth, clip: clip, counter: &counter)]
            case .array(let items):
                var result: [LiveEditLayer] = []
                var index = 0
                while index < items.count {
                    if case .proxy(let proxy) = items[index] {
                        var children = _IdentifiedViewTree.empty
                        if index + 1 < items.count {
                            if case .proxy = items[index + 1] {
                            } else {
                                children = items[index + 1]
                                index += 1
                            }
                        }
                        result.append(layer(proxy, children: children, prefix: prefix, depth: depth, clip: clip, counter: &counter))
                    } else {
                        result += parse(items[index], prefix: prefix, depth: depth, clip: clip, counter: &counter)
                    }
                    index += 1
                }
                return result
            @unknown default: return []
            }
        }

        private func layer(
            _ proxy: _IdentifiedViewProxy, children: _IdentifiedViewTree, prefix: String, depth: Int, clip: CGRect, counter: inout Int
        ) -> LiveEditLayer {
            let (key, serial) = Self.split(proxy.identifier)
            let entry = manifest[key]
            let flags = Self.flags(serial: serial)
            counter += 1
            let path = "\(prefix)/\(counter)"
            // The tagger puts a second tag with the same key inside a chain's render effects. It holds the true rectangle.
            let isSplit = Self.firstProxy(of: children).map { Self.split($0.identifier).0 == key } ?? false
            let unmoved = proxy.boundingRect
            let nextClip = entry?.clips == true && !isSplit ? unmoved.intersection(clip) : clip
            let hidden = hiddenAncestor || flags.hidden
            let passesClicks = passesClicksAncestor || flags.passesClicks
            let outer = (hiddenAncestor, passesClicksAncestor)
            hiddenAncestor = hidden
            passesClicksAncestor = passesClicks
            var inner = parse(children, prefix: path, depth: depth + 1, clip: nextClip, counter: &counter)
            (hiddenAncestor, passesClicksAncestor) = outer
            var rect = unmoved
            if isSplit, let index = inner.firstIndex(where: { $0.key == key }) {
                let moved = inner.remove(at: index)
                rect = moved.rect
                inner.insert(contentsOf: moved.children, at: index)
            } else if inner.count == 1, abs(inner[0].rect.width - rect.width) < 1, abs(inner[0].rect.height - rect.height) < 1 {
                // A wrapper around one view of its own size: if that one moved, so did the wrapper.
                rect = inner[0].rect
            }
            let drawn = inner.filter { !$0.hidden }
            return LiveEditLayer(
                id: path, key: key, serial: serial, rect: rect, visible: rect.intersection(clip), entry: entry, children: inner,
                depth: depth, hidden: hidden, passesClicks: passesClicks,
                onlyShapes: entry?.decoration == true || (!drawn.isEmpty && drawn.allSatisfy(\.onlyShapes)),
                maySeeThrough: entry?.name == "Canvas" || (inner.isEmpty && flags.appKit)
                    || (drawn.count == 1 && drawn[0].maySeeThrough && abs(drawn[0].rect.width - rect.width) < 1
                        && abs(drawn[0].rect.height - rect.height) < 1))
        }

        private static func firstProxy(of tree: _IdentifiedViewTree) -> _IdentifiedViewProxy? {
            switch tree {
            case .proxy(let proxy): return proxy
            case .array(let items): return items.lazy.compactMap { firstProxy(of: $0) }.first
            default: return nil
            }
        }

        private static func flags(serial: Int) -> LiveEditRegistry.Flags {
            if let known = LiveEditRegistry.flagsBySerial[serial] { return known }
            guard let value = LiveEditRegistry.values[serial] else { return LiveEditRegistry.Flags() }
            let flags = LiveEditRegistry.flags(of: value)
            LiveEditRegistry.flagsBySerial[serial] = flags
            return flags
        }

        /// `__DesignTimeSelectionIdentifier(identifier: "Module/File.swift:12:9#33")` → the key and the serial.
        private static func split(_ identifier: AnyHashable) -> (String, Int) {
            let raw = Mirror(reflecting: identifier.base).children.first?.value as? String ?? String(describing: identifier.base)
            let parts = raw.split(separator: "#", omittingEmptySubsequences: false)
            return (String(parts.first ?? ""), parts.count > 1 ? Int(parts[1]) ?? 0 : 0)
        }

        private func rebuildRows() {
            var rows: [LiveEditRow] = []
            func add(_ layer: LiveEditLayer, _ indent: Int, parent: LiveEditLayer?) {
                if layer.hidden { return }
                let shows = !inModifierBody(layer) && Self.readsAsLayer(layer, parent: parent)
                if shows { rows.append(LiveEditRow(layer: layer, indent: indent)) }
                for child in layer.children { add(child, shows ? indent + 1 : indent, parent: layer) }
            }
            for root in roots { add(root, 0, parent: nil) }
            let newSignature = rows.map { "\($0.layer.id)\($0.layer.key)\($0.layer.rect)\($0.indent)" }.joined()
            if newSignature != signature {
                signature = newSignature
                self.rows = rows
                rowsVersion += 1
            }
            guard let selected else { return }
            let all = allLayers()
            // A reload can move a view's tag. The helper says where each tag will go before the reload starts, so this can't
            // lose a race with the redraw: until the new tag exists, the old one still does.
            let target = remap[selected.key]
            let wanted: String
            if let target, !target.isEmpty, all.contains(where: { $0.key == target && !$0.hidden }) {
                wanted = target
            } else {
                wanted = selected.key
            }
            if let target, target.isEmpty, !all.contains(where: { $0.key == selected.key && !$0.hidden }) {
                selectionNote = "The selected view is gone"
                select(nil)
                return
            }
            let same = find(selected.id).flatMap { $0.key == wanted && !$0.hidden ? $0 : nil }
                ?? all.first { $0.key == wanted && !$0.hidden && $0.rect == selected.rect }
                ?? all.first { $0.key == wanted && !$0.hidden }
            if let same {
                self.selected = same
                chain = ancestors(of: same)
                showOutline(same)
            } else if let ancestor = chain.reversed().lazy.compactMap({ old in
                all.first { $0.key == old.key && !$0.hidden && $0.rect == old.rect }
            }).first {
                // The view went away, as a hover card does: its nearest ancestor stays selected.
                self.selected = ancestor
                chain = ancestors(of: ancestor)
                showOutline(ancestor)
            } else {
                select(nil)
            }
        }

        /// Compact rows: a reference to a property or parameter, and a stack that only repeats its parent's rectangle, are hidden.
        private static func readsAsLayer(_ layer: LiveEditLayer, parent: LiveEditLayer?) -> Bool {
            let name = layer.name
            guard let first = name.first else { return true }
            if first.isLowercase, !name.contains("(") {
                let generic = ["content", "view", "root", "base", "modifier", "label", "configuration.label", "lines", "trailing", "body"]
                let onlyChild = layer.children.count == 1 ? layer.children.first : nil
                let repeats = onlyChild.map {
                    abs($0.rect.width - layer.rect.width) < 1 && abs($0.rect.height - layer.rect.height) < 1
                } ?? false
                return !(generic.contains(name) || repeats)
            }
            if ["HStack", "VStack", "ZStack", "Group", "ForEach", "LazyVStack", "LazyHStack"].contains(name), let parent,
                abs(parent.rect.width - layer.rect.width) < 1, abs(parent.rect.height - layer.rect.height) < 1
            {
                return false
            }
            return true
        }

        private func allLayers() -> [LiveEditLayer] {
            var result: [LiveEditLayer] = []
            func walk(_ layer: LiveEditLayer) {
                result.append(layer)
                layer.children.forEach(walk)
            }
            roots.forEach(walk)
            return result
        }

        /// The layers in paint order with what `copies(of:)` asks of each, by index: its parent's index (-1 for a root),
        /// one past its last descendant (so `j` is inside `i` when `i < j < end[i]`), its visible rect, and whether it
        /// draws nothing (`drawsNothing`).
        private struct LiveEditPaintOrder {
            var layers: [LiveEditLayer] = []
            var parent: [Int] = []
            var end: [Int] = []
            var visible: [CGRect] = []
            var nothing: [Bool] = []
        }

        private func paintOrder() -> LiveEditPaintOrder {
            var o = LiveEditPaintOrder()
            @discardableResult func walk(_ layer: LiveEditLayer, _ up: Int) -> Bool {
                let i = o.layers.count
                o.layers.append(layer)
                o.parent.append(up)
                o.end.append(i + 1)
                o.visible.append(layer.visible)
                o.nothing.append(false)
                var all = true
                for child in layer.children where !walk(child, i) { all = false }
                o.end[i] = o.layers.count
                o.nothing[i] = layer.hidden || (!layer.children.isEmpty && all)
                return o.nothing[i]
            }
            for root in roots { walk(root, -1) }
            return o
        }

        private func find(_ id: String) -> LiveEditLayer? { allLayers().first { $0.id == id } }

        private func ancestors(of layer: LiveEditLayer) -> [LiveEditLayer] {
            var chain: [LiveEditLayer] = []
            func walk(_ node: LiveEditLayer, _ path: [LiveEditLayer]) -> Bool {
                if node.id == layer.id {
                    chain = path
                    return true
                }
                return node.children.contains { walk($0, path + [node]) }
            }
            _ = roots.contains { walk($0, []) }
            return chain
        }

        // MARK: The pick

        /// The pick. Hidden views and views clicks pass through are out, with everything inside them. In a ZStack the last
        /// child with something at the point hides the ones before it. Structure and shapes aside, the innermost views at the
        /// point compete and the smallest wins; among the views of its own size around it, the deepest that holds more than a
        /// view of its size wins, or else the outermost, never a reference that only passes content along. A view that only
        /// draws shapes wins only where it is smaller than that.
        private func hit(at point: CGPoint) -> LiveEditLayer? {
            var candidates: [LiveEditLayer] = []
            func collect(_ layer: LiveEditLayer, into list: inout [LiveEditLayer]) {
                if layer.hidden || layer.passesClicks { return }
                if layer.visible.contains(point) { list.append(layer) }
                if layer.isStackOfLayers {
                    for child in layer.children.reversed() {
                        var found: [LiveEditLayer] = []
                        collect(child, into: &found)
                        list += found
                        if found.contains(where: { !$0.onlyShapes && !$0.isStructure && !$0.maySeeThrough }) { break }
                    }
                } else {
                    for child in layer.children { collect(child, into: &list) }
                }
            }
            for root in roots { collect(root, into: &candidates) }
            func best(_ list: [LiveEditLayer]) -> LiveEditLayer? {
                list.min { a, b in
                    if abs(a.area - b.area) > 1 { return a.area < b.area }
                    return a.depth > b.depth
                }
            }
            let content = candidates.filter { !$0.onlyShapes && !$0.isStructure }
            let innermost = content.filter { layer in !content.contains { layer.isAncestor(of: $0) } }
            var picked: LiveEditLayer?
            if let smallest = best(innermost) {
                let around = content.filter {
                    ($0.id == smallest.id || $0.isAncestor(of: smallest)) && abs($0.area - smallest.area) <= 1
                }.sorted { $0.depth > $1.depth }
                let named = around.filter { !$0.isReference }
                picked = named.first { !$0.isWrapper } ?? named.last ?? smallest
            }
            let shapes = candidates.filter(\.onlyShapes)
            if let shape = best(shapes), shape.area < (picked?.area ?? .infinity) - 1 { picked = shape }
            return picked ?? best(candidates)
        }

        static let textNames: Set<String> = ["Text", "Label"]
        static let controlNames: Set<String> = [
            "Button", "Toggle", "Picker", "TextField", "SecureField", "Slider", "Stepper", "Menu", "Link", "DatePicker",
            "ColorPicker", "TextEditor",
        ]
        /// SwiftUI's own views: crossing into one is not a use of an app component.
        static let swiftUINames: Set<String> = [
            "HStack", "VStack", "ZStack", "LazyVStack", "LazyHStack", "LazyVGrid", "LazyHGrid", "Grid", "GridRow", "Group",
            "ForEach", "ScrollView", "ScrollViewReader", "GeometryReader", "ViewThatFits", "TimelineView", "AnyView", "EmptyView",
            "Spacer", "Divider", "List", "Section", "Form", "Color", "Image", "Text", "Label", "Circle", "Capsule", "Rectangle",
            "RoundedRectangle", "Ellipse", "Canvas", "Path", "NavigationStack", "TabView", "ProgressView", "Gauge", "ControlGroup",
            "LabeledContent",
        ]
        static let passAlong: Set<String> = [
            "content", "view", "root", "base", "modifier", "label", "configuration.label", "configuration.content", "lines",
            "trailing", "body", "self",
        ]

        private static func inComponent(_ layer: LiveEditLayer) -> Bool {
            componentFiles[fileKey(layer.key)] != nil
        }

        /// `Module/File.swift` of a tag key `Module/File.swift:L:C`.
        static func fileKey(_ key: String) -> String {
            let parts = key.split(separator: ":")
            return parts.count >= 3 ? parts.dropLast(2).joined(separator: ":") : key
        }
        private static func isControl(_ layer: LiveEditLayer) -> Bool { controlNames.contains(layer.name) }
        /// The type a tag's code sits in: its manifest's `enclosing` without the member ("InboxActivityRow.body" gives
        /// "InboxActivityRow"). Empty when the manifest has none.
        static func ownType(_ enclosing: String?) -> String {
            guard let enclosing, let dot = enclosing.lastIndex(of: ".") else { return "" }
            return String(enclosing[..<dot])
        }

        /// Slice 9 step 5 (#37 Q4): a layer under a component's call is the component's own code when it sits in another file, or
        /// in the same file but another type, as a row declared next to the screen that uses it.
        static func isInsideDefinition(_ layer: LiveEditLayer, of use: LiveEditLayer) -> Bool {
            if layer.file != use.file { return true }
            let own = ownType(layer.entry?.enclosing), caller = ownType(use.entry?.enclosing)
            return !own.isEmpty && !caller.isEmpty && own != caller
        }

        private static func isComponentUse(_ layer: LiveEditLayer) -> Bool {
            let name = layer.name
            guard let first = name.first, !passAlong.contains(name), !layer.isStructure else { return false }
            if first.isUppercase { return !swiftUINames.contains(name) && !name.contains("(") }
            return first.isLowercase && !name.contains(" ")
        }

        /// The rule on top of the pick (spec 5.2). Text and controls keep their pick; a decoration inside a component gives
        /// way to the nearest control, or else to the component as used here: the nearest use of a component from another file.
        private func componentPick(_ first: LiveEditLayer?, at point: CGPoint) -> (LiveEditLayer?, String) {
            guard let first else { return (nil, "nothing") }
            if Self.textNames.contains(first.name) { return (first, "text keeps") }
            if !Self.inComponent(first) { return (first, "screen code keeps") }
            let up = ancestors(of: first).filter { !inModifierBody($0) }
            // Same size within 2 pt on every edge: a hover veil is often inset by a point inside its button.
            func sameSize(_ a: CGRect, _ b: CGRect) -> Bool {
                abs(a.minX - b.minX) <= 2 && abs(a.minY - b.minY) <= 2 && abs(a.maxX - b.maxX) <= 2 && abs(a.maxY - b.maxY) <= 2
            }
            var same: [LiveEditLayer] = []
            for layer in up.reversed() {
                guard sameSize(layer.visible, first.visible) else { break }
                same.append(layer)
            }
            var below: [LiveEditLayer] = []
            func down(_ layer: LiveEditLayer) {
                for child in layer.children
                where !child.hidden && !child.passesClicks && child.visible.contains(point) && sameSize(child.visible, first.visible) {
                    if inModifierBody(child) {
                        down(child)
                        continue
                    }
                    below.append(child)
                    down(child)
                }
            }
            down(first)
            // Outermost first: a toggle's style draws a Button inside the Toggle, and the Toggle is the control.
            let group = same.reversed() + [first] + below
            if let control = group.first(where: Self.isControl) {
                return (control, control.id == first.id ? "control keeps" : "control of its size")
            }
            if first.onlyShapes, let holder = up.last(where: { !$0.onlyShapes && !$0.isStructure }), first.area < holder.area * 0.75 {
                return (first, "drawn mark keeps")
            }
            var belowFile = first.file
            for (index, layer) in up.enumerated().reversed() {
                if Self.isControl(layer) { return (layer, "nearest control") }
                if Self.passAlong.contains(layer.name) || layer.isStructure { continue }
                // A helper that only wraps content passed into it sits below more of the pick's own file.
                if layer.file != belowFile, up[..<index].contains(where: { $0.file == belowFile }) { continue }
                if layer.file != belowFile {
                    if Self.isComponentUse(layer) {
                        // On the container's own area, the component; on an item clearly smaller than it, the item.
                        if first.area < layer.area * 0.5 {
                            let item = ([first] + same).last(where: { Self.isComponentUse($0) && $0.file == first.file }) ?? first
                            return (item, "item inside the component")
                        }
                        return (layer, "component as used here")
                    }
                    belowFile = layer.file
                }
            }
            return (first, "no call site")
        }

        private func click(at point: CGPoint) {
            refresh()
            clickNumber += 1
            let (inner, picked, reason, lifted) = pick(at: point)
            pickReason = reason
            selectionNote = ""
            select(picked)
            // When the rule climbed, ↓ walks back down toward the view under the click.
            if let picked, let inner, picked.isAncestor(of: inner) {
                let path = ancestors(of: inner).filter {
                    picked.isAncestor(of: $0) && !Self.passAlong.contains($0.name) && !$0.isStructure && !inModifierBody($0)
                }
                walked = [inner] + path.reversed()
            }
            selecting = true
            print("[live-edit] pick \(clickNumber) \(picked?.key ?? "none") (\(reason))"
                + (lifted.map { ", from the modifier body \($0.key)" } ?? ""))
        }

        private func select(_ layer: LiveEditLayer?) {
            if layer?.id != selected?.id { clearFocus("selection") }
            selected = layer
            chain = layer.map(ancestors(of:)) ?? []
            walked = []
            definitionCaller = nil
            showOutline(layer)
        }

        private func walkUp() {
            // Slice 9 step 5 (#37 Q4): ⌥↑ right after ⌥↓ went inside a definition goes back to the call it came from.
            if let caller = definitionCaller, let selected {
                let trail = walked + [selected]
                select(caller)
                walked = trail
                return
            }
            guard let selected,
                let parent = chain.last(where: { !Self.passAlong.contains($0.name) && !$0.isStructure && !inModifierBody($0) })
                    ?? chain.last(where: { !inModifierBody($0) }) ?? chain.last
            else { return }
            let trail = walked + [selected]
            select(parent)
            walked = trail
        }

        private func walkDown() {
            guard let previous = walked.popLast() else {
                enterDefinition()
                return
            }
            let trail = walked
            select(previous)
            walked = trail
        }

        /// Plan 6 step 7 (H5): ⌥↓ on a component as used here, with no walk to go back down, goes inside: to the outermost
        /// layer of the component's own code under the call. ⌥↑ comes back to the call.
        private func enterDefinition() {
            guard let selected, Self.isComponentUse(selected) else { return }
            var queue = selected.children.filter { !$0.hidden }
            while !queue.isEmpty {
                let layer = queue.removeFirst()
                if Self.isInsideDefinition(layer, of: selected), !Self.passAlong.contains(layer.name), !layer.isStructure,
                    !inModifierBody(layer)
                {
                    select(layer)
                    definitionCaller = selected
                    print("[live-edit] walk into the definition \(layer.key)")
                    return
                }
                queue.append(contentsOf: layer.children.filter { !$0.hidden })
            }
        }

        /// ⌥↑ and ⌥↓ walk while selecting; ↑ and ↓ alone too, right after an ⌥-click (spec 5.3).
        private func key(_ code: UInt16, flags: NSEvent.ModifierFlags) -> Bool {
            guard code == 126 || code == 125, selecting || flags.contains(.option), selected != nil else { return false }
            if code == 126 { walkUp() } else { walkDown() }
            return true
        }

        private var callSite: LiveEditLayer? {
            guard let selected else { return nil }
            return chain.last { $0.file != selected.file && ($0.name.first?.isUppercase ?? false) }
        }

        private func showOutline(_ layer: LiveEditLayer?) {
            guard let window, let outline else { return }
            guard let layer, window.isVisible else {
                outline.orderOut(nil)
                return
            }
            let rect = layer.visible.isNull ? layer.rect : layer.visible
            let frame = CGRect(x: window.frame.minX + rect.minX, y: window.frame.maxY - rect.maxY, width: rect.width, height: rect.height)
                .insetBy(dx: -2, dy: -2)
            outline.setFrame(frame, display: true)
            if outline.parent == nil { window.addChildWindow(outline, ordered: .above) }
            outline.orderFront(nil)
        }

        // MARK: Values (read only in slice 1)

        /// The selected view's modifiers and base, outermost first, as the registry kept them when its body ran.
        private func values(of layer: LiveEditLayer) -> [String] {
            guard let value = LiveEditRegistry.values[layer.serial] else { return [] }
            var lines: [String] = []
            var current: Any = value
            for _ in 0..<40 {
                current = liveEditUnwrap(current)
                let mirror = Mirror(reflecting: current)
                if liveEditTypeName(type(of: current)).hasPrefix("ModifiedContent<"),
                    let content = mirror.children.first(where: { $0.label == "content" })?.value,
                    let modifier = mirror.children.first(where: { $0.label == "modifier" })?.value
                {
                    // The environment tap (plan 7 step 3) is Swift Live Edit's own, not the app's.
                    if !(modifier is LiveEditEnvTap) { lines.append(Self.short(modifier)) }
                    current = content
                    continue
                }
                lines.append(Self.short(current))
                break
            }
            return lines
        }

        private static func short(_ value: Any) -> String {
            let name = String(describing: type(of: value)).split(separator: "<").first.map(String.init) ?? ""
            return "\(name) \(compact(value, depth: 0))".prefix(220).description
        }

        private static func compact(_ value: Any, depth: Int) -> String {
            let mirror = Mirror(reflecting: value)
            if mirror.children.isEmpty || depth > 3 {
                let text = String(describing: value)
                return text.count > 60 ? String(text.prefix(60)) + "…" : text
            }
            if type(of: value) is AnyClass, value is NSObject { return String(describing: type(of: value)) }
            let parts = mirror.children.prefix(6).map { child -> String in
                let inner = compact(child.value, depth: depth + 1)
                if let label = child.label { return "\(label): \(inner)" }
                return inner
            }
            return "(" + parts.joined(separator: ", ") + ")"
        }

        private func shownText(of layer: LiveEditLayer) -> String? {
            guard layer.name == "Text", let base = values(of: layer).last else { return nil }
            return Self.textPreview(base)
        }

        /// A Text's words from its reflected value (`short`'s line), quoted and cut at 40 characters. Slice 7 step 12: a
        /// literal is a localized key, which reflects as `key: (key: <words>, hasFormatting: …)`; the words are the inner
        /// key's, up to `, hasFormatting:`.
        static func textPreview(_ base: String) -> String? {
            for marker in ["verbatim: ", "key: "] {
                guard let range = base.range(of: marker) else { continue }
                var rest = base[range.upperBound...]
                while rest.hasPrefix("("), let inner = rest.range(of: marker) { rest = rest[inner.upperBound...] }
                let end = [", hasFormatting:", ")"].compactMap { rest.range(of: $0)?.lowerBound }.min() ?? rest.endIndex
                return "\"\(rest[..<end].prefix(40))\""
            }
            return nil
        }

        // MARK: Answers to the helper

        func answer(_ words: [String], _ args: [String: Any]) -> [String: Any] {
            refresh()
            switch words.first ?? "state" {
            case "state": break
            case "layers":
                return [
                    "ok": true, "rowsVersion": rowsVersion,
                    "rows": rows.map { row -> [String: Any] in
                        ["id": row.layer.id, "key": row.layer.key, "name": row.layer.name, "indent": row.indent]
                    },
                ]
            case "up": walkUp()
            case "down": walkDown()
            case "row":
                guard let id = args["id"] as? String, let layer = find(id) else { return ["ok": false, "error": "no such row"] }
                select(layer)
            case "selectkey":
                guard let key = args["key"] as? String, let layer = allLayers().first(where: { $0.key == key && !$0.hidden })
                else { return ["ok": false, "error": "no such key"] }
                select(layer)
            case "remap":
                remap = args["map"] as? [String: String] ?? [:]
                Self.dirty = true
            case "pickat":
                // The ⌥-click's own hit and component rule at a window point, read only.
                refresh()
                guard let x = (args["x"] as? NSNumber)?.doubleValue, let y = (args["y"] as? NSNumber)?.doubleValue, x >= 0, y >= 0
                else {
                    let f = window?.frame ?? .zero
                    return ["ok": true, "bounds": [0, 0, Double(f.width), Double(f.height)]]
                }
                let point = CGPoint(x: x, y: y)
                let (inner, picked, reason, lifted) = pick(at: point)
                return [
                    "ok": true, "inner": inner?.key ?? NSNull(), "picked": picked?.key ?? NSNull(), "reason": reason,
                    "modifierHit": lifted?.key ?? NSNull(),
                ]
            case "tab":
                if let name = args["name"] as? String { selectTab(name) }
            case "show":
                opener?()
            case "screen":
                return screen()
            case "outline":
                // Plan 5 step 18: the page's field took focus (a key) or lost it (none). The selection outline stays as it is.
                guard let key = args["key"] as? String, !key.isEmpty else {
                    clearFocus("blur")
                    return ["ok": true, "outlined": 0]
                }
                guard key == selected?.key else { return ["ok": false, "error": "not the selection"] }
                focusKey = key
                focusReload = (LiveEditReload.shared.generation, LiveEditReload.shared.resets)
                return ["ok": true, "outlined": drawFocusOutlines(), "key": key]
            case "frames":
                // Plan 5 step 18's cost check: the window's display-link frames between `start` and `stop`, and how many
                // were dropped (a gap of more than one frame), so focus on and off can be compared under the same load.
                return frames.answer(args["action"] as? String ?? "stop", window: window)
            case "env":
                // Plan 7 step 3 (#6): the selection's environment value of one key (or every key), the value at each tag
                // up its chain, and the nearest tag where it changes, or "default". Read only.
                guard let selected else { return ["ok": false, "error": "no selection"] }
                let tags = ([selected] + chain.reversed()).map {
                    LiveEditEnv.Tag(key: $0.key, name: $0.name, serial: $0.serial, value: LiveEditRegistry.values[$0.serial])
                }
                let key = words.count > 1 ? words[1] : args["key"] as? String
                return LiveEditEnv.answer(key: key, chain: tags)
            case "envtaps":
                // Plan 7 step 3's first `frames` reading (rule 45): the taps on or off. Rebuilds the root so every tag
                // runs again with the new setting.
                guard LiveEditEnvStore.built else { return ["ok": false, "error": "built without the taps", "built": false] }
                if let action = args["action"] as? String ?? (words.count > 1 ? words[1] : nil), action == "on" || action == "off" {
                    let on = action == "on"
                    if on != LiveEditEnvStore.tapsOn {
                        LiveEditEnvStore.tapsOn = on
                        LiveEditEnvStore.clear()
                        _ = LiveEditReload.shared.resetRoot()
                    }
                }
                return ["ok": true, "built": true, "tapsOn": LiveEditEnvStore.tapsOn, "tapped": LiveEditEnvStore.count,
                        "tags": LiveEditRegistry.live.count]
            case "copies":
                // Plan 5 step 16 (spec 5.4 "M: on screen"): the drawn copies of one tag key, for the scope line.
                guard let key = args["key"] as? String else { return ["ok": false, "error": "no key"] }
                return copies(of: key)
            case "shot":
                guard let path = args["path"] as? String else { return ["ok": false, "error": "no path"] }
                return shot(to: path)
            default:
                return ["ok": false, "error": "unknown insp command"]
            }
            return state()
        }

        // MARK: Copies of one key (plan 5 step 16)

        /// Every copy of `key` in the window: hidden ones (opacity 0, `.hidden()`) dropped and counted, clipped ones (nothing
        /// left inside their clipping ancestors or the window) left out and counted, and the rest drawn: covered when a later,
        /// non-shape layer holds the centre of what shows of the copy, or else on screen. The component's own layers never
        /// cover the copy: a later layer from the copy's file inside the same use of its component (its border, a badge). At
        /// most 200 rectangles of each go back (H8).
        private func copies(of key: String) -> [String: Any] {
            // One walk, and then indices only: while a field has focus this runs on every tick the list scrolls, and
            // rebuilding each ancestor's id string per copy cost 24-38 ms a time on Maccy's 2,175 layers (step 18).
            let tree = paintOrder()  // paint order: a parent before its children, a ZStack's later children on top
            let order = tree.layers
            var files: [String: String] = [:]
            func fileOf(_ i: Int) -> String {
                let k = order[i].key
                if let f = files[k] { return f }
                let f = Self.fileKey(k)
                files[k] = f
                return f
            }
            let file = Self.fileKey(key)
            let bounds = CGRect(origin: .zero, size: window?.frame.size ?? .zero)
            var hidden = 0, clipped = 0
            var shown: [[Double]] = [], covered: [[Double]] = []
            for index in order.indices where order[index].key == key {
                var inside = false  // a copy inside a copy of itself is one copy
                var use = -1  // the use of the component the copy belongs to: the nearest ancestor from another file
                var up = tree.parent[index]
                while up >= 0 {
                    if order[up].key == key { inside = true; break }
                    if use < 0, fileOf(up) != file { use = up }
                    up = tree.parent[up]
                }
                if inside { continue }
                if tree.nothing[index] { hidden += 1; continue }
                let seen = bounds.isEmpty ? tree.visible[index] : tree.visible[index].intersection(bounds)
                if seen.isNull || seen.width < 0.5 || seen.height < 0.5 { clipped += 1; continue }
                let centre = CGPoint(x: seen.midX, y: seen.midY)
                func covers(_ j: Int) -> Bool {
                    let other = order[j]
                    guard !tree.nothing[j], !other.onlyShapes, !Self.onlyLines(other), !other.isStructure,
                        !other.maySeeThrough, j >= tree.end[index]  // not inside the copy itself
                    else { return false }
                    return !(fileOf(j) == file && (use < 0 || (j > use && j < tree.end[use])))
                }
                var later: [CGRect] = []
                for j in (index + 1)..<order.count where tree.visible[j].intersects(seen) && covers(j) {
                    later.append(tree.visible[j])
                }
                let over = later.contains { $0.contains(centre) }
                // Step 18: a copy partly under a later layer that spans its width (a footer bar) is outlined only where it
                // shows, so the outline never runs over the bar.
                var drawn = seen
                for o in later where o.minX <= drawn.minX + 0.5 && o.maxX >= drawn.maxX - 0.5 {
                    if o.minY > drawn.minY, o.minY < drawn.maxY, o.maxY >= drawn.maxY {
                        drawn.size.height = o.minY - drawn.minY
                    } else if o.maxY < drawn.maxY, o.maxY > drawn.minY, o.minY <= drawn.minY {
                        drawn = CGRect(x: drawn.minX, y: o.maxY, width: drawn.width, height: drawn.maxY - o.maxY)
                    }
                }
                let rect = [drawn.minX, drawn.minY, drawn.width, drawn.height].map(Double.init)
                if over { covered.append(rect) } else { shown.append(rect) }
            }
            return [
                "ok": true, "key": key, "m": shown.count, "k": covered.count, "hidden": hidden, "clipped": clipped,
                "rects": Array(shown.prefix(200)), "coveredRects": Array(covered.prefix(200)),
                "windowVisible": window?.isVisible ?? false, "generation": LiveEditReload.shared.generation,
            ]
        }

        // MARK: Focus outlines (plan 5 step 18)

        /// Outlines the drawn, uncovered copies of `focusKey`, the same ones `copies(of:)` counts as M (at most 200, H8).
        /// Covered, hidden and clipped copies get none. Returns how many it drew.
        @discardableResult private func drawFocusOutlines() -> Int {
            guard let key = focusKey, let window, let focusWindow else { return 0 }
            guard window.isVisible else {
                focusWindow.orderOut(nil)
                return 0
            }
            let start = Date()
            let rects = ((copies(of: key)["rects"] as? [[Double]]) ?? []).prefix(200).compactMap { r -> CGRect? in
                r.count == 4 ? CGRect(x: r[0], y: r[1], width: r[2], height: r[3]) : nil
            }
            let measured = Date()
            // Each step only when it changes anything: while the list scrolls this runs on every 0.25 s tick, and a
            // window reorder or a whole-window repaint each time costs the app frames (step 18's Maccy check).
            if focusWindow.frame != window.frame { focusWindow.setFrame(window.frame, display: false) }
            focusFrame = window.frame
            let changed = focusWindow.show(Array(rects))
            if focusWindow.parent == nil || !focusWindow.isVisible {
                if focusWindow.parent == nil { window.addChildWindow(focusWindow, ordered: .above) }
                focusWindow.orderFront(nil)
                outline?.orderFront(nil)  // the selection's own outline stays on top, unchanged
            }
            let ms = Date().timeIntervalSince(start) * 1000
            if changed || rects.count != focusDrawn {
                let copiesMs = measured.timeIntervalSince(start) * 1000
                print("[live-edit] focus outlines \(rects.count) ms=\(String(format: "%.1f", ms))"
                    + " copies=\(String(format: "%.1f", copiesMs)) window=\(String(format: "%.1f", ms - copiesMs))")
            }
            focusDrawn = rects.count
            return rects.count
        }

        private var focusDrawn = 0
        private let frames = LiveEditFrameCounter()

        private func clearFocus(_ why: String) {
            guard focusKey != nil else { return }
            focusKey = nil
            focusDrawn = 0
            focusFrame = .null
            focusWindow?.show([])
            focusWindow?.orderOut(nil)
            print("[live-edit] focus outlines cleared (\(why))")
        }

        /// On the 0.25 s timer: a reload (an injection or a reset) clears the outlines; the window moving or resizing
        /// redraws them; the window hidden hides them.
        private func keepFocusOutlines() {
            guard focusKey != nil, let window else { return }
            if (LiveEditReload.shared.generation, LiveEditReload.shared.resets) != focusReload {
                clearFocus("reload")
                return
            }
            if !window.isVisible {
                focusWindow?.orderOut(nil)
                focusFrame = .null
            } else if window.frame != focusFrame {
                drawFocusOutlines()
            }
        }

        /// Hidden, or hidden inside its own body: every view it draws is hidden (`.hidden()` on the body's root, step 16's
        /// ScheduleTimesMeasure), though the tag at its call isn't.
        private static func drawsNothing(_ layer: LiveEditLayer) -> Bool {
            layer.hidden || (!layer.children.isEmpty && layer.children.allSatisfy(drawsNothing))
        }

        /// A stroke draws a line, not a surface: `shape.strokeBorder(…)` over a whole bar covers nothing inside it (step 16's
        /// FloatingGlass border, whose root is a `shape` variable the tagger can't know as a shape).
        private static func onlyLines(_ layer: LiveEditLayer) -> Bool {
            layer.entry?.modifiers.contains { $0.hasPrefix(".stroke") } ?? false
        }

        // MARK: Before and after images (plan 2 step 9)

        /// The screen on view: the window's title, the tab, and the source files of the tags drawn on it.
        private func screen() -> [String: Any] {
            var files: Set<String> = []
            for layer in allLayers() where !layer.hidden && layer.visible.width > 0 && layer.visible.height > 0 {
                if let path = layer.entry?.path { files.insert(path) }
            }
            return [
                "ok": true, "title": window?.title ?? "", "tab": readTab(), "visible": window?.isVisible ?? false,
                "files": files.sorted(),
            ]
        }

        /// The app's own window drawn to a PNG by the app itself, so no Screen Recording grant is needed.
        private func shot(to path: String) -> [String: Any] {
            guard let view = window?.contentView, window?.isVisible == true else { return ["ok": false, "error": "no window on view"] }
            let start = Date()
            guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else {
                return ["ok": false, "error": "no bitmap for the window"]
            }
            view.cacheDisplay(in: view.bounds, to: rep)
            guard let png = rep.representation(using: .png, properties: [:]) else { return ["ok": false, "error": "no PNG"] }
            do {
                try png.write(to: URL(fileURLWithPath: path), options: .atomic)
            } catch {
                return ["ok": false, "error": error.localizedDescription]
            }
            return [
                "ok": true, "path": path, "ms": Date().timeIntervalSince(start) * 1000,
                "width": rep.pixelsWide, "height": rep.pixelsHigh, "bytes": png.count,
                "scale": Double(window?.backingScaleFactor ?? 1), "points": [view.bounds.width, view.bounds.height].map(Double.init),
            ]
        }

        private func state() -> [String: Any] {
            var out: [String: Any] = [
                "ok": true, "n": clickNumber, "selecting": selecting, "reason": pickReason, "note": selectionNote,
                "rowsVersion": rowsVersion, "generation": LiveEditReload.shared.generation, "tab": readTab(),
                "appActive": NSApp.isActive, "windowVisible": window?.isVisible ?? false, "walked": walked.count,
                "tags": LiveEditRegistry.live.count, "outlined": focusDrawn,
            ]
            if !otherWindowNote.isEmpty { out["otherWindow"] = otherWindowNote }
            if let window { out["window"] = window.windowNumber }
            if let size = window?.contentView?.bounds.size { out["windowSize"] = [size.width, size.height].map(Double.init) }
            if let selected {
                var json = layerJSON(selected)
                json["values"] = values(of: selected)
                out["selected"] = json
                out["chain"] = chain.map(layerJSON)
                out["children"] = selected.children.filter { !$0.hidden }.map(layerJSON)
                out["usedAt"] = callSite.map(layerJSON) ?? NSNull()
            }
            return out
        }

        private func layerJSON(_ layer: LiveEditLayer) -> [String: Any] {
            var json: [String: Any] = [
                "id": layer.id, "key": layer.key, "name": layer.name, "depth": layer.depth,
                "rect": [layer.rect.minX, layer.rect.minY, layer.rect.width, layer.rect.height].map(Double.init),
                "hidden": layer.hidden,
            ]
            // Plan 8 step 15: what shows of it inside its clipping ancestors and the window's content, for the In the app tile.
            let content = window?.contentView?.bounds ?? .infinite
            let seen = layer.visible.intersection(content)
            json["visible"] = seen.isNull || seen.width < 0.5 || seen.height < 0.5
                ? NSNull() : [seen.minX, seen.minY, seen.width, seen.height].map(Double.init)
            if let entry = layer.entry {
                json["path"] = entry.path
                json["line"] = entry.line
                json["column"] = entry.column
                json["excerpt"] = entry.excerpt
                json["modifiers"] = entry.modifiers
            }
            if let text = shownText(of: layer) { json["text"] = text }
            return json
        }
    }

    // MARK: - Diagnostic: who hides the attached window (plan step 9, the hold)

    /// Prints the call stack when the attached window is ordered out, so a close the hold should have stopped can be traced.
    enum LiveEditOrderOutTrace {
        nonisolated(unsafe) static weak var watched: NSWindow?
        nonisolated(unsafe) static var installed = false

        @MainActor static func install(for window: NSWindow) {
            watched = window
            guard !installed, let original = class_getInstanceMethod(NSWindow.self, #selector(NSWindow.orderOut(_:))),
                let replacement = class_getInstanceMethod(NSWindow.self, #selector(NSWindow.liveEditOrderOut(_:)))
            else { return }
            method_exchangeImplementations(original, replacement)
            installed = true
        }
    }

    // MARK: - The selection's outline in the real window

    extension NSWindow {
        @objc func liveEditOrderOut(_ sender: Any?) {
            if self === LiveEditOrderOutTrace.watched {
                let stack = Thread.callStackSymbols.prefix(14).map { "    " + $0 }.joined(separator: "\n")
                print("[live-edit] window orderOut from:\n\(stack)")
            }
            liveEditOrderOut(sender)  // the original, after the exchange
        }
    }

    private final class LiveEditOutlineWindow: NSPanel {
        init() {
            super.init(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
            isOpaque = false
            backgroundColor = .clear
            hasShadow = false
            ignoresMouseEvents = true
            level = .statusBar
            collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
            animationBehavior = .none
            contentView = LiveEditOutlineView()
        }
        override var canBecomeKey: Bool { false }
        override var canBecomeMain: Bool { false }
    }

    /// Plan 5 step 18: one window the size of the app's, drawing every focus outline, so 200 copies cost one window.
    private final class LiveEditFocusWindow: NSPanel {
        init() {
            super.init(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
            isOpaque = false
            backgroundColor = .clear
            hasShadow = false
            ignoresMouseEvents = true
            level = .statusBar
            collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]
            animationBehavior = .none
            contentView = LiveEditFocusView()
        }
        override var canBecomeKey: Bool { false }
        override var canBecomeMain: Bool { false }

        /// Rectangles in window points, origin at the window's top-left, title bar included (as the tags measure them).
        /// Repaints only where an outline appeared or went away; returns whether anything did.
        @discardableResult func show(_ rects: [CGRect]) -> Bool {
            guard let view = contentView as? LiveEditFocusView, rects != view.rects else { return false }
            let old = Set(view.rects.map(Box.init)), new = Set(rects.map(Box.init))
            view.rects = rects
            for box in old.symmetricDifference(new) {
                view.setNeedsDisplay(box.rect.insetBy(dx: -3, dy: -3))  // the stroke sits 1 pt outside, 1.5 pt wide
            }
            return true
        }

        private struct Box: Hashable {
            let rect: CGRect
            static func == (a: Box, b: Box) -> Bool { a.rect == b.rect }
            func hash(into h: inout Hasher) {
                h.combine(rect.origin.x); h.combine(rect.origin.y); h.combine(rect.width); h.combine(rect.height)
            }
        }
    }

    private final class LiveEditFocusView: NSView {
        var rects: [CGRect] = []
        override var isFlipped: Bool { true }
        override func draw(_ dirtyRect: NSRect) {
            // Thinner and dashed, in the selection's colour, so the selection's own outline still reads as the selection.
            NSColor.systemPink.withAlphaComponent(0.85).setStroke()
            for rect in rects where rect.intersects(dirtyRect) {
                let path = NSBezierPath(rect: rect.insetBy(dx: -1, dy: -1))
                path.lineWidth = 1.5
                path.setLineDash([4, 3], count: 2, phase: 0)
                path.stroke()
            }
        }
    }

    /// Plan 5 step 18: counts the window's frames from its display link (macOS 14+), and the dropped ones: each gap longer
    /// than one frame drops `round(gap / frame) - 1`. Dev measurement only; nothing runs until `start`.
    @MainActor private final class LiveEditFrameCounter: NSObject {
        private var link: AnyObject?
        private var last: CFTimeInterval = 0
        private var began: CFTimeInterval = 0
        private var count = 0
        private var dropped = 0
        private var gaps: [Double] = []
        private var frame: Double = 0

        func answer(_ action: String, window: NSWindow?) -> [String: Any] {
            guard #available(macOS 14, *) else { return ["ok": false, "error": "needs macOS 14"] }
            if action == "start" {
                (link as? CADisplayLink)?.invalidate()
                guard let view = window?.contentView else { return ["ok": false, "error": "no window"] }
                count = 0; dropped = 0; gaps = []; last = 0; frame = 0
                began = CACurrentMediaTime()
                let l = view.displayLink(target: self, selector: #selector(tick(_:)))
                l.add(to: .main, forMode: .common)
                link = l
                return ["ok": true, "started": true]
            }
            (link as? CADisplayLink)?.invalidate()
            link = nil
            let seconds = max(CACurrentMediaTime() - began, 0.001)
            let sorted = gaps.sorted()
            func pct(_ p: Double) -> Double { sorted.isEmpty ? 0 : sorted[min(sorted.count - 1, Int(Double(sorted.count) * p))] }
            return [
                "ok": true, "seconds": seconds, "frames": count, "dropped": dropped, "droppedPerSecond": Double(dropped) / seconds,
                "frameMs": frame * 1000, "medianMs": pct(0.5) * 1000, "p95Ms": pct(0.95) * 1000, "maxMs": (sorted.last ?? 0) * 1000,
            ]
        }

        @available(macOS 14, *)
        @objc func tick(_ link: CADisplayLink) {
            let now = link.timestamp
            let duration = link.targetTimestamp - link.timestamp
            if duration > 0 { frame = duration }
            if last > 0, frame > 0 {
                let gap = now - last
                gaps.append(gap)
                dropped += max(0, Int((gap / frame).rounded()) - 1)
            }
            last = now
            count += 1
        }
    }

    private final class LiveEditOutlineView: NSView {
        override func draw(_ dirtyRect: NSRect) {
            NSColor.systemPink.withAlphaComponent(0.10).setFill()
            bounds.fill()
            NSColor.systemPink.setStroke()
            let path = NSBezierPath(rect: bounds.insetBy(dx: 1, dy: 1))
            path.lineWidth = 2
            path.stroke()
        }
    }
#endif
