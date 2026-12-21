import Foundation
import SwiftParser
import Testing
@testable import LiveEditGenCore

let routeView = """
    import SwiftUI

    struct Card: View {
        @State private var count = 0
        let title: String

        var body: some View {
            Text(title)
                .padding(.top, 8)
                .onAppear { count = 1 }
        }
    }
    """

@Suite struct RouteTests {
    let classifier = RouteClassifier(
        real: FileManager.default.temporaryDirectory.appendingPathComponent("live-edit-route-tests").path,
        state: GenState(options: GenOptions(), viewModifiers: [], runtime: nil))

    func route(_ new: String?, old: String? = routeView, rel: String = "Sources/Kit/Card.swift") -> TurnAnswer {
        classifier.classify(RouteRequest(files: [.init(rel: rel, old: old, new: new)]))
    }

    @Test func bodyChangeReloads() {
        let a = route(routeView.replacingOccurrences(of: "Text(title)", with: "Text(title.uppercased())"))
        #expect(a.route == .reload)
    }

    @Test func stateFirstValueResets() {
        let a = route(routeView.replacingOccurrences(of: "count = 0", with: "count = 5"))
        #expect(a.route == .reset)
        #expect(a.reason.contains("@State `count`"))
    }

    @Test func appearCodeResets() {
        let a = route(routeView.replacingOccurrences(of: "count = 1", with: "count = 2"))
        #expect(a.route == .reset)
        #expect(a.reason.contains(".onAppear"))
    }

    @Test func addedStoredPropertyNeedsRebuild() {
        let a = route(routeView.replacingOccurrences(of: "let title: String", with: "let title: String\n    let subtitle = \"\""))
        #expect(a.route == .rebuild)
        #expect(a.reason.contains("stored property `subtitle` added"))
    }

    @Test func newAndDeletedFilesNeedRebuild() {
        #expect(route("import SwiftUI\n", old: nil).route == .rebuild)
        #expect(route(nil).route == .rebuild)
    }

    @Test func commentOnlyReloads() {
        #expect(route(routeView.replacingOccurrences(of: "let title", with: "// a note\n    let title")).route == .reload)
    }

    /// With the override off (slice 1 step 14), a padding number is an ordinary reload.
    @Test func paddingIsAReloadWhileOverrideIsOff() {
        #expect(route(routeView.replacingOccurrences(of: ".top, 8", with: ".top, 12")).route == .reload)
    }
}

@Suite struct OverrideTests {
    let tokensSource = """
        public enum Space {
            public static let s1: CGFloat = 4
            public static let s2: CGFloat = 8
            public static let s4: CGFloat = 16
        }
        enum Few { static let a: CGFloat = 1 }
        """

    @Test func tokenFamiliesNeedThreeNumbers() {
        let tokens = tokenValues([Parser.parse(source: tokensSource)])
        #expect(tokens["Space.s4"] == 16)
        #expect(tokens["Few.a"] == nil)
    }

    @Test func layoutNumbersAndTokensGoThroughTheOverride() throws {
        var options = GenOptions()
        options.liveOverride = true
        let source = "import SwiftUI\nstruct V: View {\n    var body: some View {\n        Text(\"a\").padding(.top, 8).padding(.leading, Space.s2)\n    }\n}\n"
        let a = analyse(rel: "Sources/Kit/V.swift", source: source, tree: Parser.parse(source: source), options: options,
                        viewModifiers: [], tokenTypes: ["Space"])
        let text = applying(a.insertions + a.live, to: source)
        #expect(text.contains("__v(\"Kit/V.swift:4:33\", 8)"))
        #expect(text.contains("__v(\"Kit/V.swift:4:54\", Space.s2)"))
        #expect(text.split(separator: "\n").count == source.split(separator: "\n").count)
    }

