import Foundation
import Testing
@testable import LiveEditGenCore

// Under `dataRedirect`, a second database inside the home folder that no entry moves is refused, as one outside it
// already was (plan 10 step 10). The private home folder (`"redirect": "home"`) moves all of these and is left as it was.
@Suite struct RedirectStoreTests {
    let names = DataNames(folder: "Tidepool", file: "tidepool.sqlite")
    var options: GenOptions { GenOptions(appModule: "Main", entryPoints: [redirect], data: names) }

    @Test(arguments: [
        ("import SwiftData\nlet c = ModelConfiguration(url: URL.documentsDirectory.appending(path: \"notes.sqlite\"))\n",
         "`Documents/notes.sqlite`"),
        ("import SwiftData\nlet c = ModelConfiguration(url: URL.cachesDirectory.appending(path: \"Notes/cache.sqlite\"))\n",
         "`Caches/Notes/cache.sqlite`"),
        ("import GRDB\nlet q = try DatabaseQueue(path: URL.homeDirectory.appending(path: \".notes/n.sqlite\").path)\n",
         "`~/.notes/n.sqlite`"),
        ("import GRDB\nlet q = try DatabaseQueue(path: \"/Users/someone/notes.sqlite\")\n",
         "`/Users/someone/notes.sqlite`"),
        ("import GRDB\nlet q = try DatabaseQueue(path: URL.libraryDirectory.appending(path: \"Notes/n.sqlite\").path)\n",
         "`~/Library/Notes/n.sqlite`"),
        ("import GRDB\nlet q = try DatabaseQueue(path: URL.downloadsDirectory.appending(path: \"n.sqlite\").path)\n",
         "`~/Downloads/n.sqlite`"),
        ("import GRDB\nlet q = try DatabaseQueue(path: FileManager.default.urls(for: .desktopDirectory, in: .userDomainMask)[0].appending(path: \"n.sqlite\").path)\n",
         "`~/Desktop/n.sqlite`"),
        ("import GRDB\nlet q = try DatabaseQueue(path: FileManager.default.homeDirectoryForCurrentUser.appending(path: \"n.sqlite\").path)\n",
         "`~/n.sqlite`"),
        ("import SwiftData\nlet c = try ModelContainer(for: Note.self)\n",
         "SwiftData's default store, `Application Support/default.store`"),
        ("import SwiftData\nlet c = ModelConfiguration(\"Notes\")\n", "`Application Support/Notes.store`"),
        ("import CoreData\nlet c = NSPersistentContainer(name: \"Model\")\n",
         "Core Data's default place for `Model`, in Application Support"),
        ("import SwiftData\nstruct A: App {\n    var body: some Scene { WindowGroup { Text(\"\") }.modelContainer(for: Note.self) }\n}\n",
         "SwiftData's default store, `Application Support/default.store`"),
    ])
    func `a second database inside the home folder that no entry moves is refused`(source: String, place: String) throws {
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Other.swift": source]))
        let report = try s.pass.scan(options: options)
        #expect(report.id == "database-not-redirected")
        let line = source.hasPrefix("import SwiftData\nstruct") ? 3 : 2  // the `.modelContainer` one is inside a `struct`
        #expect(report.error == "The code opens a database in your home folder that no `dataRedirect` entry moves (`app/Main/Other.swift` line \(line), in \(place)). The entries only move your data file, not this one, so a run could change the real file, and I can't run this app. Ask Claude to keep it off your real data with a `dataRedirect` entry.")
        // and on a reload of that file alone
        #expect(try s.pass.scan(options: options, only: ["app/Main/Other.swift"]).id == "database-not-redirected")
    }

    @Test func `several are listed, and one outside the home folder is said first`() throws {
        let docs = "import SwiftData\nlet a = ModelConfiguration(url: URL.documentsDirectory.appending(path: \"a.sqlite\"))\n"
            + "let b = ModelConfiguration(url: URL.cachesDirectory.appending(path: \"b.sqlite\"))\n"
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Other.swift": docs]))
        let report = try s.pass.scan(options: options)
        #expect(report.id == "database-not-redirected")
        #expect(report.error?.contains("(`app/Main/Other.swift` line 2, in `Documents/a.sqlite`; `app/Main/Other.swift` line 3, in `Caches/b.sqlite`)") == true)
        let temp = "import SwiftData\nlet t = ModelConfiguration(url: URL.temporaryDirectory.appending(path: \"t.sqlite\"))\n"
        try Data(temp.utf8).write(to: s.real.appendingPathComponent("app/Main/Temp.swift"))
        #expect(try s.pass.scan(options: options).id == "database-outside-home")
    }

