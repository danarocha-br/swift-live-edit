import Foundation
import SwiftParser
import Testing
@testable import LiveEditGenCore

// Plan 10 step 5: the generator reads an ordinary app. One fixture per scene shape, one per variant of step 2's sample app.
// For each: every line stays where it was, and the copy parses.

func lineCount(_ text: String) -> Int { text.split(separator: "\n", omittingEmptySubsequences: false).count }

func lines(_ text: String) -> [String] { text.split(separator: "\n", omittingEmptySubsequences: false).map(String.init) }

/// Every Swift file of the copy keeps its line count, and the App file parses.
func expectSameLines(_ s: Scratch, app: String, sourceLocation: SourceLocation = #_sourceLocation) throws {
    let walker = FileManager.default.enumerator(atPath: s.real.path)
    while let rel = walker?.nextObject() as? String {
        guard rel.hasSuffix(".swift"), !rel.hasPrefix(".git/") else { continue }
        #expect(lineCount(try s.original(rel)) == lineCount(try s.copied(rel)), "\(rel)", sourceLocation: sourceLocation)
    }
    #expect(!Parser.parse(source: try s.copied(app)).hasError, "\(app) parses", sourceLocation: sourceLocation)
}

let homeOptions = GenOptions(appModule: "App", data: DataNames(folder: nil, file: "default.store"), redirect: .home)

func appOptions(_ base: GenOptions = homeOptions) -> GenOptions {
    var options = base
    options.runtimeAppFolder = "App"
    options.liveOverride = true
    return options
}

let contentView = """
    import SwiftUI

    struct ContentView: View {
        var body: some View {
            Text("Hello")
                .padding(12)
        }
    }

    """

/// An App file whose `body` is `scenes`, with `members` before it.
func appFile(_ scenes: String, members: String = "") -> String {
    """
    import SwiftUI

    @main
    struct NotesApp: App {
    \(members)    var body: some Scene {
    \(scenes)
        }
    }

    """
}

struct SceneCase: CustomTestStringConvertible, Sendable {
    let name: String
    let app: String
    /// The hooked line(s), as they must read in the copy (trimmed).
    let hooked: [String]
    let root: String?
    var testDescription: String { name }
}

let sceneCases: [SceneCase] = [
    SceneCase(
        name: "WindowGroup with a scene modifier and Settings",
        app: appFile("""
                    WindowGroup {
                        ContentView()
                    }
                    .defaultSize(width: 600, height: 400)

                    Settings {
                        Text("Settings")
                    }
            """),
        hooked: [hookOpen + "ContentView()" + hookClose], root: "ContentView"),
    SceneCase(
        name: "one line",
        app: appFile("        WindowGroup { ContentView() }"),
        hooked: ["WindowGroup { " + hookOpen + "ContentView()" + hookClose + " }"], root: "ContentView"),
    SceneCase(
        name: "Window with a title, an id, and content over several lines with numbers",
        app: appFile("""
                    Window("Notes", id: "main") {
                        ContentView()
                            .frame(minWidth: 380, minHeight: 200)
                    }
            """),
        // The value override rewrites the numbers on the hook's last line first: no text is matched there.
        hooked: [
            hookOpen + "ContentView()",
            ".frame(minWidth: __v(\"App/NotesApp.swift:8:34\", 380), minHeight: __v(\"App/NotesApp.swift:8:50\", 200))" + hookClose,
        ], root: "ContentView"),
    SceneCase(
        name: "an if",
        app: appFile("""
                    WindowGroup {
                        if ProcessInfo.processInfo.arguments.isEmpty {
                            Text("none")
                        } else {
                            ContentView()
                        }
                    }
            """, members: "    let unused = 0\n"),
        hooked: [hookOpen + "if ProcessInfo.processInfo.arguments.isEmpty {", "}", "}" + hookClose], root: nil),
    SceneCase(
        name: "several views",
        app: appFile("""
                    WindowGroup {
                        ContentView()
                        Text("Footer")
                    }
            """),
        hooked: [hookOpen + "ContentView()", "Text(\"Footer\")" + hookClose], root: nil),
    SceneCase(
        name: "a value parameter",
        app: appFile("""
                    WindowGroup(for: String.self) { $title in
                        Text(title ?? "")
                    }
            """),
        hooked: ["WindowGroup(for: String.self) { $title in", hookOpen + "Text(title ?? \"\")" + hookClose], root: "Text"),
    SceneCase(
        name: "a labelled content closure",
        app: appFile("""
                    WindowGroup("Notes", id: "notes", content: {
                        ContentView()
                    })
            """),
        hooked: [hookOpen + "ContentView()" + hookClose], root: "ContentView"),
    SceneCase(
        name: "comments around the content",
        app: appFile("""
                    WindowGroup {
                        // the main window
                        ContentView() // the root
                    }
            """),
        hooked: ["// the main window", hookOpen + "ContentView()" + hookClose + " // the root"], root: "ContentView"),
    SceneCase(
        name: "inside #if, beside a MenuBarExtra",
        app: appFile("""
                    #if os(macOS)
                    WindowGroup {
                        ContentView()
                    }
                    #endif
                    MenuBarExtra("Notes", systemImage: "note") {
                        Text("menu")
                    }
            """),
        hooked: [hookOpen + "ContentView()" + hookClose], root: "ContentView"),
    SceneCase(
        name: "content that ends with #endif",
        app: appFile("""
                    WindowGroup {
                        ContentView()
                        #if DEBUG
                        Text("debug")
                        #endif
                    }
            """),
        // Nothing may follow `#endif` on its line: the hook closes before the closure's `}`.
        hooked: [hookOpen + "ContentView()", "#endif", hookClose.trimmingCharacters(in: .whitespaces) + "}"], root: nil),
    SceneCase(
        name: "content that starts with #if",
        app: appFile("""
                    WindowGroup {
                        #if os(macOS)
                        ContentView()
                        #endif
                    }
            """),
        hooked: [hookOpen + "#if os(macOS)", "#endif", hookClose.trimmingCharacters(in: .whitespaces) + "}"], root: nil),
    SceneCase(
        name: "an explicit return",
        app: appFile("""
                    return WindowGroup {
                        ContentView()
                    }
            """),
        hooked: [hookOpen + "ContentView()" + hookClose], root: "ContentView"),
    SceneCase(
        name: "a delegate, state and an init of its own",
        app: appFile("""
                    WindowGroup {
                        ContentView()
                    }
            """, members: """
                    @NSApplicationDelegateAdaptor(Delegate.self) private var delegate
                    @State private var count = 0

                    init() {
                        print("init")
                    }

            """),
        hooked: [hookOpen + "ContentView()" + hookClose], root: "ContentView"),
]

