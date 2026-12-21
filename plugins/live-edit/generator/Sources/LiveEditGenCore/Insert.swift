// Insert and remove (plan 7 step 6, #9): a modifier into a view's chain in #9's group order, a labelled argument into an init
// or a modifier call in its declared order, a whole font modifier call filled from given values; and the removal a set row's
// "Reset to default" names. Each is one byte range of the real file, checked against the file's text before and after
// (rule 31), as the value splice is.
import Foundation
import SwiftParser
import SwiftSyntax

/// #9's fixed order. A new modifier goes right after the last modifier of its own group or an earlier one; a modifier
/// outside the groups (`.fixedSize`, `.id`, a custom modifier) keeps its place and isn't counted.
public enum ChainOrder {
    /// 1: the view's own modifiers, before any `View` modifier: Text's font, weight, colour, letter spacing, italic; a
    /// shape's fill and stroke; an image's own. A font modifier counts here (#10 §7).
    static let own: [String] = [
        "font", "fontWeight", "fontWidth", "fontDesign", "bold", "italic", "foregroundStyle", "foregroundColor", "kerning",
        "tracking", "baselineOffset", "underline", "strikethrough", "monospaced", "monospacedDigit", "textScale",
        "fill", "stroke", "strokeBorder", "trim", "inset", "resizable", "renderingMode", "interpolation", "antialiased",
        "symbolRenderingMode", "symbolVariant", "imageScale",
    ]
    /// 2: text layout.
    static let textLayout: [String] = [
        "lineSpacing", "lineHeight", "multilineTextAlignment", "lineLimit", "truncationMode", "minimumScaleFactor",
        "allowsTightening", "textCase",
    ]
    /// 3: padding, then frame; an environment override sits with them (J3, 3 Dec).
    static let layout: [String: Double] = ["padding": 3.0, "frame": 3.1, "environment": 3.2]
    /// 4: background, border, clip.
    static let surface: [String] = ["background", "border", "clipShape", "clipped", "cornerRadius"]
    /// 5: shadow, opacity, offset.
    static let effects: [String] = ["shadow", "opacity", "offset"]

    static let table: [String: Double] = {
        var out: [String: Double] = [:]
        for name in own { out[name] = 1 }
        for name in textLayout { out[name] = 2 }
        for (name, rank) in layout { out[name] = rank }
        for name in surface { out[name] = 4 }
        for name in effects { out[name] = 5 }
        return out
    }()

    /// A modifier's place in #9's order, or nil outside the groups.
    public static func rank(_ name: String, fontModifiers: Set<String> = []) -> Double? {
        fontModifiers.contains(name) ? 1 : table[name]
    }

    /// In a style's body (`configuration.label…`), an offset moves the label inside the control: it goes after the label's
    /// own and text layout modifiers, before padding, frame and background (step 14, #1 and #9). Last, it moved the whole
    /// control, background and all.
    static let labelOffset: Double = 2.9

    /// The rank a new modifier takes in a chain whose root is `root`.
    static func insertRank(_ name: String, root: String, fontModifiers: Set<String>) -> Double? {
        if name == "offset", root == "configuration.label" { return labelOffset }
        return rank(name, fontModifiers: fontModifiers)
    }

    /// SwiftUI's own argument order for the inits the panel adds to (#9 §5). `_` stands for one unlabelled argument.
    public static let initOrders: [String: [String]] = [
        "VStack": ["alignment", "spacing", "content"],
        "HStack": ["alignment", "spacing", "content"],
        "ZStack": ["alignment", "content"],
        "LazyVStack": ["alignment", "spacing", "pinnedViews", "content"],
        "LazyHStack": ["alignment", "spacing", "pinnedViews", "content"],
        "Grid": ["alignment", "horizontalSpacing", "verticalSpacing", "content"],
        "GridRow": ["alignment", "content"],
        "LazyVGrid": ["columns", "alignment", "spacing", "pinnedViews", "content"],
        "LazyHGrid": ["rows", "alignment", "spacing", "pinnedViews", "content"],
        "RoundedRectangle": ["cornerRadius", "cornerSize", "style"],
        "UnevenRoundedRectangle": [
            "cornerRadii", "topLeadingRadius", "bottomLeadingRadius", "bottomTrailingRadius", "topTrailingRadius", "style",
        ],
        "Capsule": ["style"],
        "Spacer": ["minLength"],
        "ScrollView": ["_", "showsIndicators", "content"],
    ]
}

