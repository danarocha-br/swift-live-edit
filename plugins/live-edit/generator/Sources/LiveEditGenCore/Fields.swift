// Every value leaf of one view expression (plan 5 step 1; spec 6.2, 6.8): the root call's arguments and each modifier's,
// broken into leaves through ternaries, arithmetic and calls. The condition, the operator and the called name stay fixed
// text on the parent; each leaf has its own kind, family and byte range, so the splice can write exactly that range.
//
// A leaf's id is stable while only its own text changes: `@<modifier index>.<modifier name>.<argument index><path>`, where
// the path is a run of `/t` `/e` (a ternary's branches), `/l` `/r` (arithmetic), `/b` (a method call's base, `.black` in
// `.black.opacity(0.25)`) and `/a<i>` (a call's argument). Index 0 is the root call.
import Foundation
import SwiftOperators
import SwiftParser
import SwiftSyntax

public struct FieldParent: Sendable {
    public var kind: String  // ternary, arithmetic, call
    public var text: String  // the whole expression
    public var fixed: String  // the condition, the operator, or the called name
    public var branch: String?  // for a ternary: then or else
    public var conditionStart: Int?  // byte offset of a ternary's condition (the branch recorder's site)
    public var conditionEnd: Int?
}

public struct FieldSegment: Sendable {
    public var index: Int
    public var kind: String  // text or expr
    public var text: String
}

public struct FieldLeaf {
    public var id: String
    public var modifier: String
    public var modifierIndex: Int
    public var label: String?
    public var path: String
    public var kind: String
    public var family: String?
    public var node: Syntax
    public var parents: [FieldParent]
    public var segments: [FieldSegment] = []
    /// The value written is text for a string literal (quoted and escaped by the splice).
    public var isString = false
    /// Set for an interpolation's literal part: the value is written raw inside the literal, escaped.
    public var isSegment = false
    /// Set for a font helper's name: the value is a bare identifier.
    public var isIdentifier = false
    /// Set for a `String(localized:)` or `Text` literal: the leaf is the literal inside.
    public var localized = false

    public var text: String { node.trimmedDescription }
    public var start: Int { node.positionAfterSkippingLeadingTrivia.utf8Offset }
    public var end: Int { node.endPositionBeforeTrailingTrivia.utf8Offset }
}

/// `chain(of:)` through a `#if` that ends a call's modifiers: `Card(title: x)` then `#if DEBUG .border(.red) #endif` is a
/// `PostfixIfConfigExpr` whose base is the call. Its own modifiers are left out (they may not be compiled); the call's
/// arguments and the modifiers outside the `#if` are read as usual (step 14: InboxPage's "own init" stop was this).
func fieldChain(of expr: ExprSyntax) -> (root: ExprSyntax, modifiers: [Modifier]) {
    var (root, modifiers) = chain(of: expr)
    while let config = root.as(PostfixIfConfigExprSyntax.self), let base = config.base {
        let inner = chain(of: base)
        root = inner.root
        modifiers = inner.modifiers + modifiers
    }
    return (root, modifiers)
}

let arithmeticOperators: Set<String> = ["+", "-", "*", "/"]
let sizeLabels: Set<String> = ["width", "height", "minWidth", "idealWidth", "maxWidth", "minHeight", "idealHeight", "maxHeight"]
let colourCalls: Set<String> = [
    "foregroundStyle", "foregroundColor", "fill", "background", "tint", "stroke", "strokeBorder", "accentColor", "border",
    "backgroundStyle", "listRowBackground", "scrollContentBackground",
]
let textCalls: Set<String> = [
    "Text", "Label", "Button", "Toggle", "TextField", "SecureField", "Link", "Picker", "Menu", "Section", "help",
    "accessibilityLabel", "accessibilityHint", "navigationTitle", "LabeledContent",
]
let edgeWords: Set<String> = ["top", "bottom", "leading", "trailing", "horizontal", "vertical", "all"]

