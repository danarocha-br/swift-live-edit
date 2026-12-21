import Foundation
import SQLite3

/// A tiny SQLite store: one `notes` table. It opens the file `DatabaseFile.current.url` names and nothing else.
@MainActor
final class NoteStore: ObservableObject {
    struct Note: Identifiable {
        let id: Int64
        let text: String
    }

    @Published private(set) var notes: [Note] = []
    @Published private(set) var status: String = ""

    let fileURL: URL
    private var handle: OpaquePointer?
    private var lock: DatabaseLock?
    private var writeLoop: Timer?

    init(file: DatabaseFile = .current) {
        fileURL = file.url
        let folder = fileURL.deletingLastPathComponent()
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try FileManager.default.createDirectory(at: folder.appending(path: "Backups"), withIntermediateDirectories: true)
        } catch {
            status = "Could not create the data folder: \(error.localizedDescription)"
            return
        }
        guard let lock = DatabaseLock(besides: fileURL) else {
            status = "Another stand-in is using this database."
            return
        }
        self.lock = lock
        guard sqlite3_open(fileURL.path, &handle) == SQLITE_OK else {
            status = "Could not open the database."
            return
        }
        // WAL, as Tidepool's GRDB pool (slice 3 plan, step 2): the open-app tests mirror it.
        exec("PRAGMA journal_mode=WAL")
        exec("CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL)")
        reload()
        // Test hook (slice 3 step 11): a `standin-write-loop` file beside the database makes the app write a note every
        // 50 ms, so a test can kill it mid-write. Off unless that file exists in the folder the app was pointed at.
        if FileManager.default.fileExists(atPath: folder.appending(path: "standin-write-loop").path) {
            writeLoop = Timer.scheduledTimer(withTimeInterval: 0.05, repeats: true) { [weak self] _ in
                MainActor.assumeIsolated { self?.add("loop \(Date().timeIntervalSince1970)") }
            }
        }
    }

    func add(_ text: String) {
        var statement: OpaquePointer?
        guard sqlite3_prepare_v2(handle, "INSERT INTO notes (text) VALUES (?)", -1, &statement, nil) == SQLITE_OK else { return }
        sqlite3_bind_text(statement, 1, text, -1, unsafeBitCast(-1, to: sqlite3_destructor_type.self))
        sqlite3_step(statement)
        sqlite3_finalize(statement)
        reload()
    }

    func reload() {
        var statement: OpaquePointer?
        guard sqlite3_prepare_v2(handle, "SELECT id, text FROM notes ORDER BY id", -1, &statement, nil) == SQLITE_OK else { return }
        var rows: [Note] = []
        while sqlite3_step(statement) == SQLITE_ROW {
            let text = sqlite3_column_text(statement, 1).map { String(cString: $0) } ?? ""
            rows.append(Note(id: sqlite3_column_int64(statement, 0), text: text))
        }
        sqlite3_finalize(statement)
        notes = rows
    }

    private func exec(_ sql: String) {
        sqlite3_exec(handle, sql, nil, nil, nil)
    }
}