/// One parameter of a font modifier, as the index reports it: no label means an unlabelled (`_`) parameter.
public struct InsertParam: Sendable {
    public var name: String
    public var label: String?
    public var hasDefault: Bool
    public init(name: String, label: String?, hasDefault: Bool) {
        self.name = name
        self.label = label
        self.hasDefault = hasDefault
    }

    static func list(_ any: Any?) -> [InsertParam]? {
        guard let raw = any as? [[String: Any]] else { return nil }
        return raw.compactMap { d in
            guard let name = d["name"] as? String else { return nil }
            let label = (d["label"] as? String).flatMap { $0 == "_" ? nil : $0 }
            return InsertParam(name: name, label: label, hasDefault: d["defaultValue"] != nil)
        }
    }
}

extension Splicer {
    // MARK: Reading a chain

    static func hasNewline(_ trivia: Trivia) -> Bool { trivia.description.contains("\n") }

    /// The whitespace after the last line break of a trivia: the indent of what follows it.
    static func indent(after trivia: Trivia) -> String {
        let text = trivia.description
        guard let cut = text.lastIndex(of: "\n") else { return "" }
        return String(text[text.index(after: cut)...].prefix { $0 == " " || $0 == "\t" })
    }

    static func period(of modifier: Modifier) -> TokenSyntax? {
        modifier.call.calledExpression.as(MemberAccessExprSyntax.self)?.period
    }

    /// A modifier on its own line: a line break before its `.`.
    static func ownLine(_ modifier: Modifier) -> Bool {
        period(of: modifier).map { hasNewline($0.leadingTrivia) } ?? false
    }

    /// The leading whitespace of the line holding a byte offset.
    func lineIndent(at offset: Int) -> String {
        let bytes = Array(source.utf8)
        var start = min(offset, bytes.count)
        while start > 0, bytes[start - 1] != UInt8(ascii: "\n") { start -= 1 }
        var end = start
        while end < bytes.count, bytes[end] == UInt8(ascii: " ") || bytes[end] == UInt8(ascii: "\t") { end += 1 }
        return String(decoding: bytes[start..<end], as: UTF8.self)
    }

    /// The chain as the helper needs it to place a row (plan 7 §2, Fields.swift): each modifier's group and line, and whether
    /// the chain is written one per line.
    func chainLayout(_ modifiers: [Modifier]) -> [[String: Any]] {
        modifiers.enumerated().map { i, m in
            var d: [String: Any] = [
                "index": i, "name": m.name, "line": columns(m.call.calledExpression.positionAfterSkippingLeadingTrivia).line,
                "ownLine": Self.ownLine(m), "text": modifierText(m),
            ]
            if let rank = ChainOrder.rank(m.name) { d["group"] = rank }
            return d
        }
    }

    /// `.name(args)` as written: from the `.` to the call's end.
    func modifierText(_ modifier: Modifier) -> String {
        guard let period = Self.period(of: modifier) else { return modifier.call.trimmedDescription }
        let bytes = Array(source.utf8)
        return String(
            decoding: bytes[period.positionAfterSkippingLeadingTrivia.utf8Offset..<modifier.call.endPositionBeforeTrailingTrivia.utf8Offset],
            as: UTF8.self)
    }

    // MARK: Verbs