let delegateFile = "import AppKit\n\nfinal class Delegate: NSObject, NSApplicationDelegate {}\n"

@Suite struct SceneShapeTests {
    @Test(arguments: sceneCases)
    func `the hook wraps the window's content where it is`(c: SceneCase) throws {
        let s = try Scratch(files: ["App/NotesApp.swift": c.app, "App/ContentView.swift": contentView, "App/Delegate.swift": delegateFile])
        _ = try s.pass.all(options: appOptions())
        try expectSameLines(s, app: "App/NotesApp.swift")
        let copy = try s.copied("App/NotesApp.swift")
        let trimmed = lines(copy).map { $0.trimmingCharacters(in: .whitespaces) }
        // The hook's lines, in order, and nowhere else.
        let first = try #require(trimmed.firstIndex(of: c.hooked[0]), "\(copy)")
        #expect(trimmed[first...].contains(c.hooked[c.hooked.count - 1]), "\(copy)")
        #expect(copy.components(separatedBy: "LiveEditRoot(attachesWindow: true)").count == 2)
        // The guard and the reload start, in that order, on the App struct's line.
        let structLine = try #require(lines(copy).first { $0.hasPrefix("struct NotesApp: App {") })
        let guardAt = try #require(structLine.range(of: "private let __liveEditHome: Void"))
        let reloadAt = try #require(structLine.range(of: "LiveEditReload.start()"))
        #expect(guardAt.upperBound < reloadAt.lowerBound)
        // The original file is untouched, and survey names the same root.
        #expect(try s.original("App/NotesApp.swift") == c.app)
        let survey = try s.pass.survey(options: appOptions())
        #expect(survey.refusal == nil)
        let window = try #require(survey.window)
        #expect(survey.scenes[window].root == c.root)
    }

    @Test func `a whole App on one line keeps its line`() throws {
        let app = "import SwiftUI\n@main struct NotesApp: App { var body: some Scene { WindowGroup { ContentView() } } }\n"
        let s = try Scratch(files: ["App/NotesApp.swift": app, "App/ContentView.swift": contentView])
        _ = try s.pass.all(options: appOptions())
        try expectSameLines(s, app: "App/NotesApp.swift")
        let line = lines(try s.copied("App/NotesApp.swift"))[1]
        #expect(line.hasPrefix("@main struct NotesApp: App { private let __liveEditHome"))
        #expect(line.hasSuffix("WindowGroup { " + hookOpen + "ContentView()" + hookClose + " } } }"))
    }

    @Test func `a window of Text alone still gets the runtime its hook needs`() throws {
        let app = appFile("        WindowGroup {\n            Text(\"Hello\")\n        }")
        let s = try Scratch(files: ["App/NotesApp.swift": app])
        let report = try s.pass.all(options: appOptions())
        #expect(report.tagged == 0)
        #expect(report.runtime?.module == "App")
        #expect(try s.copied("App/NotesApp.swift").contains(hookOpen + "Text(\"Hello\")" + hookClose))
    }

    @Test func `with no data there's no guard, only the reload start and the hook`() throws {
        let s = try Scratch(files: ["App/NotesApp.swift": sceneCases[0].app, "App/ContentView.swift": contentView])
        _ = try s.pass.all(options: appOptions(GenOptions(appModule: "App")))
        let copy = try s.copied("App/NotesApp.swift")
        #expect(!copy.contains("__liveEditHome"))
        #expect(copy.contains("struct NotesApp: App { private let __liveEditReload: Void = MainActor.assumeIsolated { LiveEditReload.start() };"))
        #expect(copy.contains(hookClose))
    }

    @Test func `the guard's text: the variable, the real home refused, the exit status and the line`() throws {
        let s = try Scratch(files: ["App/NotesApp.swift": sceneCases[0].app, "App/ContentView.swift": contentView])
        _ = try s.pass.all(options: appOptions())
        let line = try #require(lines(try s.copied("App/NotesApp.swift")).first { $0.hasPrefix("struct NotesApp") })
        #expect(line.contains("ProcessInfo.processInfo.environment[\"LIVE_EDIT_HOME\"] ?? \"\""))
        #expect(line.contains("guard !__leSet.isEmpty, URL(fileURLWithPath: NSHomeDirectory()).resolvingSymlinksInPath().path == __leHome,"))
        #expect(line.contains(".applicationSupportDirectory"))
        #expect(line.contains("let __lePw = getpwuid(getuid()), URL(fileURLWithPath: String(cString: __lePw.pointee.pw_dir)).resolvingSymlinksInPath().path != __leHome"))
        #expect(line.contains("else { print(\"Data redirect not set: this build won't open a data file without the plugin.\"); fflush(nil); exit(78) } }();"))
        #expect(homeVariable == "LIVE_EDIT_HOME")
    }

    @Test func `with entryPoints and the private home, only the guard goes in`() throws {
        let reload = EntryPointSpec(template: "reload-start", file: "App/Delegate.swift", anchor: "final class Delegate: NSObject, NSApplicationDelegate {}")
        let s = try Scratch(files: ["App/NotesApp.swift": sceneCases[0].app, "App/ContentView.swift": contentView, "App/Delegate.swift": delegateFile])
        var options = appOptions()
        options.entryPoints = [reload]
        _ = try s.pass.all(options: options)
        try expectSameLines(s, app: "App/NotesApp.swift")
        let copy = try s.copied("App/NotesApp.swift")
        #expect(copy.contains("struct NotesApp: App { private let __liveEditHome: Void"))
        #expect(!copy.contains("__liveEditReload"))
        #expect(!copy.contains("LiveEditRoot"))
    }

