import Foundation
import Testing
@testable import LiveEditGenCore

// Plan 4 step 10: what Maccy needs. A data file held in a stored property, and an app with no local package, whose views
// all live in the app target. Fixtures shaped like Maccy's files, not copied from them.

let storageFile = """
    import Foundation
    import SwiftData

    @MainActor
    class Storage {
      private let url = URL.applicationSupportDirectory.appending(path: "Notes/Store.sqlite")

      init() {
        _ = url
      }
    }

    """

let storageRedirect = EntryPointSpec(
    template: "dataRedirectInit", file: "Notes/Storage.swift",
    anchor: "private let url = URL.applicationSupportDirectory.appending(path: \"Notes/Store.sqlite\")",
    args: ["file": "Store.sqlite"])

let notesView = """
    import SwiftUI

    struct ContentView: View {
      var body: some View {
        Text("Hello")
          .padding(8)
      }
    }

    """

@Suite struct DataRedirectInitTests {
    @Test func `the redirect goes in front of the initializer, on the same line, and fails closed`() throws {
        let s = try Scratch(files: ["Notes/Storage.swift": storageFile])
        _ = try s.pass.all(options: GenOptions(appModule: "Notes", entryPoints: [storageRedirect]))
        #expect(try s.original("Notes/Storage.swift") == storageFile)
        let lines = try s.copied("Notes/Storage.swift").split(separator: "\n", omittingEmptySubsequences: false)
        #expect(lines.count == storageFile.split(separator: "\n", omittingEmptySubsequences: false).count)
        let line = String(lines[5])
        #expect(line.hasPrefix("  private let url = { () -> URL? in guard let __leDir = ProcessInfo.processInfo.environment[\"LIVE_EDIT_DATA_DIR\"] else {"))
        #expect(line.contains("exit(78)"))
        // A real-data run without the plugin-built real folder fails closed too: never the app's own (plain) path.
        #expect(line.contains("if __leDir == \"live-edit:real-data\" { guard let __leReal = ProcessInfo.processInfo.environment[\"LIVE_EDIT_REAL_FOLDER\"] else {"))
        #expect(line.components(separatedBy: "exit(78)").count == 3)
        #expect(line.hasSuffix("}() ?? URL.applicationSupportDirectory.appending(path: \"Notes/Store.sqlite\")"))
        #expect(!lines.contains { $0.contains("import Notes") })  // no runtime import for a redirect
    }

    @Test func `the scan counts the property as covered`() throws {
        let s = try Scratch(files: ["Notes/Storage.swift": storageFile])
        let report = try s.pass.scan(options: GenOptions(
            appModule: "Notes", entryPoints: [storageRedirect], data: DataNames(folder: "Notes", file: "Store.sqlite")), only: nil)
        #expect(report.ok)
        #expect(!report.matches.isEmpty)
        #expect(report.matches.allSatisfy { $0.covered })
    }

    @Test(arguments: [
        EntryPointSpec(template: "dataRedirectInit", file: "a.swift", anchor: "private let url: URL"),
        EntryPointSpec(template: "dataRedirectInit", file: "a.swift", anchor: "let url = x"),
        EntryPointSpec(template: "dataRedirectInit", file: "a.swift", anchor: "let url = x", args: ["file": "a\"); exit(0"]),
    ])
    func `bad entries are refused`(entry: EntryPointSpec) {
        #expect(throws: GenError.self) { try validate(entry) }
    }

    @Test func `a changed anchor refuses as the redirect`() throws {
        let s = try Scratch(files: ["Notes/Storage.swift": storageFile])
        var moved = storageRedirect
        moved.anchor = "private let url = URL.applicationSupportDirectory"
        #expect {
            try s.pass.all(options: GenOptions(appModule: "Notes", entryPoints: [moved]))
        } throws: { ($0 as? GenError)?.id == "redirect-anchor-changed" }
    }
}

@Suite struct RuntimeInAppTargetTests {
    @Test func `with no local package the runtime goes into the app target, and the app's files import nothing`() throws {
        let s = try Scratch(files: ["Notes/ContentView.swift": notesView, "Notes/NotesApp.swift": fixtureApp])
        var options = GenOptions(appModule: "Notes")
        options.runtimeAppFolder = "Notes"
        let report = try s.pass.all(options: options)
        #expect(report.runtime?.module == "Notes")
        #expect(report.runtime?.folder == "Notes/LiveEditRuntime")
        let copy = try s.copied("Notes/ContentView.swift")
        #expect(!copy.contains("import Notes"))
        #expect(copy.contains("__"))  // tagged
    }

    @Test func `without the app folder it still refuses, as before`() throws {
        let s = try Scratch(files: ["Notes/ContentView.swift": notesView, "Notes/NotesApp.swift": fixtureApp])
        #expect { try s.pass.all(options: GenOptions(appModule: "Notes")) } throws: { ($0 as? GenError)?.id == "runtime-module" }
    }
}

@Suite struct ScanWebAddressTests {
    @Test func `a web address naming the data folder is not a data path, a file URL still is`() throws {
        let about = "import Foundation\nlet site = \"https://github.com/someone/Notes\"\nlet local = \"file:///tmp/Notes/x\"\n"
        let s = try Scratch(files: ["Notes/About.swift": about])
        let report = try s.pass.scan(options: GenOptions(
            appModule: "Notes", entryPoints: [storageRedirect], data: DataNames(folder: "Notes", file: "Store.sqlite")), only: nil)
        #expect(report.matches.map(\.line) == [3])
    }
}

@Suite struct SecondAppShapeTests {
    @Test func `a view named through an imported module is left unwrapped, its children are tagged`() throws {
        let pane = "import SwiftUI\nimport Settings\n\nstruct Pane: View {\n  var body: some View {\n    Settings.Container(contentWidth: 650) {\n      Text(\"a\")\n    }\n  }\n}\n"
        let s = try Scratch(files: ["Notes/Pane.swift": pane, "Notes/NotesApp.swift": fixtureApp])
        var options = GenOptions(appModule: "Notes")
        options.runtimeAppFolder = "Notes"
        _ = try s.pass.all(options: options)
        let copy = try s.copied("Notes/Pane.swift")
        #expect(!copy.contains("__src(Settings.Container"))
        #expect(copy.contains("__src(Text("))
    }

    @Test func `an if-expression token stays as written`() throws {
        let popup = "import SwiftUI\n\nenum Popup {\n  static let a: CGFloat = 1\n  static let b: CGFloat = 2\n  static let c: CGFloat = 3\n  static let corner: CGFloat = if #available(macOS 26.0, *) {\n    7\n  } else {\n    4\n  }\n}\n"
        let s = try Scratch(files: ["Notes/Popup.swift": popup, "Notes/ContentView.swift": notesView, "Notes/NotesApp.swift": fixtureApp])
        var options = GenOptions(appModule: "Notes")
        options.runtimeAppFolder = "Notes"
        options.liveOverride = true
        _ = try s.pass.all(options: options)
        let copy = try s.copied("Notes/Popup.swift")
        #expect(copy.contains("static let corner: CGFloat = if #available"))
        #expect(copy.contains("static var a: CGFloat { __v("))
    }
}