/// The family a value gets by its place (spec 6.2: no new token family).
func family(call: String, label: String?, outer: String?) -> String? {
    switch label {
    case "spacing", "horizontalSpacing", "verticalSpacing": return "spacing"
    case "cornerRadius": return "radius"
    case let l? where sizeLabels.contains(l): return "size"
    case "size": return outer == "font" || outer == "fontSize" ? "fontSize" : "size"
    case "weight": return "weight"
    case "design": return "design"
    case "alignment": return "alignment"
    case "opacity": return "number"
    case "color": return "colour"
    case "radius": return call == "shadow" ? "number" : "radius"
    case "x", "y": return "number"
    case "lineWidth": return "number"
    default: break
    }
    switch call {
    case "padding": return "spacing"
    case "frame": return "size"
    case "cornerRadius": return "radius"
    case "font": return "font"
    case "fontWeight": return "weight"
    case "fontDesign": return "design"
    case "opacity", "offset", "lineSpacing", "shadow", "scaleEffect", "blur", "lineLimit", "zIndex", "rotationEffect": return "number"
    case let c where colourCalls.contains(c): return "colour"
    case let c where textCalls.contains(c): return label == nil ? "text" : outer
    default: return outer
    }
}

final class LeafCollector {
    var leaves: [FieldLeaf] = []
    let modifier: String
    let modifierIndex: Int

    init(modifier: String, modifierIndex: Int) {
        self.modifier = modifier
        self.modifierIndex = modifierIndex
    }

    func add(
        _ node: some SyntaxProtocol, kind: String, family: String?, label: String?, argIndex: Int, path: String,
        parents: [FieldParent], configure: (inout FieldLeaf) -> Void = { _ in }
    ) {
        var leaf = FieldLeaf(
            id: "@\(modifierIndex).\(modifier).\(argIndex)\(path)", modifier: modifier, modifierIndex: modifierIndex, label: label,
            path: path, kind: kind, family: family, node: Syntax(node), parents: parents)
        configure(&leaf)
        leaves.append(leaf)
    }

    /// The leaves of one argument value.
    func walk(_ e: ExprSyntax, family fam: String?, label: String?, argIndex: Int, path: String, parents: [FieldParent]) {
        // Parentheses: the same leaf.
        if let t = e.as(TupleExprSyntax.self), t.elements.count == 1, let only = t.elements.first, only.label == nil {
            walk(only.expression, family: fam, label: label, argIndex: argIndex, path: path, parents: parents)
            return
        }
        if e.is(ClosureExprSyntax.self) { return }
        if let t = e.as(TernaryExprSyntax.self) {
            let fixed = t.condition.trimmedDescription
            let base = FieldParent(
                kind: "ternary", text: t.trimmedDescription, fixed: fixed,
                conditionStart: t.condition.positionAfterSkippingLeadingTrivia.utf8Offset,
                conditionEnd: t.condition.endPositionBeforeTrailingTrivia.utf8Offset)
            var then = base
            then.branch = "then"
            var other = base
            other.branch = "else"
            walk(t.thenExpression, family: fam, label: label, argIndex: argIndex, path: path + "/t", parents: parents + [then])
            walk(t.elseExpression, family: fam, label: label, argIndex: argIndex, path: path + "/e", parents: parents + [other])
            return
        }
        if let i = e.as(InfixOperatorExprSyntax.self), let op = i.operator.as(BinaryOperatorExprSyntax.self),
            arithmeticOperators.contains(op.operator.text)
        {
            let parent = FieldParent(kind: "arithmetic", text: i.trimmedDescription, fixed: op.operator.text)
            walk(i.leftOperand, family: fam, label: label, argIndex: argIndex, path: path + "/l", parents: parents + [parent])
            walk(i.rightOperand, family: fam, label: label, argIndex: argIndex, path: path + "/r", parents: parents + [parent])
            return
        }
        if let call = e.as(FunctionCallExprSyntax.self) {
            walkCall(call, family: fam, label: label, argIndex: argIndex, path: path, parents: parents)
            return
        }
        if let s = e.as(StringLiteralExprSyntax.self) {
            let plain = s.segments.allSatisfy { $0.is(StringSegmentSyntax.self) }
            if plain {
                add(s, kind: "string", family: fam ?? "text", label: label, argIndex: argIndex, path: path, parents: parents) {
                    $0.isString = true
                }
            } else {
                var segments: [FieldSegment] = []
                for (i, seg) in s.segments.enumerated() {
                    segments.append(
                        FieldSegment(index: i, kind: seg.is(StringSegmentSyntax.self) ? "text" : "expr", text: seg.trimmedDescription))
                }
                add(s, kind: "interpolation", family: fam ?? "text", label: label, argIndex: argIndex, path: path, parents: parents) {
                    $0.segments = segments
                }
            }
            return
        }
        if e.is(IntegerLiteralExprSyntax.self) || e.is(FloatLiteralExprSyntax.self) {
            add(e, kind: "literal", family: leafFamily(fam, number: true), label: label, argIndex: argIndex, path: path, parents: parents)
            return
        }
        if let p = e.as(PrefixOperatorExprSyntax.self), p.operator.text == "-",
            p.expression.is(IntegerLiteralExprSyntax.self) || p.expression.is(FloatLiteralExprSyntax.self)
        {
            add(e, kind: "literal", family: leafFamily(fam, number: true), label: label, argIndex: argIndex, path: path, parents: parents)
            return
        }
        if e.is(BooleanLiteralExprSyntax.self) {
            // `showsAddButton: false`: a Bool literal is a value (plan 5 step 14 re-run), offered as true / false.
            add(e, kind: "bool", family: fam, label: label, argIndex: argIndex, path: path, parents: parents)
            return
        }
        if let m = e.as(MemberAccessExprSyntax.self) {
            if m.declName.baseName.text == "infinity" {
                add(e, kind: "infinity", family: fam, label: label, argIndex: argIndex, path: path, parents: parents)
                return
            }
            var f = leafFamily(fam, number: false)
            if modifier == "padding", argIndex == 0, label == nil, m.base == nil, edgeWords.contains(m.declName.baseName.text) {
                f = "edges"
            }
            add(e, kind: "member", family: f, label: label, argIndex: argIndex, path: path, parents: parents)
            return
        }
        if e.is(DeclReferenceExprSyntax.self) {
            add(e, kind: "name", family: leafFamily(fam, number: false), label: label, argIndex: argIndex, path: path, parents: parents)
            return
        }
        add(e, kind: "expression", family: fam, label: label, argIndex: argIndex, path: path, parents: parents)
    }

