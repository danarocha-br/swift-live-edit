import NoteViews
import SwiftUI

struct NoteDetail: View {
    @Bindable var note: Note
    var onDelete: () -> Void
    @AppStorage("fontSize") private var fontSize = 14.0

    var body: some View {
        NoteEditor(title: $note.title, text: $note.text, fontSize: fontSize)
            .toolbar {
                ToolbarItemGroup {
                    Toggle("Pinned", systemImage: "pin", isOn: $note.pinned)
                    Button("Delete", systemImage: "trash", role: .destructive, action: onDelete)
                }
            }
    }
}
