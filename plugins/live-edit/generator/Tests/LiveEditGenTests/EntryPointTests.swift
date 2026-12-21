import Foundation
import Testing
@testable import LiveEditGenCore

let databaseFile = """
    import Foundation

    enum DatabaseFile: String {
        case real = "tidepool.sqlite"
        case seed = "tidepool-seed.sqlite"

        var url: URL {
            return URL.applicationSupportDirectory.appending(path: "Tidepool/\\(rawValue)")
        }
    }

    """

let redirect = EntryPointSpec(
    template: "dataRedirect", file: "app/Main/DatabaseFile.swift", anchor: "var url: URL {",
    args: ["case": "real", "fileName": "rawValue"])

func dataFixture(extra: [String: String] = [:]) -> [String: String] {
    var files = fixture
    files["app/Main/DatabaseFile.swift"] = databaseFile
    for (k, v) in extra { files[k] = v }
    return files
}

@Suite struct EntryPointTests {
    @Test func `the redirect line is in the copy only, on the anchor's line, and fails closed`() throws {
        let s = try Scratch(files: dataFixture())
        _ = try s.pass.all(options: GenOptions(appModule: "Main", entryPoints: [redirect]))
        let real = try s.original("app/Main/DatabaseFile.swift")
        let copy = try s.copied("app/Main/DatabaseFile.swift")
        #expect(real == databaseFile)
        #expect(copy.split(separator: "\n", omittingEmptySubsequences: false).count
            == real.split(separator: "\n", omittingEmptySubsequences: false).count)
        let line = copy.split(separator: "\n", omittingEmptySubsequences: false)[6]
        #expect(line.hasPrefix("    var url: URL { if self == .real { guard let __leDir = ProcessInfo.processInfo.environment[\"LIVE_EDIT_DATA_DIR\"] else {"))
        #expect(line.contains("print(\"Data redirect not set: this build won't open a data file without the plugin.\"); fflush(stdout); exit(78)"))
        #expect(line.contains("if __leDir != \"live-edit:real-data\""))
    }

    @Test func `a changed anchor refuses by name`() throws {
        let s = try Scratch(files: dataFixture())
        var moved = redirect
        moved.anchor = "var url: URL? {"
        #expect {
            try s.pass.all(options: GenOptions(appModule: "Main", entryPoints: [moved]))
        } throws: { error in
            let e = error as? GenError
            return e?.id == "redirect-anchor-changed"
                && e?.message
                    == "The line `var url: URL? {` in `app/Main/DatabaseFile.swift` isn't there any more, so I can't keep this run off your real data. Nothing was started. Update the `dataRedirect` entry in `live-edit.json`."
        }
    }

    @Test func `an entry that isn't a redirect says the same way what to update`() {
        let e = anchorChanged(EntryPointSpec(template: "attach-window", file: "app/Main/App.swift", anchor: "window.show()"))
        #expect(e.id == "anchor-changed")
        #expect(e.message
            == "The line `window.show()` in `app/Main/App.swift` isn't there any more, so I can't attach the inspector to the window. Nothing was started. Update the `attach-window` entry in `live-edit.json`.")
    }

    @Test func `a duplicated anchor line is refused too`() throws {
        let doubled = databaseFile.replacingOccurrences(of: "    }\n}", with: "    }\n    var url: URL {\n        URL(fileURLWithPath: \"/\")\n    }\n}")
        let s = try Scratch(files: dataFixture(extra: ["app/Main/DatabaseFile.swift": doubled]))
        #expect(throws: GenError.self) { try s.pass.all(options: GenOptions(appModule: "Main", entryPoints: [redirect])) }
    }

    @Test(arguments: [
        EntryPointSpec(template: "runScript", file: "a.swift", anchor: "x"),
        EntryPointSpec(template: "dataRedirect", file: "a.swift", anchor: "x", args: ["case": "real"]),
        EntryPointSpec(template: "dataRedirect", file: "a.swift", anchor: "x", args: ["case": "real); exit(0", "fileName": "rawValue"]),
        EntryPointSpec(template: "root-id", file: "a.swift", anchor: "Text(\"x\")"),
        EntryPointSpec(template: "attach-window", file: "a.swift", anchor: "x", args: ["window": "w", "tabs": "t"]),
    ])
    func `bad entries are refused`(entry: EntryPointSpec) {
        #expect(throws: GenError.self) { try validate(entry) }
    }

    @Test func `runtime templates add the runtime import on the first import line`() throws {
        let panel = "import AppKit\nimport SwiftUI\n\nfinal class P {\n    func make() {\n        let host = NSHostingView(rootView: Text(\"a\"))\n        _ = host\n    }\n}\n"
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Panel.swift": panel]))
        let entry = EntryPointSpec(template: "reload-start", file: "app/Main/Panel.swift", anchor: "let host = NSHostingView(rootView: Text(\"a\"))")
        _ = try s.pass.all(options: GenOptions(appModule: "Main", entryPoints: [entry]))
        let copy = try s.copied("app/Main/Panel.swift").split(separator: "\n", omittingEmptySubsequences: false)
        #expect(copy[0] == "import AppKit; import DS")
        #expect(copy[5] == "        LiveEditReload.start(); let host = NSHostingView(rootView: Text(\"a\"))")
    }
}