    /// A leaf inside `.font(…)`: a number or a size token is a font size; a member given straight to `.font` is a text
    /// style (`.font(.title)`).
    func leafFamily(_ fam: String?, number: Bool) -> String? {
        guard fam == "font" else { return fam }
        return number ? "fontSize" : "textStyle"
    }

    func walkCall(_ call: FunctionCallExprSyntax, family fam: String?, label: String?, argIndex: Int, path: String, parents: [FieldParent]) {
        var name = call.calledExpression.trimmedDescription
        var nameNode: Syntax? = nil
        var base: ExprSyntax? = nil
        if let member = call.calledExpression.as(MemberAccessExprSyntax.self) {
            name = member.declName.baseName.text
            nameNode = Syntax(member.declName)
            if let b = member.base {
                // `Font.system(…)`: the type is part of the called name. `.black.opacity(…)`: the base is a value.
                if let ref = b.as(DeclReferenceExprSyntax.self), ref.baseName.text.first?.isUppercase == true {
                    name = "\(ref.baseName.text).\(name)"
                } else {
                    base = b
                }
            }
        } else if let ref = call.calledExpression.as(DeclReferenceExprSyntax.self) {
            name = ref.baseName.text
        }
        // `String(localized: "…")`: the literal is the text.
        if name == "String" || name == "LocalizedStringKey" || name == "LocalizedStringResource",
            let first = call.arguments.first, first.label?.text == "localized" || name != "String",
            let literal = first.expression.as(StringLiteralExprSyntax.self)
        {
            let plain = literal.segments.allSatisfy { $0.is(StringSegmentSyntax.self) }
            add(literal, kind: plain ? "localized" : "interpolation", family: "text", label: label, argIndex: argIndex, path: path,
                parents: parents) { leaf in
                leaf.isString = plain
                leaf.localized = true
                if !plain {
                    leaf.segments = literal.segments.enumerated().map {
                        FieldSegment(index: $0.offset, kind: $0.element.is(StringSegmentSyntax.self) ? "text" : "expr",
                                     text: $0.element.trimmedDescription)
                    }
                }
            }
            return
        }
        // `Color(nsColor: …)`, `Color(white: 0.1)` in a colour place: one leaf, the whole colour, which can only be swapped
        // for a token (spec 6.2 "Colour that no token matches").
        if fam == "colour", ["Color", "NSColor", "Color.init"].contains(name) {
            add(call, kind: "colour", family: "colour", label: label, argIndex: argIndex, path: path, parents: parents)
            return
        }
        let shortName = name.split(separator: ".").last.map(String.init) ?? name
        let parent = FieldParent(kind: "call", text: call.trimmedDescription, fixed: name)
        var inner = fam
        if fam == "font" || fam == "fontSize" { inner = "font" }
        if let base {
            walk(base, family: fam == "font" ? "textStyle" : fam, label: label, argIndex: argIndex, path: path + "/b",
                 parents: parents + [parent])
        }
        // A font helper's name (`.ui` → `.display`): its own leaf, so the list of sibling helpers can swap it (step 3).
        if fam == "font", base == nil, let nameNode, let ref = nameNode.as(DeclReferenceExprSyntax.self) {
            add(ref, kind: "helper", family: "fontHelper", label: label, argIndex: argIndex, path: path + "/n",
                parents: parents + [parent]) { $0.isIdentifier = true }
        }
        var any = false
        for (i, arg) in call.arguments.enumerated() {
            if arg.expression.is(ClosureExprSyntax.self) { continue }
            any = true
            let argLabel = arg.label?.text
            var f = family(call: shortName, label: argLabel, outer: inner)
            if inner == "font", argLabel == nil, i == 0 { f = "fontSize" }
            if inner == "font", argLabel != nil, f == "font" { f = nil }
            if shortName == "weight" || shortName == "fontWeight" { f = "weight" }
            if shortName == "opacity" { f = "number" }
            walk(arg.expression, family: f, label: argLabel ?? label, argIndex: argIndex, path: path + "/a\(i)",
                 parents: parents + [parent])
        }
        if !any, base == nil, call.trailingClosure == nil {
            add(call, kind: "call", family: fam, label: label, argIndex: argIndex, path: path, parents: parents)
        }
    }
}