    @Test func aMetricsTypesNonNumberStaticIsNotRoutedThroughTheOverride() throws {
        var options = GenOptions()
        options.liveOverride = true
        let source = "import SwiftUI\nstruct V: View {\n    var body: some View {\n        Text(\"a\").padding(M.inset).padding(.leading, M.gap)\n    }\n}\n"
        let a = analyse(rel: "Sources/Kit/V.swift", source: source, tree: Parser.parse(source: source), options: options,
                        viewModifiers: [], tokenTypes: ["M", "M.gap"])
        let text = applying(a.insertions + a.live, to: source)
        #expect(text.contains(".padding(M.inset)"))
        #expect(text.contains("\", M.gap)"))
    }

    @Test func overrideOnRoutesAPaddingNumberAsOverride() {
        var options = GenOptions()
        options.liveOverride = true
        let c = RouteClassifier(real: "/nonexistent", state: GenState(options: options, viewModifiers: [], runtime: RuntimePlace(module: "Kit", folder: "Sources/Kit/LiveEditRuntime"), liveModules: ["Kit"]))
        let a = c.classify(RouteRequest(files: [.init(rel: "Sources/Kit/Card.swift", old: routeView,
                                                      new: routeView.replacingOccurrences(of: ".top, 8", with: ".top, 12"))]))
        #expect(a.route == .override)
        #expect(a.files.first?.liveValues.values.first == "12")
    }
}

/// Slice 9 step 4 (#39 Q3): only the closure passed to `.task`/`.onAppear` is appear code. The shape is slice 5a's
/// `InboxDayHeader`: a stack inside a `TimelineView`, with a `.task(id:)` further down the same modifier chain.
@Suite struct AppearCodeTests {
    static let header = """
        import SwiftUI

        struct Header: View {
            let total: String

            var body: some View {
                TimelineView(.animation(minimumInterval: 1)) { context in
                    HStack {
                        VStack(spacing: 4) {
                            Text(total)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .task(id: context.date) {
                        await refresh(delay: 1)
                    }
                    .onAppear { withAnimation { start(at: 2) } }
                }
            }

            func refresh(delay: Int) async {}
            func start(at: Int) {}
        }
        """

    func route(_ new: String, overrideOn: Bool = true) -> TurnAnswer {
        var options = GenOptions()
        options.liveOverride = overrideOn
        let c = RouteClassifier(real: "/nonexistent", state: GenState(options: options, viewModifiers: [],
            runtime: RuntimePlace(module: "Kit", folder: "Sources/Kit/LiveEditRuntime"), liveModules: ["Kit"]))
        return c.classify(RouteRequest(files: [.init(rel: "Sources/Kit/Header.swift", old: Self.header, new: new)]))
    }

    @Test func aStackSpacingUnderATaskChainRoutesAsOverride() {
        let a = route(Self.header.replacingOccurrences(of: "spacing: 4", with: "spacing: 6"))
        #expect(a.route == .override)
        #expect(a.files.first?.liveValues.values.first == "6")
    }

    @Test func withTheOverrideOffItIsAReloadNotAReset() {
        #expect(route(Self.header.replacingOccurrences(of: "spacing: 4", with: "spacing: 6"), overrideOn: false).route == .reload)
    }

    @Test func anEditInsideTheTaskClosureResets() {
        let a = route(Self.header.replacingOccurrences(of: "delay: 1", with: "delay: 2"))
        #expect(a.route == .reset)
        #expect(a.reason.contains(".task"))
    }

    @Test func anEditNestedInsideTheOnAppearClosureResets() {
        let a = route(Self.header.replacingOccurrences(of: "at: 2", with: "at: 3"))
        #expect(a.route == .reset)
        #expect(a.reason.contains(".onAppear"))
    }

    @Test func theTasksIdIsNotAppearCode() {
        #expect(route(Self.header.replacingOccurrences(of: ".task(id: context.date)", with: ".task(id: context.date.timeIntervalSince1970)")).route != .reset)
    }
}

