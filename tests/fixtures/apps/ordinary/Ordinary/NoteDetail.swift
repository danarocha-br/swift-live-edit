import SwiftUI

struct NoteDetail: View {
    @Bindable var note: Note
    var onDelete: () -> Void
    @AppStorage("fontSize") private var fontSize = 14.0

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            TextField("Title", text: $note.title)
                .font(.title2.bold())
                .textFieldStyle(.plain)
            TextEditor(text: $note.text)
                .font(.system(size: fontSize))
                .scrollContentBackground(.hidden)
        }
        .padding(20)
        .toolbar {
            ToolbarItemGroup {
                Toggle("Pinned", systemImage: "pin", isOn: $note.pinned)
                Button("Delete", systemImage: "trash", role: .destructive, action: onDelete)
            }
        }
    }
}