    @Test func `one-file regeneration puts the guard and the hook back`() throws {
        let s = try Scratch(files: ["App/NotesApp.swift": sceneCases[0].app, "App/ContentView.swift": contentView])
        _ = try s.pass.all(options: appOptions())
        let edited = sceneCases[0].app.replacingOccurrences(of: "Text(\"Settings\")", with: "Text(\"Preferences\")")
        try Data(edited.utf8).write(to: s.real.appendingPathComponent("App/NotesApp.swift"))
        let report = try s.pass.one("App/NotesApp.swift", state: try s.pass.loadState())
        #expect(report.wrote)
        let copy = try s.copied("App/NotesApp.swift")
        #expect(copy.contains("Text(\"Preferences\")"))
        #expect(copy.contains("struct NotesApp: App { private let __liveEditHome"))
        #expect(copy.contains(hookOpen + "ContentView()" + hookClose))
        try expectSameLines(s, app: "App/NotesApp.swift")
    }

    @Test func `one-file regeneration keeps the last good copy when the guard can't go back in`() throws {
        let s = try Scratch(files: ["App/NotesApp.swift": sceneCases[0].app, "App/ContentView.swift": contentView])
        _ = try s.pass.all(options: appOptions())
        let before = try s.copied("App/NotesApp.swift")
        let rel = "App/NotesApp.swift"
        let cases = [
            (sceneCases[0].app.replacingOccurrences(of: "WindowGroup {", with: "WindowGroup {{"), "app-unreadable"),
            (sceneCases[0].app.replacingOccurrences(of: "@main\n", with: "\n"), "app-moved"),
            (sceneCases[0].app.replacingOccurrences(of: "    var body", with: "    static func main() {}\n    var body"), "app-own-main"),
        ]
        for (broken, id) in cases {
            try Data(broken.utf8).write(to: s.real.appendingPathComponent(rel))
            let e = try #require(throws: GenError.self) { try s.pass.one(rel, state: try s.pass.loadState()) }
            #expect(e.id == id)
            #expect(try s.copied(rel) == before)
        }
        let unreadable = try #require(throws: GenError.self) {
            try Data(cases[0].0.utf8).write(to: s.real.appendingPathComponent(rel))
            return try s.pass.one(rel, state: try s.pass.loadState())
        }
        #expect(unreadable.message.contains("The app keeps running from the last version that did."))
    }

    @Test func `one-file regeneration refuses an App file renamed, a second @main, or a main() elsewhere`() throws {
        let rel = "App/NotesApp.swift"
        let files = ["App/NotesApp.swift": sceneCases[0].app, "App/ContentView.swift": contentView]
        // Renamed: the old path is gone and the new file has no guard yet.
        var s = try Scratch(files: files)
        _ = try s.pass.all(options: appOptions())
        try FileManager.default.moveItem(at: s.real.appendingPathComponent(rel), to: s.real.appendingPathComponent("App/Renamed.swift"))
        let gone = try #require(throws: GenError.self) { try s.pass.one(rel, state: try s.pass.loadState()) }
        #expect(gone.id == "app-moved")
        #expect(FileManager.default.fileExists(atPath: s.copy.appendingPathComponent(rel).path))
        let renamed = try #require(throws: GenError.self) { try s.pass.one("App/Renamed.swift", state: try s.pass.loadState()) }
        #expect(renamed.id == "app-moved")
        #expect(!FileManager.default.fileExists(atPath: s.copy.appendingPathComponent("App/Renamed.swift").path))
        // A main() for the App, a @main type or a main.swift in another file.
        for (name, text) in [
            ("App/Main.swift", "import SwiftUI\n\nextension Notes.NotesApp {\n    #if DEBUG\n    static func main() {}\n    #endif\n}\n"),
            ("App/Other.swift", "import AppKit\n\n@main\nfinal class Other: NSObject {}\n"),
            ("App/main.swift", "import AppKit\n"),
        ] {
            s = try Scratch(files: files)
            _ = try s.pass.all(options: appOptions())
            try Data(text.utf8).write(to: s.real.appendingPathComponent(name))
            let e = try #require(throws: GenError.self) { try s.pass.one(name, state: try s.pass.loadState()) }
            #expect(e.id == "app-moved", "\(name)")
            #expect(e.message.contains("besides the one in `App/NotesApp.swift`"))
        }
        // Any other file goes through as before.
        s = try Scratch(files: files)
        _ = try s.pass.all(options: appOptions())
        try Data((contentView + "// edited\n").utf8).write(to: s.real.appendingPathComponent("App/ContentView.swift"))
        #expect(try s.pass.one("App/ContentView.swift", state: try s.pass.loadState()).wrote)
    }

    @Test func `the runtime's import goes on the file's own import line, read from the tree`() throws {
        var files = fixture
        files["app/Main/FixtureApp.swift"] = "// Uses import SwiftUI, below\n" + fixtureApp.replacingOccurrences(of: "import SwiftUI\n", with: "import SwiftUI // views\n")
        let s = try Scratch(files: files)
        let report = try s.pass.all(options: GenOptions(appModule: "Main"))
        let runtime = try #require(report.runtime?.module)
        let copy = lines(try s.copied("app/Main/FixtureApp.swift"))
        #expect(copy[0] == "// Uses import SwiftUI, below")
        #expect(copy[1] == "import SwiftUI; import \(runtime) // views")
        #expect(lineCount(try s.copied("app/Main/FixtureApp.swift")) == lineCount(files["app/Main/FixtureApp.swift"]!))
    }
}

@Suite struct AppShapeRefusalTests {
    func refusal(_ files: [String: String], _ options: GenOptions = appOptions()) throws -> GenError? {
        let s = try Scratch(files: files)
        do {
            _ = try s.pass.all(options: options)
            return nil
        } catch let e as GenError {
            // survey says the same, without writing.
            #expect(try s.pass.survey(options: options).refusal?.id == e.id)
            return e
        }
    }