    /// The new file text with one insertion, and its report. Writes nothing. The spec is one of:
    /// - `{"modifier": "lineSpacing", "args": "2"}`: a modifier, placed in #9's order;
    /// - `{"call": "typeStyle", "params": [...], "values": {"role": ".body", …}}`: a whole font modifier call, its arguments
    ///   in the declaration's order, refused when a required one has no value;
    /// - `{"argument": "spacing", "value": "Space.s", "in": "init" | "<modifier>", "order": [...] | "params": [...]}`: a
    ///   labelled argument in the call's own order.
    ///
    /// `fontModifiers` names the app's font modifiers (group 1); `expectChain` is the chain's modifier names as the panel
    /// read them, the stale check.
    public func insert(_ spec: [String: Any]) throws(SpliceFailure) -> (text: String, report: [String: Any]) {
        let expr = try locate()
        let (root, modifiers) = chain(of: expr)
        try checkChain(spec, modifiers)
        let fonts = Set(spec["fontModifiers"] as? [String] ?? [])
        if let label = spec["argument"] as? String {
            guard let value = spec["value"] as? String else { throw SpliceFailure("an argument needs a value") }
            return try insertArgument(label: label, value: value, spec: spec, root: root, modifiers: modifiers)
        }
        let name: String
        let args: String
        let rank: Double?
        if let call = spec["call"] as? String {
            guard let params = InsertParam.list(spec["params"]) else { throw SpliceFailure("a font modifier call needs its params") }
            if modifiers.contains(where: { $0.name == call }) {
                throw SpliceFailure("`\(call)` is already on this view; add the argument to that call")
            }
            name = call
            args = try Self.fill(call: call, params: params, values: spec["values"] as? [String: String] ?? [:])
            rank = 1
        } else if let modifier = spec["modifier"] as? String {
            name = modifier
            args = spec["args"] as? String ?? ""
            rank = ChainOrder.insertRank(modifier, root: root.trimmedDescription, fontModifiers: fonts)
        } else {
            throw SpliceFailure("insert needs a modifier, a call or an argument")
        }
        guard name.range(of: #"^[A-Za-z_][A-Za-z0-9_]*$"#, options: .regularExpression) != nil else {
            throw SpliceFailure("`\(name)` is not a modifier name")
        }
        let newText = ".\(name)(\(args))"
        try Self.checkSingleExpression("_x\(newText)")

        // Right after the last grouped modifier of this group or an earlier one; a modifier outside the groups goes last.
        let anchor: Int
        if let rank {
            anchor = modifiers.lastIndex(where: { (ChainOrder.rank($0.name, fontModifiers: fonts) ?? .infinity) <= rank }) ?? -1
        } else {
            anchor = modifiers.count - 1
        }
        let anchorNode = anchor < 0 ? Syntax(root) : Syntax(modifiers[anchor].call)
        let at: Int
        let inserted: String
        if anchor + 1 < modifiers.count {
            let next = modifiers[anchor + 1]
            if Self.ownLine(next), let period = Self.period(of: next) {
                at = anchorNode.endPosition.utf8Offset
                inserted = "\n" + Self.indent(after: period.leadingTrivia) + newText
            } else {
                at = anchorNode.endPositionBeforeTrailingTrivia.utf8Offset
                inserted = newText
            }
        } else if anchor >= 0, Self.ownLine(modifiers[anchor]), let period = Self.period(of: modifiers[anchor]) {
            at = anchorNode.endPosition.utf8Offset
            inserted = "\n" + Self.indent(after: period.leadingTrivia) + newText
        } else if anchor < 0, modifiers.isEmpty,
            columns(root.positionAfterSkippingLeadingTrivia).line != columns(root.endPositionBeforeTrailingTrivia).line
        {
            // A block (`VStack { … }`) with no modifiers: a new line at the block's indent.
            at = root.endPosition.utf8Offset
            inserted = "\n" + lineIndent(at: root.positionAfterSkippingLeadingTrivia.utf8Offset) + newText
        } else {
            at = anchorNode.endPositionBeforeTrailingTrivia.utf8Offset
            inserted = newText
        }
        var expected = modifiers.map(\.name)
        expected.insert(name, at: anchor + 1)
        let (text, spliced) = try splice(start: at, end: at, with: inserted, op: "insert") { after in
            chain(of: after).modifiers.map(\.name) == expected
        }
        var report = spliced
        report["modifier"] = name
        report["index"] = anchor + 1
        if let rank { report["group"] = rank }
        let landed = Self.place(in: text, offset: at + inserted.utf8.count - newText.utf8.count)
        report["line"] = landed.line
        report["column"] = landed.utf8
        return (text, report)
    }

