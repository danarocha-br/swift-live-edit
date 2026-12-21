// The scratch model of slice 10 step 7a: one of each way a stored property can reach a SwiftData store.
// Read by the generator's `ModelsTests` and by `tests/helper/test_ownmodels.py`, which builds it into a real store with
// `LIVE_EDIT_BUILD_SAMPLE=1`. It must compile on its own beside a `main.swift`.
import Foundation
import SwiftData

struct Place: Codable { var lat: Double; var lon: Double; static let zero = Place(lat: 0, lon: 0) }
enum Kind: String, Codable { case a, b }
struct Unrelated { var x, y: Int }

@Model final class Folder {
    var name: String
    @Relationship(deleteRule: .cascade, inverse: \Note.folder) var notes: [Note] = []
    init(name: String) { self.name = name }
}

@Model final class Tag {
    var label: String
    @Relationship(inverse: \Note.tags) var notes: [Note] = []
    init(label: String) { self.label = label }
}

@Model
final class Note {
    var title: String
    var body: String?
    var created: Date
    var pinned: Bool
    var folder: Folder?
    var tags: [Tag] = []
    var words: [String] = []
    var place: Place?
    var kind: Kind
    @Transient var scratch: Int = 0
    @Attribute(originalName: "old") var renamed: String
    var computed: Int { 1 }
    var getter: Int { get { 1 } set { } }
    static var shared = 0
    @Attribute(.externalStorage) var blob: Data?
    @Attribute(.ephemeral) var unsaved: String = ""
    @Attribute(.spotlight, Schema.Attribute.Option.ephemeral) var alsoUnsaved: String = ""
    @SwiftData.Attribute(.ephemeral) var spelledLong: String = ""
    var watched: Int = 0 { didSet { } }
    #if DEBUG
    var debugOnly: String = ""
    #endif
    init() { title = ""; created = .now; pinned = false; kind = .a; renamed = "" }
}

class NotAModel { var ignored: Int = 0 }
