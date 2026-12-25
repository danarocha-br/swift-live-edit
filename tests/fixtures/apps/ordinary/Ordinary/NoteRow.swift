import Design
import NoteViews
import SwiftUI

struct NoteRow: View {
    let note: Note
    @AppStorage("showDates") private var showDates = true

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            if note.pinned {
                PinMark()
            }
            NoteHeading(title: note.title, date: showDates ? note.created : nil)
        }
    }
}