    /// The new file text with one modifier or argument removed ("Reset to default"), and its report. Writes nothing.
    /// - `{"modifier": "lineSpacing", "expect": ".lineSpacing(2)", "index": 3}`: `index` picks among same-named modifiers;
    /// - `{"argument": "spacing", "in": "init" | "<modifier>", "expect": "Space.s", "params": [...]}`: `params`, when given,
    ///   refuses a required argument.
    public func remove(_ spec: [String: Any]) throws(SpliceFailure) -> (text: String, report: [String: Any]) {
        let expr = try locate()
        let (root, modifiers) = chain(of: expr)
        guard let expect = spec["expect"] as? String else { throw SpliceFailure("remove needs the text the panel showed") }
        if let label = spec["argument"] as? String {
            return try removeArgument(label: label, expect: expect, spec: spec, root: root, modifiers: modifiers)
        }
        guard let name = spec["modifier"] as? String else { throw SpliceFailure("remove needs a modifier or an argument") }
        let candidates = modifiers.indices.filter { modifiers[$0].name == name }
        guard !candidates.isEmpty else { throw SpliceFailure("stale: `.\(name)` is no longer on this view") }
        let index: Int
        if let wanted = spec["index"] as? Int {
            guard candidates.contains(wanted) else { throw SpliceFailure("stale: modifier \(wanted) is not `.\(name)`") }
            index = wanted
        } else {
            index = candidates.last(where: { modifierText(modifiers[$0]) == expect }) ?? candidates.last!
        }
        let target = modifiers[index]
        let old = modifierText(target)
        if old != expect { throw SpliceFailure("stale: the file holds `\(old)`, the panel showed `\(expect)`") }
        guard let period = Self.period(of: target) else { throw SpliceFailure("`.\(name)` has no `.` to remove from") }
        // On its own line: the line break and indent before it, and its own trailing comment, go with it; comment lines above
        // it stay. Inline: just `.name(args)`.
        let start: Int
        let end: Int
        if Self.hasNewline(period.leadingTrivia) {
            let lead = period.leadingTrivia.description
            let cut = lead.utf8.count - (lead.lastIndex(of: "\n").map { lead[$0...].utf8.count } ?? 0)
            start = period.position.utf8Offset + cut
            end = target.call.endPosition.utf8Offset
        } else {
            start = period.positionAfterSkippingLeadingTrivia.utf8Offset
            end = target.call.endPositionBeforeTrailingTrivia.utf8Offset
        }
        var expected = modifiers.map(\.name)
        expected.remove(at: index)
        let (text, spliced) = try splice(start: start, end: end, with: "", op: "remove") { after in
            chain(of: after).modifiers.map(\.name) == expected
        }
        var report = spliced
        report["modifier"] = name
        report["index"] = index
        report["old"] = old
        let place = columns(period.positionAfterSkippingLeadingTrivia)
        report["line"] = place.line
        report["column"] = place.utf8
        return (text, report)
    }

    // MARK: Arguments

    func argumentCall(in spec: [String: Any], root: ExprSyntax, modifiers: [Modifier]) throws(SpliceFailure)
        -> (call: FunctionCallExprSyntax, name: String, order: [String]?)
    {
        let place = spec["in"] as? String ?? "init"
        let order = (spec["order"] as? [String]) ?? InsertParam.list(spec["params"])?.map { $0.label ?? "_" }
        if place == "init" {
            guard let call = root.as(FunctionCallExprSyntax.self) else {
                throw SpliceFailure("`\(root.trimmedDescription.prefix(30))` is not an init call")
            }
            let name = call.calledExpression.trimmedDescription
            return (call, name, order ?? ChainOrder.initOrders[name])
        }
        guard let modifier = modifiers.last(where: { $0.name == place }) else {
            throw SpliceFailure("stale: `.\(place)` is no longer on this view")
        }
        return (modifier.call, place, order)
    }

    /// Each argument's place in the declared order; an unknown label stays where it is (the place before it).
    static func ranks(_ args: [LabeledExprSyntax], order: [String]) -> [Int] {
        var out: [Int] = []
        var unlabelled = -1
        var last = -1
        for arg in args {
            var rank: Int?
            if let label = arg.label?.text {
                rank = order.firstIndex(of: label)
            } else if let next = order.indices.first(where: { $0 > unlabelled && order[$0] == "_" }) {
                rank = next
                unlabelled = next
            }
            last = rank ?? last
            out.append(last)
        }
        return out
    }