    @Test(arguments: [
        (
            "dataRedirectInit", "static let url = URL.documentsDirectory.appending(path: \"tidepool.sqlite\")",
            "struct Store {\n    static let url = URL.documentsDirectory.appending(path: \"tidepool.sqlite\")\n    func open() throws { _ = try DatabaseQueue(path: Store.url.path) }\n}\n"
        ),
        (
            "dataRedirect", "var url: URL {",
            "enum Store: String {\n    case real\n    var url: URL {\n        URL.documentsDirectory.appending(path: \"tidepool.sqlite\")\n    }\n    func open() throws { _ = try DatabaseQueue(path: url.path) }\n}\n"
        ),
        (
            "dataRedirectInit", "private let url = URL.applicationSupportDirectory.appending(path: \"Tidepool/tidepool.sqlite\")",
            "import SwiftData\nstruct Store {\n    private let url = URL.applicationSupportDirectory.appending(path: \"Tidepool/tidepool.sqlite\")\n    var config: ModelConfiguration { ModelConfiguration(url: url) }\n}\n"
        ),
    ])
    func `a store an entry moves is not refused`(template: String, anchor: String, source: String) throws {
        let args = template == "dataRedirectInit" ? ["file": "tidepool.sqlite"] : ["case": "real", "fileName": "rawValue"]
        let entry = EntryPointSpec(template: template, file: "app/Main/Store.swift", anchor: anchor, args: args)
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Store.swift": source]))
        let both = GenOptions(appModule: "Main", entryPoints: [redirect, entry], data: names)
        #expect(try s.pass.scan(options: both).ok)
        // A second store beside it is still refused, and the moved one isn't named.
        let other = "let notes = try DatabaseQueue(path: URL.documentsDirectory.appending(path: \"notes.sqlite\").path)\n"
        try Data((source + other).utf8).write(to: s.real.appendingPathComponent("app/Main/Store.swift"))
        let report = try s.pass.scan(options: both)
        #expect(report.id == "database-not-redirected")
        #expect(report.error?.components(separatedBy: " line ").count == 2)
    }

    @Test func `a getter moved for one case of several still opens its own place`() throws {
        let source = "enum Store {\n    case main, team\n    var url: URL {\n        URL.documentsDirectory.appending(path: \"tidepool.sqlite\")\n"
            + "    }\n    func open() throws { _ = try DatabaseQueue(path: url.path) }\n}\n"
        let entry = EntryPointSpec(
            template: "dataRedirect", file: "app/Main/Store.swift", anchor: "var url: URL {",
            args: ["case": "main", "fileName": "rawValue"])
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Store.swift": source]))
        let both = GenOptions(appModule: "Main", entryPoints: [redirect, entry], data: names)
        #expect(try s.pass.scan(options: both).id == "database-not-redirected")
    }

    @Test func `a place the code doesn't spell out is left to onboard, as before`() throws {
        let source = "import GRDB\nfunc open(_ url: URL) throws -> DatabaseQueue { try DatabaseQueue(path: url.path) }\n"
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Other.swift": source]))
        #expect(try s.pass.scan(options: options).ok)
    }

    @Test func `in memory, a preview's, or in code the app doesn't build: nothing is refused`() throws {
        let memory = "import SwiftData\nlet c = ModelConfiguration(isStoredInMemoryOnly: true)\n"
            + "let q = try DatabaseQueue()\n"
        let preview = "import SwiftData\n#Preview { Text(\"\").modelContainer(for: Note.self) }\n"
        let support = "import SwiftData\nlet c = try ModelContainer(for: Note.self)\n"
        let s = try Scratch(files: dataFixture(extra: [
            "app/Main/Memory.swift": memory, "app/Main/Preview.swift": preview, "Kit/Sources/TestSupport/Seed.swift": support,
        ]))
        var options = options
        #expect(try s.pass.scan(options: options).id == "database-not-redirected")
        options.storeInclude = ["app/**"]
        #expect(try s.pass.scan(options: options).ok)
    }

    // A memory flag behind a name, and a Core Data store sent to `/dev/null`, were refused. Only what
    // the scan can read for certain counts, what no other file can change; the rest still refuses (the cases after the
    // first ones came from this branch's second spec review, each one a way the first fix let a real store through).
    @Test(arguments: [
        "import SwiftData\nlet inMemory = true\nlet c = ModelConfiguration(isStoredInMemoryOnly: inMemory)\n",
        "import SwiftData\nenum Flags { static let memoryOnly = (true) }\nlet c = ModelConfiguration(isStoredInMemoryOnly: Flags.memoryOnly)\n",
        "import SwiftData\nstruct A: App {\n    let preview = true\n    var body: some Scene { WindowGroup { Text(\"\") }.modelContainer(for: Note.self, inMemory: preview) }\n}\n",
    ])
    func `a memory flag the scan reads as true is not a database`(source: String) throws {
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Memory.swift": source]))
        #expect(try s.pass.scan(options: options).ok)
    }