    @Test func `an app started from a delegate or main.swift is refused, with what it starts from`() throws {
        let delegate = "import AppKit\n\n@main\nfinal class AppDelegate: NSObject, NSApplicationDelegate {}\n"
        let e = try refusal(["App/AppDelegate.swift": delegate, "App/ContentView.swift": contentView])
        #expect(e?.id == "no-app")
        #expect(e?.message == "This app starts from `AppDelegate` in `App/AppDelegate.swift`, not from a `@main` SwiftUI App struct, and I need one to keep a run off your real data and to find the window. To edit this app, start it from a SwiftUI App struct marked `@main`.")
        let main = try refusal(["App/main.swift": "import AppKit\nNSApplication.shared.run()\n", "App/ContentView.swift": contentView])
        #expect(main?.id == "no-app")
        #expect(main?.message.contains("starts from `main.swift`") == true)
        let none = try refusal(["App/ContentView.swift": contentView])
        #expect(none?.message == "I found no `@main` SwiftUI App struct in this folder, so I don't know where the app starts. Check that the app's sources are in this folder, and in `scanInclude` if `live-edit.json` has one.")
    }

    @Test func `an App with its own static main is refused, in the struct or in an extension`() throws {
        let inside = appFile("        WindowGroup { ContentView() }", members: "    static func main() { }\n")
        #expect(try refusal(["App/NotesApp.swift": inside, "App/ContentView.swift": contentView])?.id == "app-own-main")
        let ext = "import SwiftUI\n\nextension NotesApp {\n    static func main() {}\n}\n"
        let e = try refusal(["App/NotesApp.swift": sceneCases[0].app, "App/Main.swift": ext, "App/ContentView.swift": contentView])
        #expect(e?.id == "app-own-main")
        #expect(e?.message == "`NotesApp` has its own `static func main()`, which could open data before Swift Live Edit's check runs, so I can't run this app. Remove that `main()` and let SwiftUI start the app, and I can run it.")
        // Inside `#if`, and in an extension that names the module.
        let inIf = appFile("        WindowGroup { ContentView() }", members: "    #if DEBUG\n    static func main() { }\n    #endif\n")
        #expect(try refusal(["App/NotesApp.swift": inIf, "App/ContentView.swift": contentView])?.id == "app-own-main")
        let qualified = "import SwiftUI\n\nextension Notes.NotesApp {\n    static func main() {}\n}\n"
        #expect(try refusal(["App/NotesApp.swift": sceneCases[0].app, "App/Main.swift": qualified, "App/ContentView.swift": contentView])?.id == "app-own-main")
    }

    @Test func `several App structs are refused by name`() throws {
        let other = sceneCases[0].app.replacingOccurrences(of: "NotesApp", with: "OtherApp")
        let e = try refusal(["App/NotesApp.swift": sceneCases[0].app, "Other/OtherApp.swift": other, "App/ContentView.swift": contentView])
        #expect(e?.id == "several-apps")
        #expect(e?.message.contains("`NotesApp` in `App/NotesApp.swift`") == true)
    }

    static let menuScene = "        MenuBarExtra(\"Notes\", systemImage: \"note\") {\n            ContentView()\n        }"
    static let panel = "import AppKit\n\nfinal class Panels {\n    func show() { NSPanel(contentRect: .zero, styleMask: [], backing: .buffered, defer: true).orderFront(nil) }\n}\n"

    @Test func `only a menu bar item, with no window of the app's own, is refused`() throws {
        let menu = appFile(Self.menuScene)
        let e = try refusal(["App/NotesApp.swift": menu, "App/ContentView.swift": contentView])
        #expect(e?.id == "menu-bar-only")
        #expect(e?.message == "`NotesApp` shows only a menu bar item (`MenuBarExtra`, line 6 of `App/NotesApp.swift`), and the code makes no window or panel of its own, so there's no window Swift Live Edit can edit in. Add a `Window` or `WindowGroup` that shows the view you want to edit.")
        let settings = appFile(Self.menuScene + "\n        Settings {\n            Text(\"Settings\")\n        }")
        let two = try refusal(["App/NotesApp.swift": settings, "App/ContentView.swift": contentView])
        #expect(two?.id == "menu-bar-only")
        #expect(two?.message.contains("`App/NotesApp.swift`) and a Settings window, and") == true)
        // A notification name, or a window list, is no window of the app's own.
        let named = "import AppKit\n\nfinal class Watcher {\n    let all = NSApp.windows\n    let name = NSWindow.didBecomeKeyNotification\n}\n"
        #expect(try refusal(["App/NotesApp.swift": menu, "App/ContentView.swift": contentView, "App/Watcher.swift": named])?.id == "menu-bar-only")
    }

    @Test func `a menu bar app with a window or panel of its own, or a scene of its own, is not refused as menu bar only`() throws {
        let menu = appFile(Self.menuScene)
        for made in [
            Self.panel,
            "import AppKit\n\nfinal class Floating<Content>: NSPanel {}\n",
            "import AppKit\n\nfinal class Box: AppKit.NSWindowController {}\n",
            "import AppKit\n\nfunc open() { _ = AppKit.NSWindow.init(contentViewController: NSViewController()) }\n",
            "import AppKit\n\nfinal class Holder {\n    private var panel: NSPanel?\n}\n",
            "import AppKit\n\nfinal class Holder {\n    @IBOutlet var window: NSWindow!\n}\n",
            "func open() { panel = .init(contentRect: .zero, styleMask: [], backing: .buffered, defer: true) }\n",
            "func open() { Bundle.main.loadNibNamed(\"Panel\", owner: nil, topLevelObjects: nil) }\n",
        ] {
            let e = try refusal(["App/NotesApp.swift": menu, "App/ContentView.swift": contentView, "App/Made.swift": made])
            #expect(e?.id == "no-window", "\(made)")
        }
        let none = try refusal(["App/NotesApp.swift": menu, "App/ContentView.swift": contentView, "App/Panels.swift": Self.panel])
        #expect(none?.message == "`NotesApp` has no `WindowGroup` or `Window` of its own to edit (found: ContentView), so I don't know which view to edit. To edit a view the app shows another way, ask Claude to add `entryPoints` for it to `live-edit.json`.")
        let custom = appFile(Self.menuScene + "\n        NotesScene()")
        #expect(try refusal(["App/NotesApp.swift": custom, "App/ContentView.swift": contentView])?.id == "no-window")
        for held in ["mainWindow", "self.mainWindow", "mainWindow.commands { }"] {
            let kept = appFile(Self.menuScene + "\n        \(held)")
            #expect(try refusal(["App/NotesApp.swift": kept, "App/ContentView.swift": contentView])?.id == "no-window", "\(held)")
        }
        // With entry points, someone has said where the window is.
        var entries = appOptions()
        entries.entryPoints = [EntryPointSpec(template: "reload-start", file: "App/ContentView.swift", anchor: "Text(\"Hello\")")]
        #expect(try refusal(["App/NotesApp.swift": menu, "App/ContentView.swift": contentView], entries)?.id != "menu-bar-only")
    }

