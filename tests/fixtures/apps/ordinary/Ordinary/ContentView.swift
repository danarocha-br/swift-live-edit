import Design
import SwiftData
import SwiftUI

struct ContentView: View {
    @Environment(\.modelContext) private var modelContext
    @Query(sort: [SortDescriptor(\Note.created, order: .reverse)]) private var notes: [Note]
    @State private var selection: Note?

    /// Copied from `NoteMetrics` once, at first use: a new value shows here only when this file reloads too.
    private static let listInsets = EdgeInsets(top: NoteMetrics.gap, leading: 0, bottom: NoteMetrics.gap, trailing: 0)

    private var ordered: [Note] {
        notes.filter(\.pinned) + notes.filter { !$0.pinned }
    }

    var body: some View {
        NavigationSplitView {
            List(ordered, selection: $selection) { note in
                NoteRow(note: note)
                    .tag(note)
            }
            .padding(Self.listInsets)
            .navigationSplitViewColumnWidth(min: 200, ideal: 240)
            .toolbar {
                ToolbarItem {
                    Button("New Note", systemImage: "square.and.pencil", action: addNote)
                }
            }
        } detail: {
            if let selection {
                NoteDetail(note: selection, onDelete: { delete(selection) })
            } else {
                ContentUnavailableView("No Note Selected", systemImage: "note.text",
                                       description: Text("Pick a note on the left, or make a new one."))
            }
        }
        .task {
            WelcomeNotes.insertIfEmpty(into: modelContext)
        }
    }

    private func addNote() {
        let note = Note(title: "New Note")
        modelContext.insert(note)
        selection = note
    }

    private func delete(_ note: Note) {
        selection = nil
        modelContext.delete(note)
    }
}