extension Splicer {
    /// The tree with operators folded, so `a ? b : c` and `a + b` are one node each. The text is the source's, byte for byte.
    var folded: SourceFileSyntax {
        OperatorTable.standardOperators.foldAll(tree) { _ in }.as(SourceFileSyntax.self) ?? tree
    }

    /// Every value leaf of the view at the key, in source order.
    public func leaves() throws(SpliceFailure) -> (name: String, leaves: [FieldLeaf]) {
        let tree = folded
        guard let expr = Self.find(in: tree, converter: converter, mode: mode, line: line, column: column) else {
            throw SpliceFailure("no expression for \(line):\(column) in \(path) (\(mode.rawValue))")
        }
        return Self.leaves(of: expr)
    }

    static func leaves(of expr: ExprSyntax) -> (name: String, leaves: [FieldLeaf]) {
        let (root, modifiers) = fieldChain(of: expr)
        var out: [FieldLeaf] = []
        var rootName = root.trimmedDescription
        if let call = root.as(FunctionCallExprSyntax.self) {
            rootName = call.calledExpression.trimmedDescription
            let c = LeafCollector(modifier: rootName, modifierIndex: 0)
            for (i, arg) in call.arguments.enumerated() where !arg.expression.is(ClosureExprSyntax.self) {
                let label = arg.label?.text
                c.walk(arg.expression, family: family(call: rootName, label: label, outer: nil), label: label, argIndex: i, path: "",
                       parents: [])
            }
            out += c.leaves
        } else if let m = root.as(MemberAccessExprSyntax.self),
            m.base == nil || m.base?.trimmedDescription == "Color"
        {
            let c = LeafCollector(modifier: "Color", modifierIndex: 0)
            c.walk(root, family: "colour", label: nil, argIndex: 0, path: "", parents: [])
            out += c.leaves
        }
        for (index, modifier) in modifiers.enumerated() {
            let c = LeafCollector(modifier: modifier.name, modifierIndex: index + 1)
            for (i, arg) in modifier.call.arguments.enumerated() where !arg.expression.is(ClosureExprSyntax.self) {
                let label = arg.label?.text
                c.walk(arg.expression, family: family(call: modifier.name, label: label, outer: nil), label: label, argIndex: i,
                       path: "", parents: [])
            }
            out += c.leaves
        }
        return (rootName, out)
    }

    public func fieldsReport() throws(SpliceFailure) -> [String: Any] {
        let (name, found) = try leaves()
        return [
            "ok": true, "name": name, "leaves": found.map { leafReport($0) },
            "chain": chainLayout(chain(of: try locate()).modifiers),
        ]
    }

