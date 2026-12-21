import Darwin
import Foundation

/// An exclusive `flock` on a lock file beside the database, held for the life of the process.
/// The lock path derives from the database URL, as it does in the app this fixture mirrors.
final class DatabaseLock {
    private let descriptor: Int32

    init?(besides database: URL) {
        let lock = database.deletingLastPathComponent().appending(path: "stand-in.lock")
        let fd = open(lock.path, O_RDWR | O_CREAT, 0o600)
        guard fd >= 0, flock(fd, LOCK_EX | LOCK_NB) == 0 else { return nil }
        descriptor = fd
    }

    deinit { close(descriptor) }
}