@Suite struct ImplicitReturnTests {
    @Test func `a single-expression getter gets an explicit return under the redirect`() throws {
        let source = "import Foundation\nenum StoreFile: String {\n    case main = \"notes.sqlite\"\n    var url: URL {\n        URL.applicationSupportDirectory.appending(path: \"Notes/\\(rawValue)\")\n    }\n}\n"
        let s = try Scratch(files: ["app/Main/StoreFile.swift": source])
        let entry = EntryPointSpec(template: "dataRedirect", file: "app/Main/StoreFile.swift", anchor: "var url: URL {",
                                   args: ["case": "main", "fileName": "rawValue"])
        _ = try s.pass.all(options: GenOptions(appModule: "Main", entryPoints: [entry]))
        let copy = try s.copied("app/Main/StoreFile.swift").split(separator: "\n", omittingEmptySubsequences: false)
        #expect(copy[4] == "        return URL.applicationSupportDirectory.appending(path: \"Notes/\\(rawValue)\")")
        #expect(copy.count == source.split(separator: "\n", omittingEmptySubsequences: false).count)
    }
}

@Suite struct ScanTests {
    let names = DataNames(folder: "Tidepool", file: "tidepool.sqlite")

    @Test func `the declared places are covered by the redirect entry`() throws {
        let s = try Scratch(files: dataFixture())
        let report = try s.pass.scan(options: GenOptions(appModule: "Main", entryPoints: [redirect], data: names))
        #expect(report.ok)
        #expect(report.matches.map(\.line) == [4, 8])
        #expect(report.matches.map(\.cases) == [[3], [1, 2]])
    }

    @Test func `a second place in another file is redirect-uncovered`() throws {
        let other = "import Foundation\nlet logs = URL.applicationSupportDirectory.appending(path: \"Tidepool/logs\")\n"
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Logs.swift": other]))
        let report = try s.pass.scan(options: GenOptions(appModule: "Main", entryPoints: [redirect], data: names))
        #expect(!report.ok)
        #expect(report.id == "redirect-uncovered")
        #expect(report.error == "`app/Main/Logs.swift` also builds a path in Application Support, and no `dataRedirect` entry covers it, so I can't keep this run off your real data. Ask Claude to add it.")
    }

    @Test func `a changed anchor is named by the scan, not reported as an uncovered path`() throws {
        let moved = databaseFile.replacingOccurrences(of: "    var url: URL {", with: "    var url: URL  {")
        let s = try Scratch(files: dataFixture(extra: ["app/Main/DatabaseFile.swift": moved]))
        let report = try s.pass.scan(options: GenOptions(appModule: "Main", entryPoints: [redirect], data: names))
        #expect(!report.ok)
        #expect(report.id == "redirect-anchor-changed")
        #expect(report.error == "The line `var url: URL {` in `app/Main/DatabaseFile.swift` isn't there any more, so I can't keep this run off your real data. Nothing was started. Update the `dataRedirect` entry in `live-edit.json`.")
    }

    @Test func `a changed anchor is named even when its file has no data path left`() throws {
        let s = try Scratch(files: dataFixture(extra: ["app/Main/DatabaseFile.swift": "struct DatabaseFile {}\n"]))
        let report = try s.pass.scan(options: GenOptions(appModule: "Main", entryPoints: [redirect], data: names))
        #expect(!report.ok)
        #expect(report.id == "redirect-anchor-changed")
    }