    func insertArgument(label: String, value: String, spec: [String: Any], root: ExprSyntax, modifiers: [Modifier])
        throws(SpliceFailure) -> (text: String, report: [String: Any])
    {
        guard label.range(of: #"^[A-Za-z_][A-Za-z0-9_]*$"#, options: .regularExpression) != nil else {
            throw SpliceFailure("`\(label)` is not an argument label")
        }
        try Self.checkSingleExpression(value)
        let (call, name, order) = try argumentCall(in: spec, root: root, modifiers: modifiers)
        let args = Array(call.arguments)
        if args.contains(where: { $0.label?.text == label }) {
            throw SpliceFailure("`\(label):` is already set on `\(name)`; edit it there")
        }
        guard let order, let rank = order.firstIndex(of: label) else {
            throw SpliceFailure("I don't know where `\(label):` goes in `\(name)`'s arguments")
        }
        let piece = "\(label): \(value)"
        let at: Int
        let inserted: String
        if call.leftParen == nil {
            at = call.calledExpression.endPositionBeforeTrailingTrivia.utf8Offset
            inserted = "(\(piece))"
        } else if args.isEmpty, let paren = call.leftParen {
            at = paren.endPositionBeforeTrailingTrivia.utf8Offset
            inserted = piece
        } else {
            let ranks = Self.ranks(args, order: order)
            let multiline = args.contains { Self.hasNewline($0.leadingTrivia) }
            if let j = ranks.firstIndex(where: { $0 > rank }) {
                at = args[j].positionAfterSkippingLeadingTrivia.utf8Offset
                inserted = piece + (multiline ? ",\n" + Self.indent(after: args[j].leadingTrivia) : ", ")
            } else {
                let last = args[args.count - 1]
                at = last.expression.endPositionBeforeTrailingTrivia.utf8Offset
                inserted = multiline ? ",\n" + Self.indent(after: last.leadingTrivia) + piece : ", " + piece
            }
        }
        let place = spec["in"] as? String ?? "init"
        let (text, spliced) = try splice(start: at, end: at, with: inserted, op: "insert") { after in
            let (r, m) = chain(of: after)
            let target = place == "init" ? r.as(FunctionCallExprSyntax.self) : m.last(where: { $0.name == place })?.call
            return target?.arguments.contains { $0.label?.text == label && $0.expression.trimmedDescription == value } ?? false
        }
        var report = spliced
        report["argument"] = label
        report["in"] = name
        let offset = inserted.range(of: piece).map { inserted[..<$0.lowerBound].utf8.count } ?? 0
        let landed = Self.place(in: text, offset: at + offset)
        report["line"] = landed.line
        report["column"] = landed.utf8
        return (text, report)
    }

    func removeArgument(label: String, expect: String, spec: [String: Any], root: ExprSyntax, modifiers: [Modifier])
        throws(SpliceFailure) -> (text: String, report: [String: Any])
    {
        let (call, name, _) = try argumentCall(in: spec, root: root, modifiers: modifiers)
        let args = Array(call.arguments)
        guard let i = args.firstIndex(where: { $0.label?.text == label }) else {
            throw SpliceFailure("stale: `\(label):` is no longer on `\(name)`")
        }
        if let params = InsertParam.list(spec["params"]), let p = params.first(where: { $0.label == label }), !p.hasDefault {
            throw SpliceFailure("`\(label):` has no default in `\(name)`; it can't be removed")
        }
        let old = args[i].expression.trimmedDescription
        if old != expect { throw SpliceFailure("stale: the file holds `\(old)`, the panel showed `\(expect)`") }
        let start: Int
        let end: Int
        if args.count == 1 {
            if call.trailingClosure != nil, let l = call.leftParen, let r = call.rightParen {
                start = l.positionAfterSkippingLeadingTrivia.utf8Offset  // `VStack(spacing: 8) {` → `VStack {`
                end = r.endPositionBeforeTrailingTrivia.utf8Offset
            } else {
                start = args[0].positionAfterSkippingLeadingTrivia.utf8Offset
                end = args[0].endPositionBeforeTrailingTrivia.utf8Offset
            }
        } else if i + 1 < args.count {
            start = args[i].positionAfterSkippingLeadingTrivia.utf8Offset
            end = args[i + 1].positionAfterSkippingLeadingTrivia.utf8Offset
        } else {
            start = args[i - 1].expression.endPositionBeforeTrailingTrivia.utf8Offset
            end = args[i].expression.endPositionBeforeTrailingTrivia.utf8Offset
        }
        let place = spec["in"] as? String ?? "init"
        let (text, spliced) = try splice(start: start, end: end, with: "", op: "remove") { after in
            let (r, m) = chain(of: after)
            let target = place == "init" ? r.as(FunctionCallExprSyntax.self) : m.last(where: { $0.name == place })?.call
            return target.map { !$0.arguments.contains { $0.label?.text == label } } ?? false
        }
        var report = spliced
        report["argument"] = label
        report["in"] = name
        report["old"] = old
        let place2 = columns(args[i].positionAfterSkippingLeadingTrivia)
        report["line"] = place2.line
        report["column"] = place2.utf8
        return (text, report)
    }

