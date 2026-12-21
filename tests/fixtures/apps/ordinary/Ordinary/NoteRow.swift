import SwiftUI

struct NoteRow: View {
    let note: Note
    @AppStorage("showDates") private var showDates = true

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            if note.pinned {
                Image(systemName: "pin.fill")
                    .font(.caption)
                    .foregroundStyle(.orange)
            }
            VStack(alignment: .leading, spacing: 2) {
                Text(note.title)
                    .font(.headline)
                    .lineLimit(1)
                if showDates {
                    Text(note.created, format: .dateTime.day().month().year())
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
        }
        .padding(.vertical, 4)
    }
}
