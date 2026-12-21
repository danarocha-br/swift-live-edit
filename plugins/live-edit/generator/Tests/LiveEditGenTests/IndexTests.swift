import Foundation
import Testing
@testable import LiveEditGenCore

/// Slice 7 step 2: each kind the syntax index finds, on fixtures shaped like Tidepool's.
private let kit = """
    import SwiftUI

    public enum FontRole { case interface, display }

    extension View {
        public func typeStyle(
            _ role: FontRole, _ size: CGFloat, weight: Font.Weight = .regular, lineHeight: CGFloat
        ) -> some View {
            let extra = max(lineHeight - size, 0)
            return font(.system(size: size, weight: weight))
                .lineSpacing(extra)
                .padding(.vertical, extra / 2)
        }

        func captionStyle() -> some View {
            typeStyle(.interface, 11, lineHeight: 14)
        }

        func card() -> some View {
            self.padding(SheetMetrics.gutter).background(.white)
        }

        func boxed() -> some View {
            VStack { self }
        }
    }

    struct Pill: ViewModifier {
        var tint: Color = .blue
        @Environment(\\.contentMargin) private var gutter

        func body(content: Content) -> some View {
            content.font(.caption).padding(gutter).background(tint)
        }
    }

    public struct CompactButtonStyle: ButtonStyle {
        public func makeBody(configuration: Configuration) -> some View {
            configuration.label
                .padding(.horizontal, CompactMetrics.inset)
        }
    }

    fileprivate struct QuietStyle: ButtonStyle {
        func makeBody(configuration: Configuration) -> some View {
            configuration.label.opacity(0.5)
        }
    }

    public struct FilterChoice: View {
        private struct ChoiceStyle: ButtonStyle {
            func makeBody(configuration: Configuration) -> some View {
                configuration.label
            }
        }

        public var body: some View {
            Button("Week") {}.buttonStyle(ChoiceStyle())
        }
    }

    public enum SheetMetrics {
        public static let gutter = Space.s3
        public static let inset: CGFloat = 14
        public static let lift = -2
        public static let width = size - 2 * gutter
        static var height: CGFloat { 640 }
    }

    enum CompactMetrics {
        static let inset: CGFloat = 10
    }

    private enum Metrics {
        static let rowHeight: CGFloat = 32
    }

    extension EnvironmentValues {
        @Entry public var contentMargin: CGFloat = Space.gutter
        @Entry var navigator: Navigator?
        var legacyTint: Color {
            get { self[LegacyTintKey.self] }
            set { self[LegacyTintKey.self] = newValue }
        }
    }

    private struct LegacyTintKey: EnvironmentKey {
        static let defaultValue: Color = .accentColor
    }

    struct Row: View {
        var body: some View {
            Text("a").frame(height: Metrics.rowHeight).modifier(Pill())
        }
    }

    """

private let app = """
    import SwiftUI
    import Kit

    private enum Metrics {
        static let rowHeight: CGFloat = 40
    }

    struct Shell: View {
        @Environment(\\.contentMargin) var gutter

        var body: some View {
            VStack {
                Text("Today").typeStyle(.display, 20, weight: .semibold, lineHeight: 24)
                Text("Note").captionStyle()
                FilterChoice()
                Button("New") {}.buttonStyle(CompactButtonStyle())
            }
            .frame(height: Metrics.rowHeight)
            .padding(SheetMetrics.gutter)
            .environment(\\.contentMargin, Self.gutter)
        }

        private static var gutter: CGFloat { SheetMetrics.gutter }
    }

    """

private func index() -> IndexReport {
    merge([indexSource(app, rel: "App/Shell.swift"), indexSource(kit, rel: "Kit/Kit.swift")])
}

