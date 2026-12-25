import Design
import SwiftUI

/// A row's title, and its date under it.
public struct NoteHeading: View {
    private let title: String
    private let date: Date?

    public init(title: String, date: Date?) {
        self.title = title
        self.date = date
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: NoteMetrics.lineGap) {
            Text(title)
                .font(.headline)
                .lineLimit(1)
            if let date {
                Text(date, format: .dateTime.day().month().year())
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, NoteMetrics.gap)
    }
}
