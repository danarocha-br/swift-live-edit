import SwiftUI

struct ContentView: View {
    @StateObject private var store = NoteStore()
    @State private var draft = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Stand-in")
                .font(.title.bold())
            Text(store.fileURL.path)
                .font(.caption.monospaced())
                .foregroundStyle(.secondary)
                .textSelection(.enabled)
            if !store.status.isEmpty {
                Text(store.status).foregroundStyle(.red)
            }
            Divider()
            Text("\(store.notes.count) notes")
                .font(.headline)
            List(store.notes) { note in
                Text(note.text)
            }
            .frame(minHeight: 160)
            HStack {
                TextField("New note", text: $draft)
                    .onSubmit(addDraft)
                Button("Add", action: addDraft)
                    .disabled(draft.isEmpty)
            }
        }
        .padding(20)
        .frame(minWidth: 380, minHeight: 360)
    }

    private func addDraft() {
        guard !draft.isEmpty else { return }
        store.add(draft)
        draft = ""
    }
}