    @Test func `windows: none, several, a named one, and a name that isn't there`() throws {
        let two = appFile("""
                    WindowGroup {
                        ContentView()
                    }
                    Window("Pinned", id: "pinned") {
                        Text("Pinned")
                    }
            """)
        let several = try refusal(["App/NotesApp.swift": two, "App/ContentView.swift": contentView])
        #expect(several?.id == "several-windows")
        #expect(several?.message == "`NotesApp` has several windows (ContentView, Text). Say which one to edit with `\"window\"` in `live-edit.json`, set to its root view's name.")
        var named = appOptions()
        named.window = "ContentView"
        #expect(try refusal(["App/NotesApp.swift": two, "App/ContentView.swift": contentView], named) == nil)
        named.window = "LibraryView"
        let missing = try refusal(["App/NotesApp.swift": two, "App/ContentView.swift": contentView], named)
        #expect(missing?.id == "window-not-found")
        #expect(missing?.message == "`live-edit.json` names the window `LibraryView`, but `NotesApp`'s windows are ContentView, Text. Update `window` in `live-edit.json`.")
    }

    @Test func `a document app is refused`() throws {
        let doc = appFile("        DocumentGroup(viewing: Doc.self) { file in\n            Text(file.document.text)\n        }")
        let e = try refusal(["App/NotesApp.swift": doc, "App/ContentView.swift": contentView])
        #expect(e?.id == "document-group")
        // Entry points say where the window is, not that the opened files are kept off the real ones.
        var entries = appOptions()
        entries.entryPoints = [EntryPointSpec(template: "reload-start", file: "App/ContentView.swift", anchor: "Text(\"Hello\")")]
        #expect(try refusal(["App/NotesApp.swift": doc, "App/ContentView.swift": contentView], entries)?.id == "document-group")
    }

    @Test func `an app started with NSApplicationMain is refused with its delegate's name`() throws {
        let delegate = "import Cocoa\n\n@NSApplicationMain\nclass AppDelegate: NSObject, NSApplicationDelegate {}\n"
        let e = try refusal(["App/AppDelegate.swift": delegate, "App/ContentView.swift": contentView])
        #expect(e?.id == "no-app")
        #expect(e?.message.hasPrefix("This app starts from `AppDelegate` in `App/AppDelegate.swift`,") == true)
    }

    @Test func `a database a package's tool opens is not the app's`() throws {
        func opens(_ name: String) -> String {
            "import SwiftData\nfunc open\(name)() { _ = ModelConfiguration(\"\(name)\", schema: s) }\n"
        }
        let s = try Scratch(files: [
            "App/NotesApp.swift": sceneCases[0].app, "App/ContentView.swift": contentView,
            "Kit/Sources/seed/main.swift": "print(1)\n", "Kit/Sources/seed/Deep/Seed.swift": opens("Seeded"),
            "Kit/Sources/preview/PreviewApp.swift": sceneCases[0].app.replacingOccurrences(of: "NotesApp", with: "PreviewApp"),
            "Kit/Sources/preview/Store.swift": opens("Previewed"), "Kit/Sources/Library/Store.swift": opens("Linked"),
            "Tool/Sources/main.swift": "print(1)\n", "Tool/Sources/Store.swift": opens("Alone"),
        ])
        var options = appOptions()
        options.packages = ["Kit/Sources/**", "Tool/Sources/**"]
        #expect(try s.pass.survey(options: options).stores.map(\.name) == ["Linked"])
    }

    @Test(arguments: [false, true])
    func `a reload of a package tool's file alone answers as a whole scan does`(privateHome: Bool) throws {
        let opens = "import SwiftData\nlet c = ModelConfiguration(url: URL.temporaryDirectory.appending(path: \"seed.store\"))\n"
        // `Tool`'s `main.swift` is above the folder its database is opened in.
        let s = try Scratch(files: [
            "App/NotesApp.swift": sceneCases[0].app, "Kit/Sources/seed/main.swift": "print(1)\n",
            "Kit/Sources/seed/Deep/Seed.swift": opens, "Tool/Sources/main.swift": "print(1)\n",
            "Tool/Sources/Sub/Seed.swift": opens, "Kit/Sources/Library/Store.swift": "let a = 1\n",
        ])
        var options = homeOptions
        if !privateHome {
            options = GenOptions(
                appModule: "App",
                entryPoints: [EntryPointSpec(template: "dataRedirect", file: "App/NoEntry.swift", anchor: "x", args: [:])],
                data: DataNames(folder: nil, file: "default.store"))
        }
        options.packages = ["Kit/Sources/**", "Tool/Sources/**"]
        let tools = ["Kit/Sources/seed/Deep/Seed.swift", "Tool/Sources/Sub/Seed.swift"]
        for file in tools {
            let report = try s.pass.scan(options: options, only: [file])
            #expect(report.id != "database-outside-home", "\(file)")
        }
        try Data(opens.utf8).write(to: s.real.appendingPathComponent("Kit/Sources/Library/Store.swift"))
        #expect(try s.pass.scan(options: options, only: ["Kit/Sources/Library/Store.swift"]).id == "database-outside-home")
        // A tool the app isn't built from says nothing, as in a whole scan.
        guard !privateHome else { return }
        options.storeInclude = ["App/**", "Kit/Sources/seed/Deep/**"]
        #expect(try s.pass.scan(options: options).id == "database-outside-home")
        #expect(try s.pass.scan(options: options, only: ["Kit/Sources/seed/Deep/Seed.swift"]).id == "database-outside-home")
    }

