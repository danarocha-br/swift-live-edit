import Foundation
import SwiftData

/// The notes a new library starts with. Inserted once, when the store holds no notes at all.
enum WelcomeNotes {
    static func insertIfEmpty(into context: ModelContext) {
        let count = (try? context.fetchCount(FetchDescriptor<Note>())) ?? 0
        guard count == 0 else { return }
        context.insert(Note(title: "Welcome", text: "Notes stay on this Mac.", pinned: true))
        context.insert(Note(title: "Groceries", text: "Oats, lemons, coffee"))
        context.insert(Note(title: "Ideas", text: "A shelf for the hallway"))
        try? context.save()
    }
}
