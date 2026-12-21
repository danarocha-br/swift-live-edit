// Slice 7 step 13: the runtime staged without the taps (`notaps/LiveEditSrc.swift`), compiled with this file and run
// offscreen. Prints one JSON object for tests/helper/test_envkeys.py: what `__src` returns and what `env` answers.
import AppKit
import SwiftUI

let view = __src(Text("x"), "App/Row.swift:3:9")
let tag = LiveEditEnv.Tag(key: "App/Row.swift:3:9", name: "Text", serial: LiveEditRegistry.lastSerial, value: nil)
let out: [String: Any] = [
    "type": String(describing: type(of: view)),
    "built": LiveEditEnvStore.built,
    "tapsOn": LiveEditEnvStore.tapsOn,
    "env": LiveEditEnv.answer(key: "font", chain: [tag]),
]
let data = try JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])
print(String(decoding: data, as: UTF8.self))
