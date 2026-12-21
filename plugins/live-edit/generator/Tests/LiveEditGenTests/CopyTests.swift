import Foundation
import Testing
@testable import LiveEditGenCore

/// A scratch git repo with a small SwiftUI app and a package, plus an empty copy and state folder.
struct Scratch {
    let root: URL
    var real: URL { root.appendingPathComponent("real") }
    var copy: URL { root.appendingPathComponent("copy") }
    var state: URL { root.appendingPathComponent("state") }

    init(files: [String: String]) throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent("le-gen-\(UUID().uuidString)")
        for (rel, text) in files {
            let url = root.appendingPathComponent("real").appendingPathComponent(rel)
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data(text.utf8).write(to: url)
        }
        try Self.git(["init", "-q"], in: real)
        try Self.git(["add", "-A"], in: real)
    }

    static func git(_ args: [String], in dir: URL) throws {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/git")
        p.arguments = ["-C", dir.path] + args
        try p.run()
        p.waitUntilExit()
    }

    var pass: CopyPass { CopyPass(real: real.path, copy: copy.path, state: state.path) }
    func copied(_ rel: String) throws -> String { try String(contentsOf: copy.appendingPathComponent(rel), encoding: .utf8) }
    func original(_ rel: String) throws -> String { try String(contentsOf: real.appendingPathComponent(rel), encoding: .utf8) }
}

let designView = """
    import SwiftUI

    public struct Badge: View {
        public var body: some View {
            Text("Hi")
                .padding(.top, 4)
                .foregroundStyle(.red)
        }
    }

    private struct Hidden: View {
        var body: some View {
            HStack {
                Text("a")
                #if DEBUG
                Text("b")
                #endif
            }
            .offset(x: 2)
        }
    }

    """

let appView = """
    import SwiftUI

    struct Home: View {
        var body: some View {
            VStack(spacing: 8) {
                Badge()
                Text("Settings").padding(12)
            }
        }
    }

    """

/// A minimal `@main` App, for fixtures whose test isn't about it: with no `entryPoints`, `all` reads the App to place the
/// window hook, and refuses without one (plan 10 step 5).
let fixtureApp = """
    import SwiftUI

    @main
    struct FixtureApp: App {
        var body: some Scene {
            WindowGroup {
                Text("app")
            }
        }
    }

    """

let fixture: [String: String] = [
    "app/Main/FixtureApp.swift": fixtureApp,
    "packages/ds/Sources/DS/Badge.swift": designView,
    "packages/ds/Package.swift": "// swift-tools-version: 6.1\n",
    "app/Main/Home.swift": appView.replacingOccurrences(of: "import SwiftUI\n", with: "import SwiftUI\nimport DS\n"),
    "app/Main/Broken.swift": "import SwiftUI\nstruct X: View { var body: some View { Text(\"a\" }\n",
    "app/Main/Tests/HomeTests.swift": "private struct T {}\n",
    "README.md": "hello\n",
]

@Suite struct CopyTests {
    @Test func `the copy keeps every Swift file's line count`() throws {
        let s = try Scratch(files: fixture)
        let report = try s.pass.all(options: GenOptions(appModule: "Main"))
        #expect(report.tags > 0)
        #expect(report.runtime == RuntimePlace(module: "DS", folder: "packages/ds/Sources/DS/LiveEditRuntime"))
        for rel in fixture.keys where rel.hasSuffix(".swift") {
            let a = try s.original(rel).split(separator: "\n", omittingEmptySubsequences: false).count
            let b = try s.copied(rel).split(separator: "\n", omittingEmptySubsequences: false).count
            #expect(a == b, "\(rel)")
        }
        let badge = try s.copied("packages/ds/Sources/DS/Badge.swift")
        #expect(badge.contains("__src(Text(\"Hi\")"))
        #expect(badge.contains("__bodyOne {"))
        #expect(badge.contains("\nstruct Hidden: View"))  // private to internal
        let home = try s.copied("app/Main/Home.swift")
        #expect(home.contains("__src(Badge()"))
        #expect(try s.copied("app/Main/Tests/HomeTests.swift") == "private struct T {}\n")
        #expect(try s.copied("README.md") == "hello\n")
    }

    @Test func `a second run writes nothing`() throws {
        let s = try Scratch(files: fixture)
        _ = try s.pass.all(options: GenOptions(appModule: "Main"))
        let again = try s.pass.all(options: GenOptions(appModule: "Main"))
        #expect(again.wrote == 0)
        #expect(again.pruned == 0)
    }

    @Test func `a file that does not parse passes through untouched`() throws {
        let s = try Scratch(files: fixture)
        let report = try s.pass.all(options: GenOptions(appModule: "Main"))
        #expect(report.parseErrors == ["app/Main/Broken.swift"])
        #expect(try s.copied("app/Main/Broken.swift") == s.original("app/Main/Broken.swift"))
    }

    @Test func `a file git no longer lists is pruned, and one-file regeneration follows an edit`() throws {
        let s = try Scratch(files: fixture)
        _ = try s.pass.all(options: GenOptions(appModule: "Main"))
        try FileManager.default.removeItem(at: s.real.appendingPathComponent("README.md"))
        try Scratch.git(["rm", "-q", "--cached", "README.md"], in: s.real)
        let stray = s.copy.appendingPathComponent("app/Main/Stray.swift")
        try Data("x".utf8).write(to: stray)
        let report = try s.pass.all(options: GenOptions(appModule: "Main"))
        #expect(report.pruned == 2)
        #expect(!FileManager.default.fileExists(atPath: stray.path))

        let rel = "app/Main/Home.swift"
        let edited = try s.original(rel).replacingOccurrences(of: "padding(12)", with: "padding(14)")
        try Data(edited.utf8).write(to: s.real.appendingPathComponent(rel))
        let one = try s.pass.one(rel, state: try s.pass.loadState())
        #expect(one.wrote)
        #expect(try s.copied(rel).contains("padding(14)"))
        #expect(try s.pass.one(rel, state: try s.pass.loadState()).wrote == false)
    }

    @Test func `tag scope follows include and exclude globs`() throws {
        let s = try Scratch(files: fixture)
        let report = try s.pass.all(
            options: GenOptions(tagInclude: ["packages/**"], appModule: "Main"))
        #expect(!(try s.copied("app/Main/Home.swift")).contains("__src("))
        #expect(report.tags > 0)
        #expect(globMatch("packages/*/Sources/**", "packages/ds/Sources/DS/Badge.swift"))
        #expect(!globMatch("packages/*/Sources/**", "app/Main/Home.swift"))
        #expect(globMatch("**/Badge.swift", "packages/ds/Sources/DS/Badge.swift"))
    }

    @Test func `a missing copy.extra file is refused by name`() throws {
        let s = try Scratch(files: fixture)
        #expect {
            try s.pass.all(options: GenOptions(appModule: "Main", copyExtra: ["app/config/Local.xcconfig"]))
        } throws: { error in
            (error as? GenError)?.message == "`app/config/Local.xcconfig` is listed in `copy.extra` but isn't in this folder."
        }
    }
}