@Suite struct IndexTests {
    @Test func `the font modifier, with its parameters and body, and its uses through member and implicit self`() throws {
        let r = index()
        let m = try #require(r.files["Kit/Kit.swift"]?.modifiers.first { $0.name == "typeStyle" })
        #expect(m.kind == "extension" && m.font && m.fontVia == nil)
        #expect(m.body == [8, 13])
        #expect(m.params.map { "\($0.label ?? "_") \($0.name): \($0.type)" } == [
            "_ role: FontRole", "_ size: CGFloat", "weight weight: Font.Weight", "lineHeight lineHeight: CGFloat",
        ])
        #expect(m.params[2].defaultValue == ".regular")
        let name = try #require(r.names["typeStyle"])
        #expect(name.kind == "modifier" && name.font == true)
        #expect(name.uses == ["App/Shell.swift:13:27", "Kit/Kit.swift:16:9"])
    }

    @Test func `a modifier calling a font modifier is one too, and a wrapper is not a modifier`() throws {
        let mods = try #require(index().files["Kit/Kit.swift"]?.modifiers)
        let caption = try #require(mods.first { $0.name == "captionStyle" })
        #expect(caption.font && caption.fontVia == "typeStyle")
        let card = try #require(mods.first { $0.name == "card" })
        #expect(!card.font && card.calls == ["padding", "background"])
        #expect(!mods.contains { $0.name == "boxed" })
    }

    @Test func `a ViewModifier chaining off content, with its stored properties and its uses by name`() throws {
        let r = index()
        let pill = try #require(r.files["Kit/Kit.swift"]?.modifiers.first { $0.name == "Pill" })
        #expect(pill.kind == "viewModifier" && pill.font)
        #expect(pill.params.map(\.name) == ["tint"])
        #expect(pill.body == [32, 34])
        #expect(r.names["Pill"]?.uses == ["Kit/Kit.swift:93:61"])
    }

    @Test func `button styles: public, fileprivate and one declared inside a component, with makeBody`() throws {
        let styles = try #require(index().files["Kit/Kit.swift"]?.buttonStyles)
        #expect(styles.map { "\($0.name) \($0.access) \($0.owner ?? "-") \($0.makeBody ?? [])" } == [
            "CompactButtonStyle public - [38, 41]",
            "QuietStyle fileprivate - [45, 47]",
            "ChoiceStyle private FilterChoice [52, 54]",
        ])
        let r = index()
        #expect(r.names["CompactButtonStyle"]?.uses == ["App/Shell.swift:16:42"])
        #expect(r.names["ChoiceStyle"]?.uses == ["Kit/Kit.swift:58:39"])
    }

    @Test func `components with their body range, and their uses`() throws {
        let r = index()
        let pc = try #require(r.files["Kit/Kit.swift"]?.components.first { $0.name == "FilterChoice" })
        #expect(pc.body == [57, 59])
        #expect(r.names["FilterChoice"]?.uses == ["App/Shell.swift:15:13"])
    }

    @Test func `metrics: value kinds, and uses written as Type dot name, Self, or bare inside the type`() throws {
        let r = index()
        let metrics = try #require(r.files["Kit/Kit.swift"]?.metrics.filter { $0.type == "SheetMetrics" })
        #expect(metrics.map { "\($0.name)=\($0.value) \($0.kind)" } == [
            "gutter=Space.s3 member", "inset=14 literal", "lift=-2 literal", "width=size - 2 * gutter expression",
            "height=640 literal",
        ])
        #expect(r.names["SheetMetrics.gutter"]?.uses == [
            "App/Shell.swift:19:31", "App/Shell.swift:23:55", "Kit/Kit.swift:20:35", "Kit/Kit.swift:66:42",
        ])
        #expect(r.names["CompactMetrics.inset"]?.count == 1)
    }

    @Test func `a private metrics type declared in two files keeps each file's uses`() throws {
        let r = index()
        #expect(r.names["Metrics.rowHeight"] == nil)
        #expect(r.names["Metrics.rowHeight@App/Shell.swift"]?.uses == ["App/Shell.swift:18:32"])
        #expect(r.names["Metrics.rowHeight@Kit/Kit.swift"]?.uses == ["Kit/Kit.swift:93:41"])
    }

    @Test func `environment keys: defaults, setters and readers`() throws {
        let r = index()
        let gutter = try #require(r.names["contentMargin"])
        #expect(gutter.kind == "envKey" && gutter.defaultValue == "Space.gutter")
        #expect(gutter.setters == ["App/Shell.swift:20:10"])
        #expect(gutter.readers == ["App/Shell.swift:9:5", "Kit/Kit.swift:30:5"])
        #expect(r.names["navigator"]?.defaultValue == "nil")
        let legacy = try #require(r.files["Kit/Kit.swift"]?.envKeys.first { $0.name == "legacyTint" })
        #expect(legacy.keyType == "LegacyTintKey" && legacy.defaultValue == ".accentColor")
        let setter = try #require(r.files["App/Shell.swift"]?.envSetters.first)
        #expect(setter.value == "Self.gutter")
    }

    @Test func `test files and symlinks are left out of the tree`() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("index-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        let fm = FileManager.default
        try fm.createDirectory(at: root.appendingPathComponent("Sources"), withIntermediateDirectories: true)
        try fm.createDirectory(at: root.appendingPathComponent("Tests/KitTests"), withIntermediateDirectories: true)
        try kit.write(to: root.appendingPathComponent("Sources/Kit.swift"), atomically: true, encoding: .utf8)
        try app.write(to: root.appendingPathComponent("Tests/KitTests/T.swift"), atomically: true, encoding: .utf8)
        try fm.createSymbolicLink(atPath: root.appendingPathComponent("Sources/Link.swift").path,
                                  withDestinationPath: root.appendingPathComponent("Sources/Kit.swift").path)
        let git = Process()
        git.executableURL = URL(fileURLWithPath: "/usr/bin/git")
        git.arguments = ["-C", root.path, "init", "-q"]
        try git.run()
        git.waitUntilExit()
        let r = try buildIndex(root: root.path)
        #expect(r.list == ["Sources/Kit.swift"])
        #expect(r.names["typeStyle"]?.uses == ["Sources/Kit.swift:16:9"])
    }
}