    @Test func `a local package's own @main or main.swift is not the app's`() throws {
        let other = sceneCases[0].app.replacingOccurrences(of: "NotesApp", with: "PreviewApp")
        let files = [
            "App/NotesApp.swift": sceneCases[0].app, "App/ContentView.swift": contentView,
            "Kit/Sources/Preview/PreviewApp.swift": other, "Kit/Sources/tool/main.swift": "print(1)\n",
        ]
        #expect(try refusal(files)?.id == "several-apps")
        var options = appOptions()
        options.packages = ["Kit/Sources/**"]
        #expect(try refusal(files, options) == nil)
        // A run that regenerates the package's main.swift isn't told the app moved.
        let s = try Scratch(files: files)
        _ = try s.pass.all(options: options)
        _ = try s.pass.one("Kit/Sources/tool/main.swift", state: try s.pass.loadState())
        _ = try s.pass.one("Kit/Sources/Preview/PreviewApp.swift", state: try s.pass.loadState())
        // An app whose only App struct is in a package has no start of its own.
        let only = ["Kit/Sources/Preview/PreviewApp.swift": other, "App/ContentView.swift": contentView]
        #expect(try refusal(only, options)?.id == "no-app")
    }

    @Test func `one way of keeping off the real data, no more and no less`() throws {
        let files = ["App/NotesApp.swift": sceneCases[0].app, "App/ContentView.swift": contentView]
        var both = appOptions()
        both.entryPoints = [EntryPointSpec(template: "dataRedirect", file: "App/ContentView.swift", anchor: "x", args: ["case": "a", "fileName": "b"])]
        #expect(try refusal(files, both)?.id == "redirect-both")
        var neither = appOptions()
        neither.redirect = nil
        #expect(try refusal(files, neither)?.id == "redirect-missing")
        var badWindow = appOptions()
        badWindow.window = "A(); exit(0)"
        let bad = try refusal(files, badWindow)
        #expect(bad?.id == "window-bad")
        #expect(bad?.message == "`window` in `live-edit.json` must be the plain name of the window's root view, such as `LibraryView`, not `A(); exit(0)`.")
    }

    @Test func `an App file that doesn't parse is refused, not copied without its guard`() throws {
        let broken = sceneCases[0].app.replacingOccurrences(of: "ContentView()\n", with: "ContentView(\n")
        let e = try refusal(["App/NotesApp.swift": broken, "App/ContentView.swift": contentView])
        #expect(e?.id == "app-unreadable")
    }

    @Test func `the options read the new keys, and today's without them`() throws {
        let json = #"{"appModule": "App", "entryPoints": [], "redirect": "home", "window": "LibraryView", "data": {"file": "default.store"}}"#
        let options = try JSONDecoder().decode(GenOptions.self, from: Data(json.utf8))
        #expect(options.redirect == .home)
        #expect(options.window == "LibraryView")
        #expect(options.data == DataNames(folder: nil, file: "default.store"))
        let old = try JSONDecoder().decode(GenOptions.self, from: Data(#"{"data": {"folder": "Tidepool", "file": "tidepool.sqlite"}}"#.utf8))
        #expect(old.redirect == nil)
        #expect(old.data?.folder == "Tidepool")
        #expect(throws: (any Error).self) { try JSONDecoder().decode(GenOptions.self, from: Data(#"{"redirect": "elsewhere"}"#.utf8)) }
    }
}

@Suite struct SurveyTests {
    @Test func `survey prints every key, with nulls`() throws {
        let s = try Scratch(files: ["App/NotesApp.swift": sceneCases[0].app, "App/ContentView.swift": contentView])
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        let data = try encoder.encode(try s.pass.survey(options: GenOptions()))
        let json = try #require(try JSONSerialization.jsonObject(with: data) as? [String: Any])
        #expect(Set(json.keys) == [
            "ok", "app", "starts", "scenes", "appGroups", "ownWindows", "window", "refusal", "models", "structs", "stores",
            "fileRefs", "diskUses", "imports", "files", "ms",
        ])
        #expect(json["window"] as? Int == 0)
        #expect(json["refusal"] is NSNull)
        let app = try #require(json["app"] as? [String: Any])
        #expect(app["type"] as? String == "NotesApp" && app["file"] as? String == "App/NotesApp.swift" && app["line"] as? Int == 4 && app["guardLine"] as? Int == 4)
        #expect(app["delegate"] is NSNull && app["ownMain"] as? Bool == false)
        let scenes = try #require(json["scenes"] as? [[String: Any]])
        #expect(scenes.map { $0["kind"] as? String } == ["windowGroup", "settings"])
        #expect(Set(scenes[0].keys) == ["kind", "name", "line", "title", "id", "root", "content"])
        #expect(scenes[0]["content"] as? [String: Int] == ["first": 7, "last": 7])
        #expect(!FileManager.default.fileExists(atPath: s.copy.path))
    }

    @Test func `guardLine is the opening brace's line, where the guard goes`() throws {
        let app = sceneCases[0].app.replacingOccurrences(of: "struct NotesApp: App {", with: "struct NotesApp: App\n{")
        let s = try Scratch(files: ["App/NotesApp.swift": app, "App/ContentView.swift": contentView])
        let survey = try s.pass.survey(options: appOptions())
        #expect(survey.app?.line == 4 && survey.app?.guardLine == 5)
        _ = try s.pass.all(options: appOptions())
        #expect(lines(try s.copied("App/NotesApp.swift"))[4].hasPrefix("{ private let __liveEditHome: Void"))
    }
}

@Suite struct HomeScanTests {
    func scan(_ source: String) throws -> ScanReport {
        let s = try Scratch(files: ["App/Paths.swift": source, "App/NotesApp.swift": sceneCases[0].app])
        return try s.pass.scan(options: homeOptions, only: nil)
    }

