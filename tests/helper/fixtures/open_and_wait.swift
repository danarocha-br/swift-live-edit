// A tiny opener for the datacheck tests (not the stand-in app). It holds no Tidepool data: it opens the file named by
// STANDIN_OPEN after STANDIN_DELAY seconds, prints the moment it opened it, and waits to be stopped.
// Slice 3 (step 11): STANDIN_OPEN2 is opened STANDIN_GAP seconds after the first (the lock, then the database; or the
// private file, then a real one 30 s after the pass). STANDIN_MARKER is written by its termination handlers (SIGTERM and a
// normal exit), so a SIGKILL leaves no marker.
import Foundation

let env = ProcessInfo.processInfo.environment
guard let path = env["STANDIN_OPEN"] else {
    print("stand-in: STANDIN_OPEN not set")
    exit(2)
}
let marker = env["STANDIN_MARKER"]

func writeMarker() {
    if let marker { FileManager.default.createFile(atPath: marker, contents: Data("terminated\n".utf8)) }
}

signal(SIGTERM) { _ in
    writeMarker()
    exit(0)
}
atexit { writeMarker() }

Thread.sleep(forTimeInterval: Double(env["STANDIN_DELAY"] ?? "1") ?? 1)
// Printed before the open: a watcher may kill this process before anything after the open runs.
print("stand-in opening \(path) at \(String(format: "%.3f", Date().timeIntervalSince1970))")
fflush(stdout)
let fd = open(path, O_RDWR | O_CREAT, 0o600)
print("stand-in opened \(path) at \(String(format: "%.3f", Date().timeIntervalSince1970)) fd \(fd)")
fflush(stdout)
if let second = env["STANDIN_OPEN2"] {
    Thread.sleep(forTimeInterval: Double(env["STANDIN_GAP"] ?? "1") ?? 1)
    let fd2 = open(second, O_RDWR | O_CREAT, 0o600)
    print("stand-in opened \(second) at \(String(format: "%.3f", Date().timeIntervalSince1970)) fd \(fd2)")
    fflush(stdout)
}
Thread.sleep(forTimeInterval: 60)
close(fd)
print("stand-in exited normally")