    @Test(arguments: [
        "import SwiftData\nvar inMemory = true\nlet c = ModelConfiguration(isStoredInMemoryOnly: inMemory)\n",
        "import SwiftData\nlet inMemory = false\nlet c = ModelConfiguration(isStoredInMemoryOnly: inMemory)\n",
        "import SwiftData\nlet inMemory = ProcessInfo.processInfo.arguments.contains(\"-preview\")\nlet c = ModelConfiguration(isStoredInMemoryOnly: inMemory)\n",
        "import SwiftData\nfunc make(memory: Bool) -> ModelConfiguration { ModelConfiguration(isStoredInMemoryOnly: memory) }\n",
        "import SwiftData\nlet c = ModelConfiguration(isStoredInMemoryOnly: Elsewhere.memoryOnly)\n",
        "import SwiftData\nstruct A: App {\n    var body: some Scene { WindowGroup { Text(\"\") }.modelContainer(for: Note.self, inMemory: Elsewhere.preview) }\n}\n",
        // a getter a subclass or another file may replace
        "import SwiftData\nenum Flags { static var memoryOnly: Bool { true } }\nlet c = ModelConfiguration(isStoredInMemoryOnly: Flags.memoryOnly)\n",
        // inherited member beats the file-level let
        "import SwiftData\nlet inMemory = true\nclass Sub: Base {\n    func make() -> ModelConfiguration { ModelConfiguration(isStoredInMemoryOnly: inMemory) }\n}\n",
        // overridable computed getter in a non-final class
        "import SwiftData\nclass Factory {\n    var inMemory: Bool { true }\n    func make() -> ModelConfiguration { ModelConfiguration(isStoredInMemoryOnly: inMemory) }\n}\n",
        // protocol extension default, conformer overrides elsewhere
        "import SwiftData\nprotocol P { var inMemory: Bool { get } }\nextension P {\n    var inMemory: Bool { true }\n    func make() -> ModelConfiguration { ModelConfiguration(isStoredInMemoryOnly: inMemory) }\n}\n",
        // closure capture list shadows
        "import SwiftData\nlet inMemory = true\nfunc f(x: Bool) -> ModelConfiguration { let g = { [inMemory = x] in ModelConfiguration(isStoredInMemoryOnly: inMemory) }; return g() }\n",
        // while-let shadows
        "import SwiftData\nlet flag = true\nfunc f(xs: [Bool]) { var it = xs.makeIterator(); while let flag = it.next() { _ = ModelConfiguration(isStoredInMemoryOnly: flag) } }\n",
        // subscript parameter shadows a member
        "import SwiftData\nstruct S {\n    let flag = true\n    subscript(flag: Bool) -> ModelConfiguration { ModelConfiguration(isStoredInMemoryOnly: flag) }\n}\n",
        // nested type with same name as the one used
        "import SwiftData\nstruct Preview { enum Flags { static let memoryOnly = true } }\nlet c = ModelConfiguration(isStoredInMemoryOnly: Flags.memoryOnly)\n",
        // class var getter, Self.
        "import SwiftData\nclass F {\n    class var memoryOnly: Bool { true }\n    func make() -> ModelConfiguration { ModelConfiguration(isStoredInMemoryOnly: Self.memoryOnly) }\n}\n",
    ])
    func `a memory flag the scan can't read as true still refuses`(source: String) throws {
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Memory.swift": source]))
        let report = try s.pass.scan(options: options)
        #expect(report.id == "database-not-redirected")
        #expect(report.error?.contains("SwiftData's default store") == true)
    }

    @Test(arguments: [
        """
        import CoreData
        final class Store {
            let container: NSPersistentContainer
            init() {
                container = NSPersistentContainer(name: "Model")
                container.persistentStoreDescriptions.first!.url = URL(fileURLWithPath: "/dev/null")
                container.loadPersistentStores { _, _ in }
            }
        }

        """,
        """
        import CoreData
        final class Store {
            lazy var container: NSPersistentContainer = {
                let c = NSPersistentContainer(name: "Model")
                c.persistentStoreDescriptions[0].url = URL(fileURLWithPath: "/dev/null")
                c.loadPersistentStores { _, _ in }
                return c
            }()
        }

        """,
    ])
    func `a Core Data container whose store is sent to dev null for certain writes no file`(source: String) throws {
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Store.swift": source]))
        #expect(try s.pass.scan(options: options).ok)
    }

