// live-edit runtime: the bridge to the helper (spec 2.7, 2.9). The app dials the helper's Unix socket in a per-user 0700
// folder and answers its requests over that one connection, so no port is opened and no web page reaches the app.
// Copy only, Debug only. Ported from the spike's InspectorBridge.
#if DEBUG
    import AppKit
    import Foundation
    import Network

    @MainActor final class LiveEditBridge {
        /// Searched for in a Release binary; it must never be found there.
        static let marker = "LIVE-EDIT-BRIDGE"
        private static var shared: LiveEditBridge?

        private let path: String
        private var connection: NWConnection?
        private var buffer = Data()

        private init(path: String) { self.path = path }

        static func start() {
            guard shared == nil, let folder = ProcessInfo.processInfo.environment["LIVE_EDIT_BRIDGE_DIR"] else { return }
            let bridge = LiveEditBridge(path: (folder as NSString).appendingPathComponent("app.sock"))
            shared = bridge
            bridge.connect()
        }

        private func connect() {
            let connection = NWConnection(to: .unix(path: path), using: .tcp)
            self.connection = connection
            buffer = Data()
            connection.stateUpdateHandler = { [weak self] state in
                MainActor.assumeIsolated {
                    switch state {
                    case .ready: self?.sayHello()
                    case .failed, .waiting: self?.retry()
                    default: break
                    }
                }
            }
            connection.start(queue: .main)
            receive(on: connection)
        }

        /// The helper may restart; the app dials again every second.
        private func retry() {
            guard connection != nil else { return }
            connection?.cancel()
            connection = nil
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in
                MainActor.assumeIsolated { self?.connect() }
            }
        }

        private func sayHello() {
            send([
                "type": "hello", "marker": Self.marker, "pid": Int(ProcessInfo.processInfo.processIdentifier),
                "bundle": Bundle.main.bundleIdentifier ?? "", "generation": LiveEditReload.shared.generation,
            ])
        }

        private func receive(on connection: NWConnection) {
            connection.receive(minimumIncompleteLength: 1, maximumLength: 1 << 16) { [weak self] data, _, done, error in
                MainActor.assumeIsolated {
                    guard let self, connection === self.connection else { return }
                    if let data { self.take(data) }
                    if done || error != nil { self.retry() } else { self.receive(on: connection) }
                }
            }
        }

        private func take(_ data: Data) {
            buffer.append(data)
            while let end = buffer.firstIndex(of: UInt8(ascii: "\n")) {
                let line = buffer[buffer.startIndex..<end]
                buffer = Data(buffer[buffer.index(after: end)...])
                guard let request = (try? JSONSerialization.jsonObject(with: Data(line))) as? [String: Any] else { continue }
                let words = (request["cmd"] as? String ?? "").split(separator: " ").map(String.init)
                var reply: [String: Any]
                switch words.first ?? "" {
                case "insp":
                    reply = LiveEditInspector.shared.answer(Array(words.dropFirst()), request["args"] as? [String: Any] ?? [:])
                case "ping":
                    reply = ["ok": true, "t": Date().timeIntervalSince1970, "generation": LiveEditReload.shared.generation]
                case "windows":
                    reply = ["ok": true, "windows": NSApp.windows.map { window -> [String: Any] in
                        [
                            "number": window.windowNumber, "title": window.title, "visible": window.isVisible,
                            "key": window.isKeyWindow, "class": String(describing: type(of: window)),
                            "frame": [window.frame.minX, window.frame.minY, window.frame.width, window.frame.height].map(Double.init),
                        ]
                    }]
                case "live":
                    // The override (spec 4.2): numbers by site key, shown on the next run-loop turn.
                    let raw = (request["args"] as? [String: Any])?["values"] as? [String: Any] ?? [:]
                    var changes: [String: Double?] = [:]
                    for (key, value) in raw { changes[key] = (value as? NSNumber)?.doubleValue }
                    reply = ["ok": true, "set": LiveEditValues.set(changes)]
                case "liveClear":
                    let keys = (request["args"] as? [String: Any])?["keys"] as? [String] ?? []
                    reply = ["ok": true, "cleared": keys.isEmpty
                        ? LiveEditValues.clearAll() : LiveEditValues.set(Dictionary(uniqueKeysWithValues: keys.map { ($0, nil as Double?) }))]
                case "branches":
                    // Plan 5 step 6: which branch of each value ternary is on screen.
                    let keys = (request["args"] as? [String: Any])?["keys"] as? [String] ?? []
                    reply = ["ok": true, "branches": LiveEditBranches.answer(keys)]
                case "reset":
                    // The reset route (spec 4.4): the root gets a new identity, so code that ran when it appeared runs again.
                    reply = ["ok": true, "resets": LiveEditReload.shared.resetRoot()]
                case "quit":
                    // The quit event (spec 1.7): the app closes itself.
                    reply = ["ok": true]
                    DispatchQueue.main.async { NSApp.terminate(nil) }
                default:
                    reply = ["ok": false, "error": "unknown command"]
                }
                reply["id"] = request["id"]
                reply["type"] = "reply"
                send(reply)
            }
        }

        private func send(_ object: [String: Any]) {
            guard let connection, let data = try? JSONSerialization.data(withJSONObject: object) else { return }
            connection.send(content: data + Data("\n".utf8), completion: .contentProcessed { _ in })
        }
    }
#endif