    func leafReport(_ leaf: FieldLeaf) -> [String: Any] {
        let place = columns(leaf.node.positionAfterSkippingLeadingTrivia)
        var out: [String: Any] = [
            "id": leaf.id, "modifier": leaf.modifier, "modifierIndex": leaf.modifierIndex, "path": leaf.path, "kind": leaf.kind,
            "text": leaf.text, "start": leaf.start, "end": leaf.end, "line": place.line, "column": place.utf8,
            "column16": place.utf16,
        ]
        if let label = leaf.label { out["label"] = label }
        if let family = leaf.family { out["family"] = family }
        if leaf.localized { out["localized"] = true }
        if !leaf.parents.isEmpty {
            out["parents"] = leaf.parents.map { p -> [String: Any] in
                var d: [String: Any] = ["kind": p.kind, "text": p.text, "fixed": p.fixed]
                if let b = p.branch { d["branch"] = b }
                if let s = p.conditionStart {
                    let at = columns(AbsolutePosition(utf8Offset: s))
                    d["conditionLine"] = at.line
                    d["conditionColumn"] = at.utf8
                }
                return d
            }
        }
        if !leaf.segments.isEmpty {
            out["segments"] = leaf.segments.map { ["index": $0.index, "kind": $0.kind, "text": $0.text] }
        }
        if let expr = leaf.node.as(ExprSyntax.self), let name = Self.nameToken(of: expr) {
            let at = columns(name)
            out["nameLine"] = at.line
            out["nameColumn"] = at.utf8
            out["nameColumn16"] = at.utf16
        }
        return out
    }

    /// The splice target for a leaf id; `#<i>` after the id names an interpolation's literal part.
    func leafTarget(_ id: String) throws(SpliceFailure) -> SpliceTarget {
        let parts = id.split(separator: "#", maxSplits: 1).map(String.init)
        let (_, found) = try leaves()
        guard let leaf = found.first(where: { $0.id == parts[0] }) else {
            throw SpliceFailure("no value \(parts[0]) at \(line):\(column)")
        }
        if parts.count == 2 {
            guard let index = Int(parts[1]), let literal = leaf.node.as(StringLiteralExprSyntax.self),
                index >= 0, index < literal.segments.count
            else { throw SpliceFailure("no text part \(parts[1]) in \(parts[0])") }
            let segment = Array(literal.segments)[index]
            guard segment.is(StringSegmentSyntax.self) else {
                throw SpliceFailure("`\(segment.trimmedDescription)` is an expression inside the text, not text")
            }
            return SpliceTarget(node: Syntax(segment), scope: "text part", isString: false, kind: "segment", isSegment: true)
        }
        switch leaf.kind {
        case "literal", "bool", "string", "member", "name", "localized", "helper", "colour": break
        case "interpolation":
            throw SpliceFailure("the text has `\\(…)` parts; edit one of its literal parts")
        case "infinity":
            throw SpliceFailure("`.infinity` fills the space; it isn't a number to edit")
        default:
            throw SpliceFailure("`\(leaf.text.prefix(40))` is an expression, not a value")
        }
        return SpliceTarget(
            node: leaf.node, scope: "one value", isString: leaf.isString, kind: leaf.kind, isIdentifier: leaf.isIdentifier)
    }
}

/// Every view expression of a file, by the tagger's own rule (for the census).
public func viewKeys(source: String, rel: String) -> [(line: Int, column: Int)] {
    let tree = Parser.parse(source: source)
    let tagger = Tagger(tree: tree, file: rel, module: "M", viewModifiers: builtinViewModifiers)
    tagger.walk(tree)
    return tagger.entries.map { ($0.line, $0.column) }
}

