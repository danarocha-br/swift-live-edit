import Foundation
import SwiftData

@Model
final class Note {
    var title: String
    var text: String
    var created: Date
    var pinned: Bool

    init(title: String, text: String = "", created: Date = .now, pinned: Bool = false) {
        self.title = title
        self.text = text
        self.created = created
        self.pinned = pinned
    }
}
