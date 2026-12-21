import Foundation
import SwiftParser
import Testing
@testable import LiveEditGenCore

// Plan 10 step 9: where the code says the app keeps its data. A place that can't be worked out is `unread`, never guessed.

private func uses(_ source: String) -> DataUses { DataUses.read([("App/Data.swift", Parser.parse(source: source))]) }

/// `kind how name|base/path` for each store, in order.
private func stores(_ source: String) -> [String] {
    uses(source).stores.map { store in
        var out = "\(store.kind.rawValue) \(store.how.rawValue)"
        if let name = store.name { out += " \(name)" }
        if let base = store.base { out += " \(base):\((store.path ?? []).joined(separator: "/"))" }
        return out
    }
}

@Suite struct StoresTests {
    @Test func `SwiftData with no name and no URL is the default store`() {
        #expect(stores("import SwiftData\nlet a = try ModelContainer(for: Note.self)") == ["swiftData standard"])
        #expect(stores("import SwiftData\nlet v = Text(\"\").modelContainer(for: [Note.self])") == ["swiftData standard"])
        // With configurations, the configuration says where, and the container adds nothing.
        #expect(stores("""
            import SwiftData
            let config = ModelConfiguration(schema: schema, isStoredInMemoryOnly: false)
            let a = try ModelContainer(for: schema, configurations: [config])
            """) == ["swiftData standard"])
    }

    @Test func `a store kept in memory is not a store`() {
        #expect(stores("import SwiftData\nlet c = ModelConfiguration(isStoredInMemoryOnly: true)").isEmpty)
        #expect(stores("import SwiftData\nlet v = Text(\"\").modelContainer(for: Note.self, inMemory: true)").isEmpty)
        #expect(stores("""
            import CoreData
            func f(_ c: NSPersistentContainer) { c.persistentStoreDescriptions.first!.url = URL(fileURLWithPath: "/dev/null") }
            """).isEmpty)
        #expect(stores("import GRDB\nlet q = try DatabaseQueue()\nlet p = try DatabaseQueue(path: \":memory:\")").isEmpty)
    }

    @Test func `a named store`() {
        #expect(stores("import SwiftData\nlet c = ModelConfiguration(\"Library\", schema: schema)")
            == ["swiftData named Library"])
        #expect(stores("import CoreData\nlet c = NSPersistentContainer(name: \"Ordinary\")") == ["coreData named Ordinary"])
        #expect(stores("import CoreData\nfunc f(_ n: String) { _ = NSPersistentContainer(name: n) }") == ["coreData unread"])
        #expect(stores("import CoreData\nfinal class Box: NSPersistentContainer {}") == ["coreData unread"])
    }

    @Test func `a URL written out from a standard folder`() {
        #expect(stores("""
            import SwiftData
            struct Storage {
              private let url = URL.applicationSupportDirectory.appending(path: "Maccy/Storage.sqlite")
              func open() { var config = ModelConfiguration(url: url) }
            }
            """) == ["swiftData written applicationSupport:Maccy/Storage.sqlite"])
        #expect(stores("""
            import GRDB
            func open() throws {
              let support = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                                        appropriateFor: nil, create: true)
              let folder = support.appendingPathComponent(Bundle.main.bundleIdentifier!, isDirectory: true)
              let file = folder.appendingPathComponent("notes").appendingPathExtension("db")
              _ = try DatabasePool(path: file.path)
            }
            """) == ["sqlite written applicationSupport:{bundle}/notes.db"])
        #expect(stores("""
            import SQLite
            enum Paths {
              static let folder = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
              static var database: String { folder.appendingPathComponent("a.sqlite3").path }
            }
            let db = try Connection(Paths.database)
            """) == ["sqlite written documents:a.sqlite3"])
        #expect(stores("""
            import CoreData
            func f(_ container: NSPersistentContainer) {
              let dir = NSSearchPathForDirectoriesInDomains(.applicationSupportDirectory, .userDomainMask, true)[0]
              let description = NSPersistentStoreDescription(url: URL(fileURLWithPath: dir + "/Acme/store.sqlite"))
              container.persistentStoreDescriptions = [description]
            }
            """) == ["coreData written applicationSupport:Acme/store.sqlite"])
        #expect(stores("""
            import SQLite3
            func f() { var db: OpaquePointer?; sqlite3_open(NSHomeDirectory() + "/.app/data.db", &db) }
            """) == ["sqlite written home:.app/data.db"])
    }

    @Test func `what can't be followed is unread, with its line`() {
        for source in [
            "import SwiftData\nfunc f(url: URL) { _ = ModelConfiguration(url: url) }",
            "import SwiftData\nlet c = ModelConfiguration(url: storeURL())",
            "import SwiftData\nlet c = ModelConfiguration(url: AppPaths.database)",
            "import SwiftData\nvar u = URL.applicationSupportDirectory\nfunc g() { u = URL.documentsDirectory }\nlet c = ModelConfiguration(url: u)",
            "import SwiftData\nlet c = ModelConfiguration(makeName())",
            "import GRDB\nfunc f(partial: URL) throws { _ = try DatabaseQueue(path: partial.path) }",
            "import GRDB\nlet q = try DatabaseQueue(path: \"relative.db\")",
            "import GRDB\nlet q = try DatabaseQueue(path: \"\\(folder)/a.db\")",
        ] {
            let read = uses(source).stores
            #expect(read.map(\.how) == [.unread], "\(source)")
            #expect(read.first?.line ?? 0 > 1, "\(source)")
        }
    }

    @Test func `a URL the code gives one Core Data container replaces its default, and nothing else's`() {
        #expect(stores("""
            import CoreData
            func f() {
              let c = NSPersistentContainer(name: "App")
              c.persistentStoreDescriptions.first!.url = URL.applicationSupportDirectory.appending(path: "Mine/a.sqlite")
            }
            """) == ["coreData written applicationSupport:Mine/a.sqlite"])
        // The description under another name: asked, never the default.
        #expect(stores("""
            import CoreData
            func f() {
              let c = NSPersistentContainer(name: "App")
              if let store = c.persistentStoreDescriptions.first {
                store.url = URL.applicationSupportDirectory.appending(path: "Mine/a.sqlite")
              }
            }
            """) == ["coreData unread"])
        // A second store beside the container's own: both stay.
        #expect(stores("""
            import CoreData
            func f(_ coordinator: NSPersistentStoreCoordinator) {
              let c = NSPersistentContainer(name: "App")
              try? coordinator.addPersistentStore(ofType: NSSQLiteStoreType, configurationName: nil,
                at: URL.applicationSupportDirectory.appending(path: "cache.sqlite"))
            }
            """) == ["coreData named App", "coreData written applicationSupport:cache.sqlite"])
    }

    @Test func `a value changed in place, or bound by a pattern, is not followed`() {
        for source in [
            "import SwiftData\nfunc f() { var u = URL.applicationSupportDirectory.appending(path: \"Mine\"); u.appendPathComponent(\"a.store\"); _ = ModelConfiguration(url: u) }",
            "import SwiftData\nenum P { static let url = URL.applicationSupportDirectory.appending(path: \"old.store\")\n static func f(_ k: K) { switch k { case .custom(let url): _ = ModelConfiguration(url: url) } } }",
            "import SwiftData\nenum P { static let url = URL.applicationSupportDirectory.appending(path: \"old.store\")\n static func f(_ k: K) { switch k { case let .custom(url): _ = ModelConfiguration(url: url) } } }",
            "import SwiftData\nlet url = URL.applicationSupportDirectory\nfunc f() { let (url, _) = places(); _ = ModelConfiguration(url: url) }",
            "import SwiftData\nlet url = URL.applicationSupportDirectory\nfunc f(_ k: K) { if case .custom(let url) = k { _ = ModelConfiguration(url: url) } }",
        ] {
            #expect(uses(source).stores.map(\.how) == [.unread], "\(source)")
        }
    }

    @Test func `.init is read by the type it stands for`() {
        #expect(stores("import SwiftData\nlet c: ModelContainer = try .init(for: schema)") == ["swiftData standard"])
        #expect(stores("""
            import SwiftData
            let c = try ModelContainer(for: schema, configurations: .init("Cache", schema: a), .init("Library", schema: b))
            """) == ["swiftData named Cache", "swiftData named Library"])
        #expect(stores("import SwiftData\nfunc make() -> ModelContainer { try! .init(for: schema) }")
            == ["swiftData standard"])
        #expect(stores("import SwiftData\nfunc f() { keep(try! .init(for: schema)) }") == ["swiftData unread"])
    }

    @Test func `writing files and every import are named`() {
        for source in [
            "let p = (\"~/.notes.json\" as NSString).expandingTildeInPath",
            "let p = \"~/.notes.json\"",
            "func f(_ d: Data, _ u: URL) throws { try d.write(to: u) }",
        ] {
            #expect(uses(source).diskUses.count == 1, "\(source)")
        }
        let read = uses("import SwiftUI\nimport RealmSwift\nimport struct GRDB.Row\nimport SwiftUI")
        #expect(read.imports.map(\.what) == ["SwiftUI", "RealmSwift", "GRDB"])
    }

    @Test func `the temporary folder is read however the file manager is named`() {
        for folder in [
            "FileManager.default.temporaryDirectory", "FileManager().temporaryDirectory", "URL.temporaryDirectory",
            "fm.temporaryDirectory", "URL(fileURLWithPath: NSTemporaryDirectory())",
        ] {
            let source = "import SwiftData\nlet fm = FileManager.default\nlet c = ModelConfiguration(url: \(folder).appending(path: \"a.store\"))"
            #expect(stores(source) == ["swiftData written temporary:a.store"], "\(folder)")
        }
    }

    @Test func `only the user's own folders are written places`() {
        // The machine's and the system's folders are outside every home; a mixed or computed domain says neither.
        for (domain, read) in [
            (".localDomainMask", "swiftData written machine:a.store"),
            (".systemDomainMask", "swiftData written machine:a.store"),
            ("[.userDomainMask, .localDomainMask]", "swiftData unread"),
            ("domain", "swiftData unread"),
        ] {
            for source in [
                "import SwiftData\nlet d = FileManager.default.urls(for: .applicationSupportDirectory, in: \(domain))[0]\nlet c = ModelConfiguration(url: d.appending(path: \"a.store\"))",
                "import SwiftData\nlet d = NSSearchPathForDirectoriesInDomains(.applicationSupportDirectory, \(domain), true)[0]\nlet c = ModelConfiguration(url: URL(fileURLWithPath: d + \"/a.store\"))",
            ] {
                #expect(stores(source) == [read], "\(source)")
            }
        }
        #expect(stores("""
            import SwiftData
            let d = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
            let c = ModelConfiguration(url: d.appending(path: "a.store"))
            """) == ["swiftData written applicationSupport:a.store"])
    }

    @Test func `text added to a path joins before it's split into names`() {
        func written(_ path: String) -> [String] {
            stores("""
                import GRDB
                let dir = URL.applicationSupportDirectory.appending(path: "notes")
                let q = try DatabaseQueue(path: \(path))
                """)
        }
        #expect(written("dir.path + \"-v2.sqlite\"") == ["sqlite written applicationSupport:notes-v2.sqlite"])
        #expect(written("dir.path + \"/a\" + \".sqlite\"") == ["sqlite written applicationSupport:notes/a.sqlite"])
        #expect(written("dir.path + \"/\" + \"a.sqlite\"") == ["sqlite written applicationSupport:notes/a.sqlite"])
        // Where the text would rename a standard folder, or a kept slash would be lost, it's asked.
        #expect(written("URL.applicationSupportDirectory.path + \"a.sqlite\"") == ["sqlite unread"])
        #expect(written("(dir.path + \"/\") + \"a.sqlite\"") == ["sqlite unread"])
    }

    @Test func `Core Data's default stays unless its one description is plainly replaced`() {
        func container(_ then: String) -> [String] {
            stores("""
                import CoreData
                func f(extra: NSPersistentStoreDescription) {
                  let c = NSPersistentContainer(name: "App")
                  let d = NSPersistentStoreDescription(url: URL.applicationSupportDirectory.appending(path: "cache.sqlite"))
                  \(then)
                }
                """)
        }
        let both = ["coreData named App", "coreData written applicationSupport:cache.sqlite"]
        #expect(container("c.persistentStoreDescriptions = [d]") == ["coreData written applicationSupport:cache.sqlite"])
        for adds in [
            "c.persistentStoreDescriptions += [d]", "c.persistentStoreDescriptions.append(d)",
            "c.persistentStoreDescriptions.insert(d, at: 0)", "c.persistentStoreDescriptions = [extra, d]",
            "c.persistentStoreDescriptions = c.persistentStoreDescriptions + [d]",
        ] {
            #expect(container(adds) == both, "\(adds)")
        }
    }

    @Test func `a SwiftData configuration that can't be followed is asked about`() {
        func app(_ configurations: String, _ extra: String = "") -> [String] {
            stores("""
                import SwiftData
                import Kit
                let cache = ModelConfiguration("Cache")
                \(extra)
                let c = try ModelContainer(for: schema, configurations: \(configurations))
                """)
        }
        for unknown in ["cache, Kit.configuration", "[cache, shared]", "makeConfiguration()", "Kit.all"] {
            #expect(app(unknown) == ["swiftData named Cache", "swiftData unread"], "\(unknown)")
        }
        #expect(app("cache") == ["swiftData named Cache"])
        #expect(app("all", "let all = [cache]") == ["swiftData named Cache"])
        #expect(app("Stores.main", "enum Stores { static var main: ModelConfiguration { ModelConfiguration(\"Main\") } }")
            == ["swiftData named Cache", "swiftData named Main"])
    }

    @Test func `previews open their own stores, and aren't counted`() {
        #expect(stores("""
            import SwiftData
            #Preview { ContentView().modelContainer(for: Note.self) }
            struct P: PreviewProvider { static var previews: some View { ContentView().modelContainer(for: Note.self) } }
            """).isEmpty)
    }

    @Test func `bookmarks, file panels and folders of its own are named once each`() {
        let read = uses("""
            import SwiftUI
            // fileImporter in a comment
            func pick() { let p = NSOpenPanel(); _ = try? url.bookmarkData() }
            func open(_ d: Data) { _ = try? URL(resolvingBookmarkData: d, bookmarkDataIsStale: &stale) }
            var folder: URL { .applicationSupportDirectory }
            """)
        #expect(read.fileRefs.map(\.what) == ["NSOpenPanel", "bookmarkData"])
        #expect(read.fileRefs.map(\.line) == [3, 3])
        #expect(read.diskUses == [CodeUse(file: "App/Data.swift", line: 5, what: "applicationSupportDirectory")])
    }
}
