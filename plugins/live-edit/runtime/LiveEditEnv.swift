// live-edit runtime: the environment taps (plan 7 step 3, #6). Copy only, Debug only.
// Every tag records the environment its expression inherits, by serial, through a public `transformEnvironment(\.self)`.
// The inspector's `env <key>` answers, for the selection's tag chain, the value each tag sees and the nearest tag where it
// changes, or that nothing set it (the system default). Writes inside the selection's own expression (its chain, and a
// custom modifier's body such as `typeStyle`) are read from the chain's frozen modifier structs with `Mirror` and applied
// over the tapped environment, so the value is the one the selection is drawn with.
#if DEBUG
    import AppKit
    import SwiftUI

    // MARK: - The tap and what it keeps

    /// The environment each tag inherits, by serial. Written where SwiftUI hands the environment over, read by the inspector.
    enum LiveEditEnvStore {
        nonisolated(unsafe) private static var bySerial: [Int: EnvironmentValues] = [:]
        nonisolated private static let lock = NSLock()
        /// Taps on when built in (`LiveEditSrc.swift`) unless the app was launched with `LIVE_EDIT_ENV_TAPS=0`; `envtaps on|off`
        /// changes it and rebuilds the root (step 3's first `frames` reading, rule 45).
        nonisolated(unsafe) static var tapsOn = built && ProcessInfo.processInfo.environment["LIVE_EDIT_ENV_TAPS"] != "0"

        nonisolated static func record(_ serial: Int, _ env: EnvironmentValues) {
            lock.lock()
            bySerial[serial] = env
            lock.unlock()
        }

        nonisolated static func env(_ serial: Int) -> EnvironmentValues? {
            lock.lock()
            defer { lock.unlock() }
            return bySerial[serial]
        }

        nonisolated static var count: Int {
            lock.lock()
            defer { lock.unlock() }
            return bySerial.count
        }

        nonisolated static func prune(live serials: Set<Int>, upTo settled: Int) {
            lock.lock()
            bySerial = bySerial.filter { $0.key > settled || serials.contains($0.key) }
            lock.unlock()
        }

        nonisolated static func clear() {
            lock.lock()
            bySerial = [:]
            lock.unlock()
        }
    }

    /// What `__src` puts outside every tag. Off, it adds nothing to the graph but the branch.
    struct LiveEditEnvTap {
        let serial: Int
        let on: Bool

        nonisolated init(serial: Int, on: Bool) {
            self.serial = serial
            self.on = on
        }
    }

    extension LiveEditEnvTap: ViewModifier {
        @ViewBuilder func body(content: Content) -> some View {
            if on {
                content.transformEnvironment(\.self) { [serial] env in LiveEditEnvStore.record(serial, env) }
            } else {
                content
            }
        }
    }

    // MARK: - Reading a chain's own writes

    /// A modifier that writes or transforms one environment key: `.font`, `.lineSpacing`, `.environment(\.key, …)` and the
    /// rest expand to these frozen public structs at the app's compile time.
    protocol LiveEditEnvWriting {
        func liveEditApply(_ env: inout EnvironmentValues)
        var liveEditKeyPath: AnyKeyPath { get }
        /// The value written, or nil for a transform.
        var liveEditValue: Any? { get }
        var liveEditValueType: Any.Type { get }
    }

    extension _EnvironmentKeyWritingModifier: LiveEditEnvWriting {
        func liveEditApply(_ env: inout EnvironmentValues) { env[keyPath: keyPath] = value }
        var liveEditKeyPath: AnyKeyPath { keyPath }
        var liveEditValue: Any? { value }
        var liveEditValueType: Any.Type { Value.self }
    }

    extension _EnvironmentKeyTransformModifier: LiveEditEnvWriting {
        func liveEditApply(_ env: inout EnvironmentValues) { transform(&env[keyPath: keyPath]) }
        var liveEditKeyPath: AnyKeyPath { keyPath }
        var liveEditValue: Any? { nil }
        var liveEditValueType: Any.Type { Value.self }
    }

    /// `.foregroundStyle(_:)` on a view.
    protocol LiveEditForegroundSetting {
        var liveEditStyle: AnyShapeStyle { get }
        var liveEditWhat: String { get }
    }

    extension _ForegroundStyleModifier: LiveEditForegroundSetting {
        var liveEditStyle: AnyShapeStyle { AnyShapeStyle(style) }
        var liveEditWhat: String { "foregroundStyle \(LiveEditEnv.short(style))" }
    }

    /// One write in a tag's expression, outermost first, with the tag whose line holds it: the selection's own, or a tag
    /// nested in its chain (a custom modifier's body, a style).
    struct LiveEditEnvWrite {
        enum Kind {
            case env(any LiveEditEnvWriting)
            case foreground(AnyShapeStyle)
            case textFont(Font?)
            case textWeight(Font.Weight?)
            case textColor(Color?)
        }
        let owner: String
        let kind: Kind
        let what: String
    }

    /// What a view is drawn with at one point of a chain: the environment, and a foreground style set on the view itself.
    struct LiveEditEnvState {
        var env: EnvironmentValues
        var foreground: AnyShapeStyle? = nil

        mutating func apply(_ write: LiveEditEnvWrite) {
            switch write.kind {
            case .env(let writer): writer.liveEditApply(&env)
            case .foreground(let style): foreground = style
            case .textFont(let font): env.font = font
            case .textWeight(let weight): env.font = (env.font ?? .body).weight(weight ?? .regular)
            case .textColor(let color): foreground = color.map { AnyShapeStyle($0) }
            }
        }
    }

    // MARK: - The answer

    @MainActor enum LiveEditEnv {
        static let builtIn = ["font", "lineSpacing", "multilineTextAlignment", "controlSize", "foreground"]
        static var keys: [String] { builtIn + LiveEditEnvKeys.names }

        /// One value: the text shown, what equality compares, and the JSON parts.
        struct Value {
            var text: String
            var same: AnyHashable
            var json: [String: Any]
        }

        /// One tag of the selection's chain, selection first.
        struct Tag {
            let key: String
            let name: String
            let serial: Int
            let value: Any?
        }

        nonisolated static func short(_ value: Any) -> String {
            let text = String(describing: value)
            return text.count > 80 ? String(text.prefix(80)) + "…" : text
        }

        static func name(of key: String) -> String {
            var name = key.trimmingCharacters(in: .whitespaces)
            if name.hasPrefix("\\EnvironmentValues.") { name.removeFirst("\\EnvironmentValues.".count) }
            if name.hasPrefix("\\.") { name.removeFirst(2) }
            return name
        }

        /// `env` with no key: every key at once. `env <key>`: one key.
        static func answer(key raw: String?, chain: [Tag]) -> [String: Any] {
            guard let selection = chain.first else { return ["ok": false, "error": "no selection"] }
            guard LiveEditEnvStore.built else {
                return ["ok": false, "error": "built without the taps", "built": false, "selection": selection.key]
            }
            guard LiveEditEnvStore.tapsOn else {
                return ["ok": false, "error": "the environment taps are off (envtaps on)", "selection": selection.key]
            }
            guard let raw, !raw.isEmpty else {
                var all: [String: Any] = [:]
                for key in keys { all[key] = one(key, chain: chain) }
                return ["ok": true, "selection": selection.key, "keys": all, "fontPoints": pointsAvailable]
            }
            let key = name(of: raw)
            guard keys.contains(key) else {
                return ["ok": false, "error": "not a key the taps read", "key": key, "keys": keys]
            }
            var out = one(key, chain: chain)
            out["ok"] = true
            out["selection"] = selection.key
            return out
        }

        /// Off only in tests, to read the answer an older macOS gets.
        static var resolvesFonts = true

        static var pointsAvailable: Bool {
            if #available(macOS 26, *) { return resolvesFonts }
            return false
        }

        /// The selection's value of `key`, where it changes, and each tag's value up the chain.
        static func one(_ key: String, chain: [Tag]) -> [String: Any] {
            let selection = chain[0]
            var out: [String: Any] = ["key": key]
            guard let inherited = LiveEditEnvStore.env(selection.serial) else {
                out["error"] = "the selection's tap has not run yet"
                return out
            }
            // 1. Writes in the selection's own expression, applied outermost first over what it inherits. The innermost one
            // that changes the value decides it.
            let writes = selection.value.map { chainWrites(of: $0, owner: selection.key) } ?? []
            var state = LiveEditEnvState(env: inherited)
            var before = value(key, state)
            var setBy: LiveEditEnvWrite?
            for write in writes {
                state.apply(write)
                let after = value(key, state)
                if after.same != before.same { setBy = write }
                before = after
            }
            let drawn = value(key, state)
            out["value"] = drawn.json
            out["text"] = drawn.text
            var rows: [[String: Any]] = [["key": selection.key, "name": selection.name, "inherits": value(key, LiveEditEnvState(env: inherited)).text, "drawn": drawn.text]]
            if let setBy {
                out["setAt"] = setBy.owner
                out["by"] = setBy.what
                out["where"] = setBy.owner == selection.key ? "selection" : "inside"
            }
            // 2. Inherited: walk out to the tag where what is inherited changes.
            var child = selection
            var childValue = value(key, LiveEditEnvState(env: inherited))
            for tag in chain.dropFirst() {
                guard let env = LiveEditEnvStore.env(tag.serial) else {
                    rows.append(["key": tag.key, "name": tag.name, "inherits": NSNull(), "note": "not tapped"])
                    child = tag
                    continue
                }
                let here = value(key, LiveEditEnvState(env: env))
                rows.append(["key": tag.key, "name": tag.name, "inherits": here.text])
                if out["setAt"] == nil, here.same != childValue.same {
                    // The value changes between this tag's tap and its child's: in this tag's own chain, or else in code
                    // between them that carries no tag.
                    let own = tag.value.map { chainWrites(of: $0, owner: tag.key) } ?? []
                    var s = LiveEditEnvState(env: env)
                    var b = here
                    var by: LiveEditEnvWrite?
                    for write in own {
                        s.apply(write)
                        let a = value(key, s)
                        if a.same != b.same { by = write }
                        b = a
                    }
                    if let by, b.same == childValue.same {
                        out["setAt"] = by.owner
                        out["by"] = by.what
                        out["where"] = "above"
                    } else {
                        out["setAt"] = tag.key
                        out["where"] = "above, untagged"
                        out["between"] = [tag.key, child.key]
                    }
                }
                child = tag
                childValue = here
            }
            if out["setAt"] == nil {
                let fallback = value(key, LiveEditEnvState(env: EnvironmentValues()))
                // No foreground style set anywhere: the system's, whatever colour the appearance gives it.
                let outer = chain.last.flatMap { LiveEditEnvStore.env($0.serial) }
                let noStyle = key == "foreground" && outer.map { !String(describing: $0).contains("ForegroundStyleKey") } == true
                if noStyle || fallback.same == childValue.same {
                    out["setAt"] = "default"
                    out["where"] = "default"
                } else {
                    // Set above the outermost tag: by the host or code with no tags.
                    out["setAt"] = "above the outermost tag"
                    out["where"] = "above, untagged"
                    out["default"] = fallback.text
                }
            }
            out["chain"] = rows
            return out
        }

        // MARK: Values

        static func value(_ key: String, _ state: LiveEditEnvState) -> Value {
            let env = state.env
            switch key {
            case "font": return font(env)
            case "lineSpacing": return plain(env.lineSpacing)
            case "multilineTextAlignment": return plain(env.multilineTextAlignment)
            case "controlSize": return plain(env.controlSize)
            case "foreground": return swatch(state)
            default:
                guard let v = LiveEditEnvKeys.read(env)[key] else { return Value(text: "unread", same: "unread", json: [:]) }
                return plain(v)
            }
        }

        static func plain(_ v: Any) -> Value {
            let text = short(v)
            var json: [String: Any] = ["text": text]
            if let n = v as? CGFloat { json["number"] = Double(n) }
            if let n = v as? Double { json["number"] = n }
            if let n = v as? Int { json["number"] = n }
            return Value(text: text, same: AnyHashable(text), json: json)
        }

        static let weights: [(Font.Weight, String)] = [
            (.ultraLight, "ultraLight"), (.thin, "thin"), (.light, "light"), (.regular, "regular"), (.medium, "medium"),
            (.semibold, "semibold"), (.bold, "bold"), (.heavy, "heavy"), (.black, "black"),
        ]

        /// `Font.Weight`'s value has no public getter; a resolved weight carries a Float's rounding (0.30000001 for
        /// semibold), so the nearest named weight within 0.01 names it.
        static func weightName(_ weight: Font.Weight) -> String {
            if let named = weights.first(where: { $0.0 == weight }) { return named.1 }
            func number(_ w: Font.Weight) -> Double? {
                guard let v = Mirror(reflecting: w).children.first(where: { $0.label == "value" })?.value else { return nil }
                return (v as? Double) ?? (v as? CGFloat).map(Double.init) ?? (v as? Float).map(Double.init)
            }
            if let n = number(weight),
                let named = weights.compactMap({ w in number(w.0).map { (abs($0 - n), w.1) } }).min(by: { $0.0 < $1.0 }),
                named.0 < 0.01
            {
                return named.1
            }
            return short(weight)
        }

        /// The font: on macOS 26 and later resolved to points, weight and face. Below, the points are absent and the answer
        /// says so, never 0.
        static func font(_ env: EnvironmentValues) -> Value {
            let set = env.font
            var json: [String: Any] = ["set": set != nil]
            let font = set ?? .body
            var text = set == nil ? "default (body)" : "font"
            let asked = set.map(requested) ?? [:]
            if !asked.isEmpty { json["requested"] = asked }
            if #available(macOS 26, *), resolvesFonts {
                let resolved = font.resolve(in: env.fontResolutionContext)
                let weight = weightName(resolved.weight)
                let face = CTFontCopyPostScriptName(resolved.ctFont) as String
                let family = CTFontCopyFamilyName(resolved.ctFont) as String
                json["points"] = Double(resolved.pointSize)
                json["weight"] = weight
                json["face"] = face
                json["family"] = family
                json["italic"] = resolved.isItalic
                text = "\(set == nil ? "default (body) " : "")\(Self.number(resolved.pointSize)) pt \(weight) \(face)"
                if let name = asked["name"] as? String, !sameFamily(name, family: family, face: face) {
                    // The font asked for isn't installed: SwiftUI draws a fallback, and the drawn weight is the fallback's.
                    json["fallback"] = true
                    let size = (asked["size"] as? Double).map { Self.number(CGFloat($0)) + " pt " } ?? ""
                    text = "\(size)\(asked["weight"] as? String ?? "") \(name) (drawn as \(face): \(name) isn't installed)"
                }
                json["text"] = text
                return Value(text: text, same: AnyHashable(set.map { AnyHashable($0) } ?? AnyHashable("nil")), json: json)
            }
            json["points"] = NSNull()
            json["pointsNote"] = "the points need macOS 26 (Font.resolve(in:)); this Mac runs an older macOS"
            if let name = asked["name"] as? String { text += " \(name)" }
            if let weight = asked["weight"] as? String { text += " \(weight)" }
            json["text"] = text
            return Value(text: text, same: AnyHashable(set.map { AnyHashable($0) } ?? AnyHashable("nil")), json: json)
        }

        static func sameFamily(_ name: String, family: String, face: String) -> Bool {
            func squash(_ s: String) -> String { s.lowercased().filter { $0.isLetter || $0.isNumber } }
            let n = squash(name)
            return squash(family).contains(n) || squash(face).contains(n) || n.contains(squash(family))
        }

        /// What the font asks for, read from the `Font` value's own structure (its providers and modifiers; a debug
        /// shape, not API): the custom face's name, the size, and the weight a `.weight(_:)` or a system font gives it.
        /// It says what the source wrote even when the face isn't installed, and below macOS 26 it is all there is.
        static func requested(_ font: Font) -> [String: Any] {
            var out: [String: Any] = [:]
            var modifierWeight: Font.Weight?
            func walk(_ v: Any, _ depth: Int) {
                guard depth < 10 else { return }
                let typeName = liveEditTypeName(type(of: v))
                let children = Mirror(reflecting: v).children
                if typeName.hasPrefix("NamedProvider") {
                    for c in children {
                        if c.label == "name", let n = c.value as? String { out["name"] = n }
                        if c.label == "size", let n = c.value as? CGFloat { out["size"] = Double(n) }
                    }
                } else if typeName.hasPrefix("SystemProvider") {
                    for c in children {
                        if c.label == "size", let n = c.value as? CGFloat { out["size"] = Double(n) }
                        if c.label == "weight", let w = unwrap(c.value) as? Font.Weight, out["weight"] == nil {
                            out["systemWeight"] = weightName(w)
                        }
                    }
                } else if typeName.hasPrefix("WeightModifier") {
                    // The outermost `.weight(_:)` is met first and wins.
                    if modifierWeight == nil, let w = children.first(where: { $0.label == "weight" })?.value as? Font.Weight {
                        modifierWeight = w
                    }
                } else if typeName.hasPrefix("TextStyleProvider") {
                    if let style = children.first(where: { $0.label == "textStyle" })?.value { out["style"] = short(style) }
                }
                for c in children { walk(c.value, depth + 1) }
            }
            walk(font, 0)
            if let w = modifierWeight { out["weight"] = weightName(w) } else if let w = out["systemWeight"] { out["weight"] = w }
            out["systemWeight"] = nil
            return out
        }

        static func number(_ v: CGFloat) -> String {
            v == v.rounded() ? String(Int(v)) : String(format: "%.2f", Double(v))
        }

        /// The foreground colour, from a 1×1 swatch drawn with the captured environment (solid colours only).
        static func swatch(_ state: LiveEditEnvState) -> Value {
            var styleName = state.foreground.map { short($0) } ?? ""
            if state.foreground == nil {
                // The inherited style's type shows only in the environment's debug text; enough to tell a gradient.
                let line = String(describing: state.env).split(separator: "\n").first { $0.contains("ForegroundStyleKey") }
                styleName = line.map(String.init) ?? ""
            }
            if ["Gradient", "Material", "ImagePaint"].contains(where: { styleName.contains($0) }) {
                return Value(text: "not a solid colour", same: AnyHashable("not solid " + styleName),
                             json: ["text": "not a solid colour", "solid": false])
            }
            let view = Rectangle().fill(state.foreground ?? AnyShapeStyle(.foreground)).frame(width: 1, height: 1)
                .environment(\.self, state.env)
            let renderer = ImageRenderer(content: view)
            renderer.scale = 1
            guard let image = renderer.cgImage, let space = CGColorSpace(name: CGColorSpace.sRGB) else {
                return Value(text: "unavailable", same: "unavailable", json: ["text": "unavailable"])
            }
            var px = [UInt8](repeating: 0, count: 4)
            let drawn: Bool = px.withUnsafeMutableBytes { buf in
                guard let ctx = CGContext(data: buf.baseAddress, width: 1, height: 1, bitsPerComponent: 8, bytesPerRow: 4,
                                          space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
                else { return false }
                ctx.draw(image, in: CGRect(x: 0, y: 0, width: 1, height: 1))
                return true
            }
            guard drawn else { return Value(text: "unavailable", same: "unavailable", json: ["text": "unavailable"]) }
            let a = Int(px[3])
            func straight(_ c: UInt8) -> Int { a == 0 ? 0 : min(255, Int((Double(c) * 255 / Double(a)).rounded())) }
            let (r, g, b) = (straight(px[0]), straight(px[1]), straight(px[2]))
            let hex = String(format: "#%02X%02X%02X", r, g, b)
            let text = a == 255 ? hex : "\(hex) alpha \(a)"
            return Value(text: text, same: AnyHashable(text),
                         json: ["text": text, "hex": hex, "rgba": [r, g, b, a], "solid": true])
        }

        // MARK: The chain's own writes

        /// The writes in a tag's expression, outermost first, each with the tag key whose line holds it.
        static func chainWrites(of value: Any, owner: String) -> [LiveEditEnvWrite] {
            var out: [LiveEditEnvWrite] = []
            var owner = owner
            var current: Any = value
            for _ in 0..<200 {
                current = liveEditUnwrap(current)
                let typeName = liveEditTypeName(type(of: current))
                if typeName.hasPrefix("ModifiedContent<") {
                    let mirror = Mirror(reflecting: current)
                    guard let content = mirror.children.first(where: { $0.label == "content" })?.value,
                        let modifier = mirror.children.first(where: { $0.label == "modifier" })?.value
                    else { break }
                    let modifierName = liveEditTypeName(type(of: modifier))
                    if modifierName.hasPrefix("_IdentifiedModifier"), let key = tagKey(in: modifier) {
                        owner = key
                    } else if let writer = modifier as? any LiveEditEnvWriting {
                        out.append(LiveEditEnvWrite(owner: owner, kind: .env(writer), what: describe(writer)))
                    } else if let fg = modifier as? any LiveEditForegroundSetting {
                        out.append(LiveEditEnvWrite(owner: owner, kind: .foreground(fg.liveEditStyle), what: fg.liveEditWhat))
                    }
                    current = content
                    continue
                }
                if typeName == "Text" { out += textWrites(current, owner: owner) }
                break
            }
            return out
        }

        /// A `Text`'s own modifiers: `.font`, `.fontWeight` and `.foregroundColor` written on a `Text` stay in the Text.
        static func textWrites(_ text: Any, owner: String) -> [LiveEditEnvWrite] {
            guard let list = Mirror(reflecting: text).children.first(where: { $0.label == "modifiers" })?.value else { return [] }
            var out: [LiveEditEnvWrite] = []
            // A Text's modifiers apply first to last, so the last one written wins.
            for modifier in Mirror(reflecting: list).children.map(\.value) {
                guard let payload = Mirror(reflecting: modifier).children.first, let label = payload.label else { continue }
                switch label {
                case "font": out.append(LiveEditEnvWrite(owner: owner, kind: .textFont(unwrap(payload.value) as? Font), what: "Text.font"))
                case "weight":
                    out.append(LiveEditEnvWrite(owner: owner, kind: .textWeight(unwrap(payload.value) as? Font.Weight), what: "Text.fontWeight"))
                case "color":
                    out.append(LiveEditEnvWrite(owner: owner, kind: .textColor(unwrap(payload.value) as? Color), what: "Text.foregroundColor"))
                default: continue
                }
            }
            return out
        }

        private static func unwrap(_ v: Any) -> Any? {
            let m = Mirror(reflecting: v)
            guard m.displayStyle == .optional else { return v }
            return m.children.first?.value
        }

        /// The SDK's own key paths print as `<computed 0x… (Type)>`; these are named.
        static let knownPaths: [(AnyKeyPath, String)] = [
            (\EnvironmentValues.font, "font"), (\EnvironmentValues.lineSpacing, "lineSpacing"),
            (\EnvironmentValues.multilineTextAlignment, "multilineTextAlignment"),
            (\EnvironmentValues.controlSize, "controlSize"), (\EnvironmentValues.lineLimit, "lineLimit"),
            (\EnvironmentValues.truncationMode, "truncationMode"), (\EnvironmentValues.textCase, "textCase"),
            (\EnvironmentValues.minimumScaleFactor, "minimumScaleFactor"), (\EnvironmentValues.imageScale, "imageScale"),
            (\EnvironmentValues.isEnabled, "isEnabled"), (\EnvironmentValues.colorScheme, "colorScheme"),
        ]

        /// `.environment(\.contentMargin, 12)` → `contentMargin = 12.0`; `.font(…)` → `font = …`.
        static func describe(_ writer: any LiveEditEnvWriting) -> String {
            var path = knownPaths.first { $0.0 == writer.liveEditKeyPath }?.1 ?? String(describing: writer.liveEditKeyPath)
            if path.hasPrefix("\\EnvironmentValues.") { path.removeFirst("\\EnvironmentValues.".count) }
            if path.contains("<computed") { path = "(\(writer.liveEditValueType))" }
            guard let value = writer.liveEditValue else { return "\(path) transformed" }
            return "\(path) = \(short(value))"
        }

        /// `_IdentifiedModifier<__DesignTimeSelectionIdentifier>` → `Module/File.swift:L:C`.
        static func tagKey(in modifier: Any) -> String? {
            var current: Any = modifier
            for _ in 0..<4 {
                if let s = current as? String { return String(s.split(separator: "#").first ?? "") }
                guard let first = Mirror(reflecting: current).children.first?.value else { return nil }
                current = first
            }
            return nil
        }
    }
#endif