    @Test(arguments: [
        // Xcode's template: `/dev/null` only for previews, the default place for the app.
        """
        import CoreData
        struct PersistenceController {
            let container: NSPersistentContainer
            init(inMemory: Bool = false) {
                container = NSPersistentContainer(name: "Model")
                if inMemory {
                    container.persistentStoreDescriptions.first!.url = URL(fileURLWithPath: "/dev/null")
                }
                container.loadPersistentStores { _, _ in }
            }
        }

        """,
        """
        import CoreData
        final class Store {
            let container: NSPersistentContainer
            init(preview: Bool) {
                container = NSPersistentContainer(name: "Model")
                guard preview else { container.loadPersistentStores { _, _ in }; return }
                container.persistentStoreDescriptions.first!.url = URL(fileURLWithPath: "/dev/null")
            }
        }

        """,
        """
        import CoreData
        final class Store {
            let container: NSPersistentContainer
            init() {
                container = NSPersistentContainer(name: "Model")
                let description = NSPersistentStoreDescription()
                description.url = URL(fileURLWithPath: "/dev/null")
                container.loadPersistentStores { _, _ in }
            }
        }

        """,
        // loaded before the /dev/null line
        "import CoreData\nfinal class Store {\n    let container: NSPersistentContainer\n    init() {\n        container = NSPersistentContainer(name: \"Model\")\n        container.loadPersistentStores { _, _ in }\n        container.persistentStoreDescriptions.first!.url = URL(fileURLWithPath: \"/dev/null\")\n    }\n}\n",
        // #if around the /dev/null line
        "import CoreData\nfinal class Store {\n    let container: NSPersistentContainer\n    init() {\n        container = NSPersistentContainer(name: \"Model\")\n        #if PREVIEWS\n        container.persistentStoreDescriptions.first!.url = URL(fileURLWithPath: \"/dev/null\")\n        #endif\n        container.loadPersistentStores { _, _ in }\n    }\n}\n",
        // self.c vs local c conflated
        "import CoreData\nfinal class Store {\n    let c: NSPersistentContainer\n    init(scratch: NSPersistentContainer) { c = scratch }\n    func open() -> NSPersistentContainer {\n        let c = NSPersistentContainer(name: \"Model\")\n        self.c.persistentStoreDescriptions.first!.url = URL(fileURLWithPath: \"/dev/null\")\n        c.loadPersistentStores { _, _ in }\n        return c\n    }\n}\n",
        // local shadows the property after it's made
        "import CoreData\nfinal class Store {\n    let container: NSPersistentContainer\n    init(scratchName: String) {\n        self.container = NSPersistentContainer(name: \"Model\")\n        let container = NSPersistentContainer(name: scratchName)\n        container.persistentStoreDescriptions.first!.url = URL(fileURLWithPath: \"/dev/null\")\n        self.container.loadPersistentStores { _, _ in }\n    }\n}\n",
        // default file re-added through the coordinator
        "import CoreData\nfunc open() throws -> NSPersistentContainer {\n    let c = NSPersistentContainer(name: \"Model\")\n    let real = c.persistentStoreDescriptions.first!.url!\n    c.persistentStoreDescriptions.first!.url = URL(fileURLWithPath: \"/dev/null\")\n    c.loadPersistentStores { _, _ in }\n    try c.persistentStoreCoordinator.addPersistentStore(ofType: NSSQLiteStoreType, configurationName: nil, at: real)\n    return c\n}\n",
    ])
    func `dev null that may not be the container's keeps its default place, and refuses`(source: String) throws {
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Store.swift": source]))
        let report = try s.pass.scan(options: options)
        #expect(report.id == "database-not-redirected")
        #expect(report.error?.contains("Core Data's default place for `Model`") == true)
    }

    @Test func `the private home folder moves these, so its rules are unchanged`() throws {
        let docs = "import SwiftData\nlet c = ModelConfiguration(url: URL.documentsDirectory.appending(path: \"notes.sqlite\"))\n"
            + "let d = try ModelContainer(for: Note.self)\n"
        let s = try Scratch(files: dataFixture(extra: ["app/Main/Other.swift": docs]))
        var home = GenOptions(appModule: "Main", data: DataNames(folder: nil, file: "default.store"), redirect: .home)
        home.entryPoints = []
        #expect(try s.pass.scan(options: home).ok)
    }
}