    // MARK: A font modifier call

    /// The argument list of a whole font modifier call, in the declaration's order: each parameter's value from `values`
    /// (by name, or by label); one with a default may be left out; one without is refused with a reason (#9 §3).
    public static func fill(call: String, params: [InsertParam], values: [String: String]) throws(SpliceFailure) -> String {
        var parts: [String] = []
        for p in params {
            guard let value = values[p.name] ?? p.label.flatMap({ values[$0] }) else {
                if p.hasDefault { continue }
                throw SpliceFailure("`\(call)` needs `\(p.label.map { "\($0):" } ?? p.name)`, and nothing fills it")
            }
            try checkSingleExpression(value)
            parts.append(p.label.map { "\($0): \(value)" } ?? value)
        }
        return parts.joined(separator: ", ")
    }

    // MARK: The one byte range

    /// Line and UTF-8 column (1-based) of a byte offset in the edited text.
    static func place(in text: String, offset: Int) -> (line: Int, utf8: Int) {
        let bytes = Array(text.utf8).prefix(offset)
        let line = bytes.reduce(1) { $0 + ($1 == UInt8(ascii: "\n") ? 1 : 0) }
        let column = offset - ((bytes.lastIndex(of: UInt8(ascii: "\n")) ?? -1) + 1) + 1
        return (line, column)
    }

    func checkChain(_ spec: [String: Any], _ modifiers: [Modifier]) throws(SpliceFailure) {
        guard let expected = spec["expectChain"] as? [String] else { return }
        let names = modifiers.map(\.name)
        if names != expected {
            throw SpliceFailure(
                "stale: the view's modifiers are now \(names.map { ".\($0)" }.joined()), the panel read \(expected.map { ".\($0)" }.joined())")
        }
    }

    /// Replace `start..<end` with `replacement`, then check the result parses and the view at the same L:C reads as `landed`
    /// says it should. Nothing else in the file changes.
    func splice(start: Int, end: Int, with replacement: String, op: String, landed: (ExprSyntax) -> Bool)
        throws(SpliceFailure) -> (text: String, report: [String: Any])
    {
        var bytes = Array(source.utf8)
        guard start <= end, end <= bytes.count else { throw SpliceFailure("bad range \(start)..<\(end)") }
        let old = String(decoding: bytes[start..<end], as: UTF8.self)
        bytes.replaceSubrange(start..<end, with: Array(replacement.utf8))
        let text = String(decoding: bytes, as: UTF8.self)
        let after = Parser.parse(source: text)
        if after.hasError { throw SpliceFailure("the edited file does not parse") }
        let converter = SourceLocationConverter(fileName: path, tree: after)
        guard let top = Self.find(in: after, converter: converter, mode: mode, line: line, column: column), landed(top) else {
            throw SpliceFailure("the \(op) didn't land as planned; nothing was written")
        }
        let report: [String: Any] = [
            "ok": true, "op": op, "start": start, "end": end, "text": replacement, "replaced": old, "mode": mode.rawValue,
            "bytesBefore": source.utf8.count, "bytesAfter": bytes.count, "modifiers": modifierWords(chain(of: top).modifiers),
        ]
        return (text, report)
    }
}
