import CoreGraphics

/// The note views' measures. Changing one changes every view that reads it.
public enum NoteMetrics {
    /// Between a note's title and its text, above and below a row, and above and below the list.
    public static let gap: CGFloat = 8
    /// Between the lines of a row: the title and the date.
    public static let lineGap: CGFloat = 2
    /// Around the open note.
    public static let detailPadding: CGFloat = 20
}
