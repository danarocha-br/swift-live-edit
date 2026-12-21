// live-edit runtime: the value override (spec 4.2). Copy only, Debug only. Ported from the spike's SpikeLive20.
//
// The generator routes chosen layout numbers and tokens through `__v(key, value)`, so a value set here replaces the one in the
// source where it stands: no outer modifier, so a padding is never applied twice. One observable box per key: only the
// bodies that read that site run again (the global redraw felt "Laggy" to the user), and a burst of values is applied once per
// run-loop turn.
#if DEBUG
    import Foundation
    import Observation
    import SwiftUI

    public enum LiveEditValues {
        nonisolated(unsafe) static var values: [String: Double] = [:]
        nonisolated(unsafe) static var boxes: [String: Box] = [:]
        nonisolated(unsafe) static var pending: [String: Double?] = [:]
        nonisolated(unsafe) static var scheduled = false

        @Observable final class Box {
            var value: Double?
            init(_ value: Double?) { self.value = value }
        }

        nonisolated static func read(_ key: StaticString, _ fallback: Double) -> Double {
            guard Thread.isMainThread else { return fallback }
            let name = key.description
            return MainActor.assumeIsolated {
                let box = boxes[name] ?? {
                    let made = Box(values[name])
                    boxes[name] = made
                    return made
                }()
                return box.value ?? fallback  // Observation records this box only.
            }
        }

        /// A nil value clears the key. Applied on the next run-loop turn, once for a burst.
        @MainActor static func set(_ changes: [String: Double?]) -> Int {
            for (key, value) in changes { pending[key] = value }
            if !scheduled {
                scheduled = true
                DispatchQueue.main.async {
                    MainActor.assumeIsolated {
                        let batch = pending
                        pending = [:]
                        scheduled = false
                        for (key, value) in batch {
                            values[key] = value
                            if let box = boxes[key] { box.value = value } else { boxes[key] = Box(value) }
                        }
                    }
                }
            }
            return changes.count
        }

        /// Every override off: after a relaunch the helper sends again the ones it still holds.
        @MainActor static func clearAll() -> Int {
            let keys = Array(values.keys)
            return set(Dictionary(uniqueKeysWithValues: keys.map { ($0, nil as Double?) }))
        }
    }

    public func __v(_ key: StaticString, _ value: CGFloat) -> CGFloat { CGFloat(LiveEditValues.read(key, Double(value))) }
    public func __vd(_ key: StaticString, _ value: Double) -> Double { LiveEditValues.read(key, value) }
#endif