    @Test func `the file name elsewhere is redirect-uncovered-name; a comment or a bare folder name is not a match`() throws {
        let other = "// lives in Application Support/Tidepool/tidepool.sqlite\nlet a = \"Tidepool\"\nlet b = \"tidepool.sqlite\"\n"
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Names.swift": other]))
        let report = try s.pass.scan(options: GenOptions(appModule: "Main", entryPoints: [redirect], data: names))
        #expect(report.id == "redirect-uncovered-name")
        #expect(report.matches.filter { $0.file == "app/Main/Names.swift" }.map(\.line) == [3])
    }

    @Test(arguments: [
        ("URL.temporaryDirectory.appending(path: \"cache.sqlite\")", "the temporary folder"),
        ("URL(filePath: \"/Users/Shared/team.sqlite\")", "`/Users/Shared/team.sqlite`"),
    ])
    func `a second database outside the home folder isn't moved by the redirect`(url: String, place: String) throws {
        let other = "import SwiftData\nlet c = ModelConfiguration(url: \(url))\n"
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Other.swift": other]))
        let options = GenOptions(appModule: "Main", entryPoints: [redirect], data: names)
        let report = try s.pass.scan(options: options)
        #expect(report.id == "database-outside-home")
        #expect(report.error == "The code keeps a database outside your home folder (`app/Main/Other.swift` line 2, in \(place)). The `dataRedirect` entries only move your data file, not this one, so a run could change the real file, and I can't run this app. Keep the database in Application Support, with a `dataRedirect` entry for it, and I can.")
        // and on a reload of that file alone
        #expect(try s.pass.scan(options: options, only: ["app/Main/Other.swift"]).id == "database-outside-home")
    }

    @Test func `a database outside the home folder in code the app doesn't build refuses nothing`() throws {
        let other = "import SwiftData\nlet c = ModelConfiguration(url: URL.temporaryDirectory.appending(path: \"t.sqlite\"))\n"
        let s = try Scratch(files: dataFixture(extra: ["Kit/Sources/TestSupport/Temp.swift": other]))
        var options = GenOptions(appModule: "Main", entryPoints: [redirect], data: names)
        #expect(try s.pass.scan(options: options).id == "database-outside-home")
        options.storeInclude = ["app/**"]
        #expect(try s.pass.scan(options: options).ok)
    }

    @Test(arguments: [
        (
            "dataRedirectInit", "static let url = URL.temporaryDirectory.appending(path: \"tidepool.sqlite\")",
            "struct Store {\n    static let url = URL.temporaryDirectory.appending(path: \"tidepool.sqlite\")\n    func open() throws { _ = try DatabaseQueue(path: Store.url.path) }\n}\n"
        ),
        (
            "dataRedirect", "var url: URL {",
            "enum Store: String {\n    case real\n    var url: URL {\n        URL(filePath: \"/Users/Shared/tidepool.sqlite\")\n    }\n    func open() throws { _ = try DatabaseQueue(path: url.path) }\n}\n"
        ),
        (
            "dataRedirect", "var url: URL {",
            "enum Store: String {\n    case real\n}\nextension Store {\n    var url: URL {\n        URL(filePath: \"/Users/Shared/tidepool.sqlite\")\n    }\n    func open() throws { _ = try DatabaseQueue(path: url.path) }\n}\n"
        ),
        (
            "dataRedirectInit", "description.url = URL(filePath: \"/Users/Shared/tidepool.sqlite\")",
            "import CoreData\nfunc load(_ description: NSPersistentStoreDescription) {\n    description.url = URL(filePath: \"/Users/Shared/tidepool.sqlite\")\n}\n"
        ),
        (
            "dataRedirectInit", "guard let url = Optional(URL(filePath: \"/Users/Shared/tidepool.sqlite\")) else { return }",
            "func open() throws {\n    guard let url = Optional(URL(filePath: \"/Users/Shared/tidepool.sqlite\")) else { return }\n    _ = try DatabaseQueue(path: url.path)\n}\n"
        ),
    ])
    func `a store the entry itself redirects is not refused`(template: String, anchor: String, source: String) throws {
        let args = template == "dataRedirectInit" ? ["file": "tidepool.sqlite"] : ["case": "real", "fileName": "rawValue"]
        let entry = EntryPointSpec(template: template, file: "app/Main/Store.swift", anchor: anchor, args: args)
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Store.swift": source]))
        #expect(try s.pass.scan(options: GenOptions(appModule: "Main", entryPoints: [redirect, entry], data: names)).ok)
        // A second store no entry redirects is still refused, and the covered one isn't named.
        let other = "let shared = try DatabaseQueue(path: \"/Users/Shared/team.sqlite\")\n"
        try Data((source + other).utf8).write(to: s.real.appendingPathComponent("app/Main/Store.swift"))
        let report = try s.pass.scan(options: GenOptions(appModule: "Main", entryPoints: [redirect, entry], data: names))
        #expect(report.id == "database-outside-home")
        #expect(report.error?.components(separatedBy: " line ").count == 2)
    }

