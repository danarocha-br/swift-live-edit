import Design
import SwiftUI

/// The open note's title and text.
public struct NoteEditor: View {
    @Binding private var title: String
    @Binding private var text: String
    private let fontSize: Double

    public init(title: Binding<String>, text: Binding<String>, fontSize: Double) {
        _title = title
        _text = text
        self.fontSize = fontSize
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: NoteMetrics.gap) {
            TextField("Title", text: $title)
                .font(.title2.bold())
                .textFieldStyle(.plain)
            TextEditor(text: $text)
                .font(.system(size: fontSize))
                .scrollContentBackground(.hidden)
        }
        .padding(NoteMetrics.detailPadding)
    }
}