    @Test func `Application Support and the data file are fine on the private home folder`() throws {
        let fine = """
            import Foundation
            // getpwuid in a comment, and "/Users/someone" too
            let a = URL.applicationSupportDirectory.appending(path: "default.store")
            let b = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)
            let c = NSHomeDirectory() + "/Library/Application Support"
            let d = ModelConfiguration(groupContainer: .none)
            let e = Window.identifier("main")

            """
        let report = try scan(fine)
        #expect(report.ok)
        #expect(report.matches.isEmpty)
    }

    @Test(arguments: [
        ("let p = getpwuid(getuid())", "home-real-home", 4),
        ("let p = getpwnam(\"dana\")", "home-real-home", 4),
        ("let p = \"/Users/someone/Library/Notes.sqlite\"", "home-users-path", 5),
        ("let p = URL(string: \"file:///Users/someone/x\")", "home-users-path", 5),
        ("let p = ModelConfiguration(schema: s, groupContainer: .identifier(\"group.x\"))", "app-group", 6),
        ("let p = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: \"group.x\")", "app-group", 6),
        ("let p = NSHomeDirectory() + \"/Library/Group Containers/group.x\"", "app-group", 6),
        ("let p = \"\\(String(cString: getpwuid(getuid()).pointee.pw_dir))/x\"", "home-real-home", 4),
        ("let p = \"\\(FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: \"g\")!)\"", "app-group", 6),
        ("let p = ModelConfiguration.GroupContainer.identifier(id)", "app-group", 6),
        ("let p: ModelConfiguration.GroupContainer = .identifier(id)", "app-group", 6),
        ("let p = Store(container: .identifier(\"group.x\"))", "app-group", 6),
    ])
    func `what the private home can't move is refused, by name`(line: String, id: String, kind: Int) throws {
        let report = try scan("import Foundation\n\n\(line)\n")
        #expect(!report.ok)
        #expect(report.id == id)
        #expect(report.matches.map(\.line) == [3])
        #expect(report.matches[0].cases == [kind])
        #expect(report.matches[0].covered == false)
        #expect(report.error?.hasPrefix("`App/Paths.swift` line 3 ") == true)
        if id == "app-group" { #expect(report.error?.contains("reads every `#if` branch") == true) }
    }

    @Test(arguments: [
        ("URL.temporaryDirectory.appending(path: \"notes.store\")", "the temporary folder"),
        ("URL(filePath: \"/Users/Shared/notes.store\")", "`/Users/Shared/notes.store`"),
        ("URL(filePath: \"/Volumes/Data/notes.store\")", "`/Volumes/Data/notes.store`"),
        ("URL(filePath: NSTemporaryDirectory() + \"notes.store\")", "the temporary folder"),
        ("URL(filePath: \"\\(NSTemporaryDirectory())notes.store\")", "the temporary folder"),
        ("URL(filePath: FileManager.default.temporaryDirectory.path + \"notes.store\")", "the temporary folder"),
    ])
    func `a database outside the home folder is refused`(url: String, place: String) throws {
        let report = try scan("import SwiftData\n\nlet c = ModelConfiguration(url: \(url))\n")
        #expect(report.id == "database-outside-home")
        #expect(report.error?.contains("(`App/Paths.swift` line 3, in \(place))") == true)
    }

    private static let temporary = "URL.temporaryDirectory.appending(path: \"t.sqlite\")"
    private static let opened = "func open() throws { _ = try DatabaseQueue(path: url.path) }"

    /// Assignments to something else with the same name: the member is still read.
    @Test(arguments: [
        "func export(to folder: URL) { var url = folder; url.append(path: \"x.csv\") }",
        "func export(url: inout URL) { url.append(path: \"x.csv\") }",
        "func export() { if var url = last { url.append(path: \"x.csv\") } }",
        "func export() { guard var url = last else { return }; url.append(path: \"x.csv\") }",
        "func export() { items.forEach { url in var copy = url; copy = url } ; for var url in items { url.append(path: \"x\") } }",
        "struct Export { var url = URL(filePath: \"a\")\n mutating func go(to: URL) { url = to; self.url = to } }",
    ])
    func `another name's reassignment doesn't hide a database`(other: String) throws {
        let report = try scan("import GRDB\nstruct Store {\n  var url = \(Self.temporary)\n  \(Self.opened)\n  \(other)\n}\n")
        #expect(report.id == "database-outside-home")
    }

    /// The member itself can be changed: what it is when opened isn't told.
    @Test(arguments: [
        "  func move(to other: URL) { url = other }\n}\n",
        "  mutating func move(to url: URL) { self.url = url }\n}\n",
        "  mutating func move() { url.append(path: \"y\") }\n}\n",
        "}\nextension Store { mutating func move(to other: URL) { url = other } }\n",
        "  mutating func move() { swap(&url, &spare) }\n}\n",
        "  mutating func use(_ s: Source) { switch s { case .url(let picked): url = picked\n default: break } }\n}\n",
        "  mutating func use(_ s: Source) { if case .url(let picked) = s { url = picked } }\n}\n",
        "  mutating func use(_ s: [Source]) { for case Source.url(let picked) in s { url = picked } }\n}\n",
        "  mutating func use(_ s: Source) { guard case .file(url: let picked) = s else { return }; url = picked }\n}\n",
    ])
    func `a database whose own name is reassigned isn't read`(rest: String) throws {
        let report = try scan("import GRDB\nstruct Store {\n  var url = \(Self.temporary)\n  \(Self.opened)\n\(rest)")
        #expect(report.ok)
    }

    @Test func `a case's name in a loop doesn't bind it, and a global doesn't hide an extension's reassignment`() throws {
        let looped = try scan("""
            import GRDB
            let url = URL.temporaryDirectory.appending(path: "t.sqlite")
            func open(_ s: [Source]) throws { for case .url(let n) in s { _ = try DatabaseQueue(path: url.path) } }

            """)
        #expect(looped.id == "database-outside-home")
        let extended = try scan("""
            import GRDB
            var url = URL(filePath: "a")
            struct Store {
              var url = URL.temporaryDirectory.appending(path: "t.sqlite")
              \(Self.opened)
            }
            extension Store { mutating func move(to other: URL) { url = other } }

            """)
        #expect(extended.ok)
    }

    @Test func `a local database path isn't hidden by another function's local`() throws {
        let report = try scan("""
            import GRDB
            func open() throws {
              var url = URL.temporaryDirectory.appending(path: "t.sqlite")
              _ = try DatabaseQueue(path: url.path)
            }
            func export(to folder: URL) { var url = folder; url.append(path: "x.csv") }

            """)
        #expect(report.id == "database-outside-home")
    }

    @Test func `an App Group is still reported before a database outside the home folder`() throws {
        let report = try scan("""
            import SwiftData
            let c = ModelConfiguration(url: URL.temporaryDirectory.appending(path: "notes.store"))
            let g = ModelConfiguration(groupContainer: .identifier("group.x"))

            """)
        #expect(report.id == "app-group")
    }

    @Test func `survey lists App Groups found in the code`() throws {
        let s = try Scratch(files: [
            "App/NotesApp.swift": sceneCases[0].app,
            "App/Store.swift": "let c = ModelConfiguration(groupContainer: .identifier(\"group.x\"))\n",
        ])
        let groups = try s.pass.survey(options: GenOptions()).appGroups
        #expect(groups.map(\.file) == ["App/Store.swift"])
        #expect(groups.map(\.line) == [1])
    }
}

// MARK: Step 2's sample app and its variants, made by `tests/helper/sample_app.py`

let repoRoot = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()

/// The sample app as `variant` (nil: as it is), in a fresh git repository.
func sampleApp(_ variant: String?) throws -> Scratch {
    let s = try Scratch(files: [:])
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/usr/bin/env")
    let arg = variant.map { "'\($0)'" } ?? "None"
    p.arguments = [
        "python3", "-I", "-c",
        "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import sample_app; sample_app.make(\(arg), Path(sys.argv[2]))",
        repoRoot.appendingPathComponent("tests/helper").path, s.real.path,
    ]
    try? FileManager.default.removeItem(at: s.real)
    try p.run()
    p.waitUntilExit()
    guard p.terminationStatus == 0 else { throw GenError("sample", "sample_app.make(\(arg)) failed") }
    try Scratch.git(["init", "-q"], in: s.real)
    try Scratch.git(["add", "-A"], in: s.real)
    return s
}

struct VariantCase: CustomTestStringConvertible, Sendable {
    let variant: String?
    let window: String?
    /// Nil: `all` places the guard and the hook. Otherwise the refusal's id, from `all` or from the scan.
    let refused: String?
    var testDescription: String { (variant ?? "plain") + (window.map { " with window \($0)" } ?? "") }
}

let sampleOptions: GenOptions = {
    var o = GenOptions(appModule: "Ordinary", data: DataNames(folder: nil, file: "default.store"), redirect: .home)
    o.runtimeAppFolder = "Ordinary"
    o.liveOverride = true
    return o
}()

@Suite struct SampleAppVariantTests {
    @Test(arguments: [
        VariantCase(variant: nil, window: nil, refused: nil),
        VariantCase(variant: "sandbox-off", window: nil, refused: nil),
        VariantCase(variant: "core-data", window: nil, refused: nil),
        VariantCase(variant: "two-windows", window: nil, refused: "several-windows"),
        VariantCase(variant: "two-windows", window: "ContentView", refused: nil),
        VariantCase(variant: "two-windows", window: "PinnedNotesView", refused: nil),
        VariantCase(variant: "app-group", window: nil, refused: "app-group"),
        VariantCase(variant: "document-group", window: nil, refused: "document-group"),
        VariantCase(variant: "menu-bar-only", window: nil, refused: "menu-bar-only"),
        VariantCase(variant: "custom-panel", window: nil, refused: "no-window"),
    ])
    func `each variant is hooked or refused, and no line moves`(c: VariantCase) throws {
        let s = try sampleApp(c.variant)
        let app = "Ordinary/OrdinaryApp.swift"
        var options = sampleOptions
        options.window = c.window
        let scan = try s.pass.scan(options: options, only: nil)
        do {
            _ = try s.pass.all(options: options)
            #expect(scan.ok || c.refused == scan.id, "scan: \(scan.error ?? "")")
            #expect(c.refused == nil || c.refused == scan.id)
        } catch let e as GenError {
            #expect(c.refused == e.id, "\(e.message)")
            return
        }
        if c.refused != nil { return }
        try expectSameLines(s, app: app)
        let copy = try s.copied(app)
        #expect(copy.contains("struct OrdinaryApp: App { private let __liveEditHome: Void"))
        #expect(copy.components(separatedBy: hookClose).count == 2)
        let root = c.window ?? "ContentView"
        #expect(copy.contains(hookOpen + root + "()" + hookClose))
    }

    @Test func `the custom panel with its own entries and the private home gets the guard only`() throws {
        let s = try sampleApp("custom-panel")
        var options = sampleOptions
        options.entryPoints = [
            EntryPointSpec(template: "reload-start", file: "Ordinary/AppDelegate.swift", anchor: "let panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 560, height: 380),"),
            EntryPointSpec(template: "attach-window", file: "Ordinary/AppDelegate.swift", anchor: "panel.makeKeyAndOrderFront(nil)", args: ["window": "panel"]),
        ]
        #expect(try s.pass.scan(options: options, only: nil).ok)
        _ = try s.pass.all(options: options)
        try expectSameLines(s, app: "Ordinary/OrdinaryApp.swift")
        let copy = try s.copied("Ordinary/OrdinaryApp.swift")
        #expect(copy.contains("struct OrdinaryApp: App { private let __liveEditHome: Void"))
        #expect(!copy.contains("__liveEditReload") && !copy.contains("LiveEditRoot"))
        #expect(try s.copied("Ordinary/AppDelegate.swift").contains("LiveEditReload.start(); let panel = NSPanel("))
        #expect(!Parser.parse(source: try s.copied("Ordinary/AppDelegate.swift")).hasError)
    }
}