    @Test(arguments: ["case main, team", "case main\n    #if DEBUG\n    case team\n    #endif"])
    func `a getter redirected for one case of several still opens its own place`(cases: String) throws {
        let source = "enum Store {\n    \(cases)\n    var url: URL {\n        URL(filePath: \"/Users/Shared/tidepool.sqlite\")\n"
            + "    }\n    func open() throws { _ = try DatabaseQueue(path: url.path) }\n}\n"
        let entry = EntryPointSpec(
            template: "dataRedirect", file: "app/Main/Store.swift", anchor: "var url: URL {",
            args: ["case": "main", "fileName": "rawValue"])
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Store.swift": source]))
        let options = GenOptions(appModule: "Main", entryPoints: [redirect, entry], data: names)
        #expect(try s.pass.scan(options: options).id == "database-outside-home")
    }

    @Test(arguments: [false, true])
    func `a second assignment on the redirected line keeps its own value`(member: Bool) throws {
        let line = "let url = URL.temporaryDirectory.appending(path: \"tidepool.sqlite\"), "
            + "other = URL(filePath: \"/Users/Shared/team.sqlite\")"
        let opened = "\(line)\nfunc open() throws { _ = try DatabaseQueue(path: other.path) }\n"
        let source = member ? "struct Store {\n\(opened)}\n" : opened
        let entry = EntryPointSpec(
            template: "dataRedirectInit", file: "app/Main/Store.swift", anchor: line, args: ["file": "tidepool.sqlite"])
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Store.swift": source]))
        let options = GenOptions(appModule: "Main", entryPoints: [redirect, entry], data: names)
        #expect(try s.pass.scan(options: options).id == "database-outside-home")
    }

    @Test func `linked code outside the scan's folders is asked about databases, and nothing else`() throws {
        let other = "import SwiftData\nlet c = ModelConfiguration(url: URL.temporaryDirectory.appending(path: \"t.sqlite\"))\n"
        let paths = "import Foundation\nlet logs = URL.applicationSupportDirectory.appending(path: \"Tidepool/logs\")\n"
        let s = try Scratch(files: dataFixture(extra: ["Kit/Code/Paths.swift": paths]))
        var options = GenOptions(appModule: "Main", entryPoints: [redirect], data: names)
        options.scanInclude = ["app/**"]
        options.storeInclude = ["app/**", "Kit/Code/**"]
        #expect(try s.pass.scan(options: options).ok)
        try Data(other.utf8).write(to: s.real.appendingPathComponent("Kit/Code/Store.swift"))
        #expect(try s.pass.scan(options: options).id == "database-outside-home")
        #expect(try s.pass.scan(options: options, only: ["Kit/Code/Store.swift"]).id == "database-outside-home")
    }

    @Test func `a batch scan looks only at its files`() throws {
        let other = "import Foundation\nlet logs = URL.applicationSupportDirectory.appending(path: \"Tidepool/logs\")\n"
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Logs.swift": other, "app/Main/Plain.swift": "let x = 1\n"]))
        let options = GenOptions(appModule: "Main", entryPoints: [redirect], data: names)
        let plain = try s.pass.scan(options: options, only: ["app/Main/Plain.swift"])
        #expect(plain.ok)
        #expect(plain.files == 1)
        let bad = try s.pass.scan(options: options, only: ["app/Main/Plain.swift", "app/Main/Logs.swift", "app/Main/Gone.swift"])
        #expect(bad.id == "redirect-uncovered")
        #expect(bad.files == 3)
    }

    @Test func `tests are not scanned`() throws {
        let other = "let x = \"Tidepool/tidepool.sqlite\"\n"
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Tests/T.swift": other]))
        #expect(try s.pass.scan(options: GenOptions(appModule: "Main", entryPoints: [redirect], data: names)).ok)
    }
}
