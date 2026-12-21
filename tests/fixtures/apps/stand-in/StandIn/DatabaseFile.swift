import Foundation

/// The database a launch uses, chosen by the launch arguments.
///
/// This is the stand-in's single data-file anchor. It has the same shape as the anchor the `dataRedirect`
/// template targets in a real app: an enum whose cases are file names, a `current` that picks one, and a
/// computed `var url: URL {` that is the only place the app builds a path in Application Support.
enum DatabaseFile: String {
    case real = "stand-in.sqlite"
    case seed = "stand-in-seed.sqlite"

    static var current: DatabaseFile {
        #if DEBUG
            if ProcessInfo.processInfo.arguments.contains("-seed") { return .seed }
        #endif
        return .real
    }

    var url: URL {
        URL.applicationSupportDirectory.appending(path: "live-edit-stand-in/\(rawValue)")
    }
}