/// Counts of value leaves per kind, family and modifier over files. A leaf is counted
/// once per byte range (a view nested in a modifier's argument is also a view of its own); a ternary once per condition; an
/// arithmetic expression once per outermost operator.
public func census(root: String, rels: [String]) -> [String: Any] {
    var kinds: [String: Int] = [:]
    var families: [String: Int] = [:]
    var modifiers: [String: Int] = [:]
    var fontHelpers: [String: Int] = [:]
    var frameKinds: [String: Int] = [:]
    var views = 0
    var leaves = 0
    var ternaries = 0
    var arithmetic = 0
    var ternaryFamilies: [String: Int] = [:]
    var arithmeticFamilies: [String: Int] = [:]
    var frameCalls: [String: Int] = [:]
    var failed: [String] = []
    for rel in rels {
        let path = (root as NSString).appendingPathComponent(rel)
        guard let source = try? String(contentsOfFile: path, encoding: .utf8),
            let splicer = try? Splicer(path: path, source: source, mode: .clean, key: "1:1")
        else {
            failed.append(rel)
            continue
        }
        var seen: Set<Int> = []
        var conditions: Set<Int> = []
        var sums: Set<Int> = []
        let tree = splicer.folded
        for key in viewKeys(source: source, rel: rel) {
            guard let expr = Splicer.find(in: tree, converter: splicer.converter, mode: .clean, line: key.line, column: key.column)
            else { continue }
            views += 1
            for modifier in fieldChain(of: expr).modifiers where modifier.name == "frame" {
                let at = modifier.call.positionAfterSkippingLeadingTrivia.utf8Offset
                guard seen.insert(-at - 1).inserted else { continue }
                let values = modifier.call.arguments.filter { $0.label.map { sizeLabels.contains($0.text) } ?? false }
                let words = values.map { v -> String in
                    let t = v.expression.trimmedDescription
                    if v.expression.is(IntegerLiteralExprSyntax.self) || v.expression.is(FloatLiteralExprSyntax.self) { return "literal" }
                    if t.hasSuffix(".infinity") { return "infinity" }
                    if t.contains("Metrics.") || t.hasPrefix("Self.") { return "metrics" }
                    return "other"
                }
                let k = words.contains("literal") ? "has a literal" : words.contains("metrics") ? "has a metric"
                    : words.contains("infinity") ? "infinity only" : "other"
                frameCalls[k, default: 0] += 1
            }
            for leaf in Splicer.leaves(of: expr).leaves where seen.insert(leaf.start).inserted {
                leaves += 1
                kinds[leaf.kind, default: 0] += 1
                families[leaf.family ?? "-", default: 0] += 1
                modifiers[leaf.modifier, default: 0] += 1
                if leaf.modifier == "frame", let label = leaf.label, sizeLabels.contains(label) {
                    let k = leaf.text.contains("Metrics.") || leaf.text.hasPrefix("Self.") ? "metrics" : leaf.kind
                    frameKinds[k, default: 0] += 1
                }
                if leaf.kind == "helper" { fontHelpers[leaf.text, default: 0] += 1 }
                for p in leaf.parents where p.kind == "ternary" {
                    if let c = p.conditionStart, conditions.insert(c).inserted {
                        ternaries += 1
                        ternaryFamilies[leaf.family ?? "-", default: 0] += 1
                    }
                }
                if leaf.parents.contains(where: { $0.kind == "arithmetic" }) {
                    var node: Syntax? = leaf.node
                    var top: Syntax? = nil
                    while let n = node, !n.is(LabeledExprSyntax.self) {
                        if n.is(InfixOperatorExprSyntax.self) { top = n }
                        node = n.parent
                    }
                    if let top, sums.insert(top.positionAfterSkippingLeadingTrivia.utf8Offset).inserted {
                        arithmetic += 1
                        arithmeticFamilies[leaf.family ?? "-", default: 0] += 1
                    }
                }
            }
        }
    }
    return [
        "ok": true, "files": rels.count, "views": views, "leaves": leaves, "kinds": kinds, "families": families,
        "modifiers": modifiers, "ternaries": ternaries, "arithmetic": arithmetic, "fontHelpers": fontHelpers,
        "frame": frameKinds, "failed": failed, "ternaryFamilies": ternaryFamilies,
        "arithmeticFamilies": arithmeticFamilies, "frameCalls": frameCalls,
    ]
}

// MARK: A metric's declaration (plan 5 step 5)

