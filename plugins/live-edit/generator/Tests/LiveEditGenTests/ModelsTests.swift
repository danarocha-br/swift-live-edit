import Foundation
import SwiftParser
import SwiftSyntax
import Testing
@testable import LiveEditGenCore

// Plan 10 step 7a: `survey` lists the app's `@Model` classes and their stored properties, and the structs they name, so the
// helper can tell whether a copied store is this app's.

func readModels(_ files: [String: String]) -> AppModels {
    AppModels.read(files.sorted { $0.key < $1.key }.map { ($0.key, Parser.parse(source: $0.value)) })
}

/// The model of the scratch store that showed how SwiftData lays out its tables, shared with the helper's tests.
let probeModels = (try? String(contentsOf: repoRoot.appendingPathComponent("tests/fixtures/models/Probe.swift"), encoding: .utf8)) ?? ""

@Suite struct ModelsTests {
    @Test func `stored properties in order, as written`() throws {
        let read = readModels(["App/Models.swift": probeModels])
        #expect(read.models.map(\.name) == ["Folder", "Tag", "Note"])
        let note = try #require(read.models.last)
        #expect(note.file == "App/Models.swift" && note.line == 24 && note.superclass == nil)
        #expect(note.properties.map(\.name) == [
            "title", "body", "created", "pinned", "folder", "tags", "words", "place", "kind", "renamed", "blob", "spelledLong", "watched",
        ])  // `debugOnly`, inside `#if`, isn't persisted by `@Model`
        #expect(note.properties.first { $0.name == "place" }?.type == "Place?")
        #expect(read.models.first?.properties.map(\.name) == ["name", "notes"])
    }

    @Test func `only the structs a model names, transitively`() {
        let read = readModels([
            "App/Models.swift": probeModels,
            "App/Geo.swift": "struct Inner: Codable { var depth: Int }\nstruct Outer: Codable { var inner: Inner; var tag: String }\n",
            "App/More.swift": "import SwiftData\n@Model class Trip { var stops: [Outer] = []; init() {} }\n",
        ])
        #expect(read.structs.map(\.name) == ["Place", "Outer", "Inner"])
        #expect(read.structs.first?.properties.map(\.name) == ["lat", "lon"])
        // A struct's `#if` members count: `Codable` encodes them when they're compiled.
        let more = readModels(["App/M.swift": "@Model class M { var s: S; init() { fatalError() } }\nstruct S: Codable { var a: Int\n#if DEBUG\nvar b: Int\n#endif\n}\n"])
        #expect(more.structs.first?.properties.map(\.name) == ["a", "b"])
    }

    @Test func `a qualified attribute, a nested struct and a superclass`() {
        let source = """
            import SwiftData
            @SwiftData.Model class Animal { var name: String = ""; init() {} }
            @Model class Dog: Animal {
                struct Collar: Codable { var size: Int }
                var collar: Dog.Collar?
                @SwiftData.Transient var mood: Int = 0
                @Transient var temper: Int = 0
                override init() { super.init() }
            }
            """
        let read = readModels(["App/Pets.swift": source])
        #expect(read.models.map(\.name) == ["Animal", "Dog"])
        #expect(read.models.last?.superclass == "Animal")
        // Only a bare `@Transient` keeps a property out of the store: `@SwiftData.Transient` was stored (scratch store).
        #expect(read.models.last?.properties.map(\.name) == ["collar", "mood"])
        #expect(read.structs.map(\.name) == ["Collar"])
    }

    @Test func `the sample app's Note`() throws {
        let note = try String(contentsOf: repoRoot.appendingPathComponent("tests/fixtures/apps/ordinary/Ordinary/Note.swift"), encoding: .utf8)
        let read = readModels(["Ordinary/Note.swift": note])
        #expect(read.models.map(\.name) == ["Note"])
        #expect(read.models.first?.properties.map(\.name) == ["title", "text", "created", "pinned"])
        #expect(read.structs.isEmpty)
    }

    @Test func `survey prints them, every key there`() throws {
        let s = try Scratch(files: [
            "App/NotesApp.swift": sceneCases[0].app, "App/ContentView.swift": contentView, "App/Models.swift": probeModels,
        ])
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        let data = try encoder.encode(try s.pass.survey(options: GenOptions()))
        let json = try #require(try JSONSerialization.jsonObject(with: data) as? [String: Any])
        let models = try #require(json["models"] as? [[String: Any]])
        #expect(models.map { $0["name"] as? String } == ["Folder", "Tag", "Note"])
        #expect(Set(models[0].keys) == ["name", "file", "line", "superclass", "properties"])
        #expect(models[0]["superclass"] is NSNull)
        let body = try #require((models[2]["properties"] as? [[String: Any]])?.first { $0["name"] as? String == "body" })
        #expect(body["type"] as? String == "String?")
        let structs = try #require(json["structs"] as? [[String: Any]])
        #expect(structs.map { $0["name"] as? String } == ["Place"])
        #expect(!FileManager.default.fileExists(atPath: s.copy.path))
    }

    @Test func `var a, b: Int gives both the type`() {
        let members = Parser.parse(source: "struct P { var a, b: Int; let c = 1, d: String }").statements.first?.item
            .as(StructDeclSyntax.self)?.memberBlock.members
        #expect(members.map { storedProperties($0) } == [
            ModelProperty(name: "a", type: "Int"), ModelProperty(name: "b", type: "Int"),
            ModelProperty(name: "c", type: nil), ModelProperty(name: "d", type: "String"),
        ])
    }

    @Test func `an untyped property has a null type`() {
        let read = readModels(["App/M.swift": "import SwiftData\n@Model class M { var count = 0; init() {} }\n"])
        #expect(read.models.first?.properties == [ModelProperty(name: "count", type: nil)])
    }

    @Test func `type names`() {
        #expect(typeNames("[Place]?") == ["Place"])
        #expect(typeNames("Dictionary<String, Geo.Point>") == ["Dictionary", "String", "Point"])
        #expect(typeNames("Optional<Dog.Collar>") == ["Optional", "Collar"])
    }
}
