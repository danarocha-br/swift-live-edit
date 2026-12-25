// live-edit runtime: the tags (spec 4.7, 5.1). Dropped by the generator into the tagged copy only, never into the real tree.
// Ported from the spikes, keeping only the path the product uses: values kept for every view in the
// tree now (`liveall`), the `exact` body canon, and the observer redraw. Also the root modifier, with its window finder
// (slice 10 step 6).
#if DEBUG
    import AppKit
    import Observation
    import SwiftUI

    // MARK: - The registry: what each tag saw when its view was built

    /// What a tag saw when the view was built, by serial, so a ForEach row reads its own values rather than the last row's.
    /// Values are kept for every view in the tree now, hidden or not: a closed tab that opens again runs no body.
    enum LiveEditRegistry {
        nonisolated(unsafe) static var values: [Int: Any] = [:]
        nonisolated(unsafe) static var next = 0
        /// The serials in the tree now.
        nonisolated(unsafe) static var live: Set<Int> = []
        nonisolated(unsafe) static var flagsBySerial: [Int: Flags] = [:]
        nonisolated(unsafe) static var lastSerial = 0

        struct Flags: Equatable {
            var hidden = false
            var passesClicks = false
            var appKit = false
        }

        /// The identifier's tail for one run of a tag: `#serial`.
        nonisolated static func keep<V>(_ value: V) -> String {
            next += 1
            lastSerial = next
            values[next] = value
            return "#\(next)"
        }

        /// Of the serials up to `settled`, keep only what's in the tree now. Later ones may be in the next tree.
        nonisolated static func prune(live serials: Set<Int>, upTo settled: Int) {
            values = values.filter { $0.key > settled || serials.contains($0.key) }
            flagsBySerial = flagsBySerial.filter { $0.key > settled || serials.contains($0.key) }
            LiveEditEnvStore.prune(live: serials, upTo: settled)
        }

        nonisolated(unsafe) private static var staticFlags: [ObjectIdentifier: Flags] = [:]

        /// Types whose modifier chain holds no AnyView, adaptor, opacity or hit-testing modifier have the same flags for every value.
        nonisolated static func flags<V>(of value: V) -> Flags {
            let type = ObjectIdentifier(V.self)
            if let known = staticFlags[type] { return known }
            let (flags, dynamic) = chainFlags(value)
            if !dynamic { staticFlags[type] = flags }
            return flags
        }

        /// One walk down the chain, through nested tags, AnyView and the unary adaptor: the flags, and whether they can change.
        nonisolated static func chainFlags(_ value: Any) -> (Flags, Bool) {
            var flags = Flags()
            var dynamic = false
            var current = value
            for _ in 0..<60 {
                let name = liveEditTypeName(Swift.type(of: current))
                if name.hasPrefix("AnyView") || name.hasPrefix("_UnaryViewAdaptor") {
                    dynamic = true
                    let inner = liveEditUnwrap(current)
                    if liveEditTypeName(Swift.type(of: inner)) == name { break }
                    current = inner
                    continue
                }
                if current is any NSViewRepresentable { flags.appKit = true }
                guard name.hasPrefix("ModifiedContent<") else { break }
                let mirror = Mirror(reflecting: current)
                guard let content = mirror.children.first(where: { $0.label == "content" })?.value,
                    let modifier = mirror.children.first(where: { $0.label == "modifier" })?.value
                else { break }
                switch liveEditTypeName(Swift.type(of: modifier)) {
                case "_HiddenModifier": flags.hidden = true
                case "_OpacityEffect":
                    dynamic = true
                    if Mirror(reflecting: modifier).children.first(where: { $0.label == "opacity" })?.value as? Double == 0 {
                        flags.hidden = true
                    }
                case "_AllowsHitTestingModifier":
                    dynamic = true
                    if Mirror(reflecting: modifier).children.first(where: { $0.label == "allowsHitTesting" })?.value as? Bool == false {
                        flags.passesClicks = true
                    }
                default: break
                }
                current = content
            }
            return (flags, dynamic)
        }
    }

    /// A type's name, once per type: `String(describing:)` on a long generic type demangles it every time.
    nonisolated(unsafe) private var liveEditTypeNames: [ObjectIdentifier: String] = [:]
    nonisolated func liveEditTypeName(_ type: Any.Type) -> String {
        let id = ObjectIdentifier(type)
        if let known = liveEditTypeNames[id] { return known }
        let name = String(describing: type)
        liveEditTypeNames[id] = name
        return name
    }

    /// `__body` erases a declaration's type to AnyView; this looks through AnyView and the unary adaptor to the value inside.
    nonisolated func liveEditUnwrap(_ value: Any) -> Any {
        var current = value
        for _ in 0..<8 {
            let name = liveEditTypeName(type(of: current))
            guard name.hasPrefix("AnyView") || name.hasPrefix("_UnaryViewAdaptor") else { return current }
            let mirror = Mirror(reflecting: current)
            guard
                let inner = mirror.children.first(where: { $0.label == "storage" || $0.label == "content" || $0.label == "view" })?
                    .value
            else { return current }
            current = Mirror(reflecting: inner).children.first(where: { $0.label == "view" })?.value ?? inner
        }
        return current
    }

    // MARK: - What the generator inserts

    /// Wraps a view expression with its source location. A value that isn't a view passes through unchanged.
    @discardableResult
    public nonisolated func __src<T>(_ value: T, _ id: String) -> T { value }

    // The view overload of `__src` is in `LiveEditSrc.swift`: with the environment taps, or (slice 7 step 13) without them.

    /// The ternary-branch recorder (plan 5 step 6, H4): the generator wraps a value ternary's condition in it, so the panel
    /// can say which branch is on screen. The last value per site, and when each value was last seen: a site evaluated both
    /// ways within 0.1 s (the rows of a `ForEach`) can't tell which one shows.
    public nonisolated func __cond(_ key: StaticString, _ value: Bool) -> Bool {
        LiveEditBranches.record(key.description, value)
        return value
    }

    /// Keeps a declaration's opaque type the same across reloads, and is what a body reads for the observer route.
    public nonisolated func __body<V: View>(@ViewBuilder _ content: () -> V) -> AnyView {
        LiveEditRedraw.touch()
        let value = content()
        guard Thread.isMainThread else { return AnyView(value) }
        return LiveEditCanon.wrap(value)
    }

    /// For a body that yields one child: a lazy container can count its rows without building them.
    public nonisolated func __bodyOne<V: View>(@ViewBuilder _ content: () -> V) -> _UnaryViewAdaptor<AnyView> {
        LiveEditRedraw.touch()
        let value = content()
        guard Thread.isMainThread else { return _UnaryViewAdaptor(AnyView(value)) }
        return _UnaryViewAdaptor(LiveEditCanon.wrap(value))
    }

    /// A reload's dylib brings its own metadata for the types declared in the reloaded file, so a type with the same mangled
    /// name can arrive under a new pointer. AnyView is handed the first pointer seen for that name, so it sees no change
    /// unless the name changed (the spike's `SPIKE_BODY=exact`).
    enum LiveEditCanon {
        nonisolated(unsafe) private static var byPointer: [ObjectIdentifier: Any.Type] = [:]
        nonisolated(unsafe) private static var byName: [String: Any.Type] = [:]

        nonisolated static func wrap<V: View>(_ value: V) -> AnyView {
            let target = first(for: V.self)
            guard target != V.self, let viewType = target as? any View.Type, MemoryLayout<V>.size == size(of: viewType)
            else { return AnyView(value) }
            func reinterpret<T: View>(_: T.Type) -> AnyView { AnyView(unsafeBitCast(value, to: T.self)) }
            return reinterpret(viewType)
        }

        nonisolated private static func size(of type: any View.Type) -> Int {
            func read<T: View>(_: T.Type) -> Int { MemoryLayout<T>.size }
            return read(type)
        }

        nonisolated private static func first(for type: Any.Type) -> Any.Type {
            let pointer = ObjectIdentifier(type)
            if let known = byPointer[pointer] { return known }
            let name = _mangledTypeName(type) ?? String(describing: type)
            if let earlier = byName[name], earlier != type {
                byPointer[pointer] = earlier
                return earlier
            }
            byName[name] = type
            byPointer[pointer] = type
            return type
        }
    }

    extension _IdentifiedViewsKey: @retroactive PreferenceKey {}

    /// Reads the tags where they surface: the host's root. The `root-id` entry point puts it on the app's root view.
    ///
    /// `attachesWindow: true` is the form the generator writes into an ordinary app's window content (slice 10 step 6):
    /// the modifier finds the `NSWindow` it is in and attaches the inspector to it. A window closed and opened again, or a
    /// second window of the same kind, finds its own window the same way; the inspector keeps the first open one.
    /// `LiveEditRoot()` is what a custom panel's `root-id` entry point has always written, and does only the first part.
    public struct LiveEditRoot: ViewModifier {
        private let attachesWindow: Bool
        /// The window this root is in, once it is known. A class, so the finder can fill it in while a view update runs.
        @State private var slot = LiveEditWindowSlot()
        /// Changes when the window is found, so the body runs again with it.
        @State private var found = 0

        public init() { attachesWindow = false }
        public init(attachesWindow: Bool) { self.attachesWindow = attachesWindow }

        public func body(content: Content) -> some View {
            let _ = found
            let _ = attachesWindow ? LiveEditAttachment.shared.version : 0
            let _ = LiveEditTreeAsk.shared.version
            content.backgroundPreferenceValue(_IdentifiedViewsKey.self) { tree in
                let _ =
                    attachesWindow
                    ? LiveEditInspector.received(tree, from: slot.window) : LiveEditInspector.received(tree)
                Color.clear
            }
            .background(alignment: .topLeading) { LiveEditProbe() }
            .background {
                if attachesWindow {
                    LiveEditWindowFinder { window in
                        // Said again each time the window becomes key (a window closed and shown again keeps its root, so
                        // it isn't found anew): the inspector keeps it in line to be attached if it isn't the one now.
                        let changed = slot.window !== window
                        slot.window = window
                        LiveEditInspector.shared.attach(to: window)
                        if changed { found += 1 }
                    }
                }
            }
        }
    }

    /// Which window is attached changes now and then (a close, a hand-over), and every root that finds its window reads this
    /// in its body, so each sends its tree again and the inspector keeps the one it wants.
    @MainActor @Observable final class LiveEditAttachment {
        static let shared = LiveEditAttachment()
        private(set) var version = 0
        func changed() { version += 1 }
    }

    /// The inspector asks for the tag tree again (`askForTree`): the root reads this in its body, so it runs again and sends
    /// its tree. The app's own bodies don't run.
    @MainActor @Observable final class LiveEditTreeAsk {
        static let shared = LiveEditTreeAsk()
        private(set) var version = 0
        func again() { version += 1 }
    }

    final class LiveEditWindowSlot {
        weak var window: NSWindow?
    }

    /// A background view that reports the window it is in, each time it moves into one. It takes no clicks (`hitTest` is nil).
    struct LiveEditWindowFinder: NSViewRepresentable {
        let found: @MainActor (NSWindow) -> Void

        func makeNSView(context: Context) -> FinderView {
            let view = FinderView()
            view.found = found
            return view
        }

        func updateNSView(_ view: FinderView, context: Context) { view.found = found }

        final class FinderView: NSView {
            var found: (@MainActor (NSWindow) -> Void)?
            nonisolated(unsafe) private var keyObserver: Any?

            deinit { if let keyObserver { NotificationCenter.default.removeObserver(keyObserver) } }

            override func viewDidMoveToWindow() {
                super.viewDidMoveToWindow()
                if let keyObserver { NotificationCenter.default.removeObserver(keyObserver) }
                keyObserver = nil
                guard let window else { return }
                keyObserver = NotificationCenter.default.addObserver(
                    forName: NSWindow.didBecomeKeyNotification, object: window, queue: .main
                ) { [weak self] _ in
                    MainActor.assumeIsolated {
                        if let self, let window = self.window { self.found?(window) }
                    }
                }
                // Not inside the view update that moved it: the callback changes state.
                DispatchQueue.main.async { [weak self] in
                    MainActor.assumeIsolated {
                        if let self, let window = self.window { self.found?(window) }
                    }
                }
            }

            override func hitTest(_ point: NSPoint) -> NSView? { nil }
        }
    }
    public enum LiveEditBranches {
        /// Per site: the last value, and when `true` and `false` were last seen (0 = never). A tuple, not a nested type, so
        /// it stays nonisolated in an app target whose default isolation is the main actor (Maccy).
        nonisolated(unsafe) static var sites: [String: (last: Bool, trueAt: Double, falseAt: Double)] = [:]
        nonisolated static let lock = NSLock()

        nonisolated static func record(_ key: String, _ value: Bool) {
            let now = ProcessInfo.processInfo.systemUptime
            lock.lock()
            var site = sites[key] ?? (last: value, trueAt: 0, falseAt: 0)
            site.last = value
            if value { site.trueAt = now } else { site.falseAt = now }
            sites[key] = site
            lock.unlock()
        }

        /// For each key asked: "true", "false", "mixed" (both within 0.1 s) or nothing (never evaluated).
        public nonisolated static func answer(_ keys: [String]) -> [String: String] {
            lock.lock()
            defer { lock.unlock() }
            var out: [String: String] = [:]
            for key in keys {
                guard let site = sites[key] else { continue }
                if site.trueAt > 0, site.falseAt > 0, abs(site.trueAt - site.falseAt) < 0.1 {
                    out[key] = "mixed"
                } else {
                    out[key] = site.last ? "true" : "false"
                }
            }
            return out
        }
    }
#endif