extension Splicer {
    /// The initializer of `static let <name> … = <value>` on `line` (a metric, a constant holding text), as a splice target.
    /// Its kind: `literal`, `string`, `member`, `name` or `expression` (arithmetic, a call: read-only on the panel).
    func declTarget(name: String) throws(SpliceFailure) -> SpliceTarget {
        final class Finder: SyntaxVisitor {
            let name: String
            let line: Int
            let converter: SourceLocationConverter
            var found: ExprSyntax?
            init(name: String, line: Int, converter: SourceLocationConverter) {
                self.name = name
                self.line = line
                self.converter = converter
                super.init(viewMode: .sourceAccurate)
            }
            override func visit(_ node: VariableDeclSyntax) -> SyntaxVisitorContinueKind {
                // A metric (`static let`), or an environment key's default (`@Entry var contentMargin: CGFloat = …`, slice 7
                // step 8's "Change the default…").
                let isStatic = node.modifiers.contains(where: { $0.name.tokenKind == .keyword(.static) })
                let isEntry = node.attributes.contains(where: {
                    $0.as(AttributeSyntax.self)?.attributeName.trimmedDescription == "Entry"
                })
                guard isStatic || isEntry else { return .visitChildren }
                for binding in node.bindings {
                    guard binding.pattern.trimmedDescription == name, let value = binding.initializer?.value else { continue }
                    if converter.location(for: binding.positionAfterSkippingLeadingTrivia).line == line { found = value }
                }
                return .visitChildren
            }
        }
        let finder = Finder(name: name, line: line, converter: converter)
        finder.walk(folded)
        guard let value = finder.found else { throw SpliceFailure("no `static let \(name) = …` on line \(line) of \(path)") }
        var kind = "expression"
        if value.is(IntegerLiteralExprSyntax.self) || value.is(FloatLiteralExprSyntax.self) {
            kind = "literal"
        } else if let p = value.as(PrefixOperatorExprSyntax.self), p.operator.text == "-",
            p.expression.is(IntegerLiteralExprSyntax.self) || p.expression.is(FloatLiteralExprSyntax.self)
        {
            kind = "literal"
        } else if let s = value.as(StringLiteralExprSyntax.self) {
            kind = s.segments.allSatisfy({ $0.is(StringSegmentSyntax.self) }) ? "string" : "interpolation"
        } else if value.is(MemberAccessExprSyntax.self) {
            kind = "member"
        } else if value.is(DeclReferenceExprSyntax.self) {
            kind = "name"
        }
        return SpliceTarget(node: value, scope: "declaration", isString: kind == "string", kind: kind)
    }

    public func declPlan(name: String) throws(SpliceFailure) -> [String: Any] {
        report(try declTarget(name: name), field: "=\(name)")
    }

    /// The new file text with the declaration's value replaced (the name survives: `inset = Space.s1`). Writes nothing.
    public func declApply(name: String, expect: String, new value: String) throws(SpliceFailure) -> (text: String, report: [String: Any]) {
        let found = try declTarget(name: name)
        guard ["literal", "string", "member", "name"].contains(found.kind ?? "") else {
            throw SpliceFailure("`\(found.node.trimmedDescription.prefix(40))` is an expression; it can't be edited here")
        }
        return try write(found, field: "=\(name)", expect: expect, new: value)
    }
}

// MARK: The ternary-branch recorder (plan 5 step 6, H4)

/// `__cond("<Module/File.swift:L:C>", <condition>)` around the condition of every ternary in a value argument of a tagged
/// view (the leaves the panel shows), so the panel can mark the branch on screen. Never a `@ViewBuilder` `if` (not a
/// ternary), never inside a closure (not a leaf). Same line, so line numbers stay; the key is the real file's position.
func branchInsertions(tree: SourceFileSyntax, rel: String, module: String, entries: [Entry]) -> [Insertion] {
    // Dev only (plan 5 step 6): the tag cost measured with the recorder off.
    if ProcessInfo.processInfo.environment["LIVE_EDIT_NO_BRANCHES"] == "1" { return [] }
    let folded = OperatorTable.standardOperators.foldAll(tree) { _ in }.as(SourceFileSyntax.self) ?? tree
    let converter = SourceLocationConverter(fileName: rel, tree: folded)
    let prefix = "\(module)/\((rel as NSString).lastPathComponent)"
    var seen: Set<Int> = []
    var out: [Insertion] = []
    for entry in entries {
        guard let expr = Splicer.find(in: folded, converter: converter, mode: .clean, line: entry.line, column: entry.column)
        else { continue }
        for leaf in Splicer.leaves(of: expr).leaves {
            for p in leaf.parents where p.kind == "ternary" {
                guard let start = p.conditionStart, let end = p.conditionEnd, seen.insert(start).inserted else { continue }
                if p.fixed.contains("await") || p.fixed.contains("try") { continue }
                let at = converter.location(for: AbsolutePosition(utf8Offset: start))
                out.append(Insertion(offset: start, order: 3, text: "__cond(\"\(prefix):\(at.line):\(at.column)\", "))
                out.append(Insertion(offset: end, order: 0, text: ")"))
            }
        }
    }
    return out
}
