// Writes one value into a Swift file: the exact argument of one modifier of one tagged expression, as a byte-range
// replacement, so everything else in the file stays byte-identical (spec 4.8). Ported from the spike.
//
// `tagged` finds the expression by its `__src(…, "\(#fileID):L:C")` tag; `clean` finds it by position, because a tag's L:C is
// the expression's start in the real file.
import Foundation
import SwiftParser
import SwiftSyntax

public enum SpliceMode: String, Sendable {
    case tagged, clean
}

public struct SpliceFailure: Error, Sendable {
    public var message: String
    public init(_ message: String) { self.message = message }
}

public struct SpliceTarget {
    let node: Syntax
    let scope: String
    /// Set when the new value is text for a string literal.
    let isString: Bool
    /// The leaf's kind when the target came from a leaf id (plan 5 step 1); else read from the node.
    var kind: String? = nil
    /// An interpolation's literal part: the value is written raw inside the literal, escaped.
    var isSegment = false
    /// A font helper's name: the value is a bare identifier.
    var isIdentifier = false

    init(node: some SyntaxProtocol, scope: String, isString: Bool, kind: String? = nil, isSegment: Bool = false,
         isIdentifier: Bool = false) {
        self.node = Syntax(node)
        self.scope = scope
        self.isString = isString
        self.kind = kind
        self.isSegment = isSegment
        self.isIdentifier = isIdentifier
    }
}

let edgeSets: [String: Set<String>] = [
    "top": ["Top"], "bottom": ["Bottom"], "leading": ["Left"], "trailing": ["Right"], "horizontal": ["Left", "Right"],
    "vertical": ["Top", "Bottom"], "all": ["Top", "Right", "Bottom", "Left"],
]

public struct Splicer {
    public let path: String
    public let source: String
    let tree: SourceFileSyntax
    let converter: SourceLocationConverter
    let mode: SpliceMode
    let line: Int
    let column: Int

    public init(path: String, source: String, mode: SpliceMode, key: String) throws(SpliceFailure) {
        let parts = key.split(separator: ":").compactMap { Int($0) }
        guard parts.count == 2 else { throw SpliceFailure("bad key \(key)") }
        self.path = path
        self.source = source
        self.mode = mode
        (line, column) = (parts[0], parts[1])
        tree = Parser.parse(source: source)
        converter = SourceLocationConverter(fileName: path, tree: tree)
    }

    // MARK: Finding the expression

    final class TagFinder: SyntaxVisitor {
        var matches: [ExprSyntax] = []
        let suffix: String
        init(suffix: String) {
            self.suffix = suffix
            super.init(viewMode: .sourceAccurate)
        }
        override func visit(_ node: FunctionCallExprSyntax) -> SyntaxVisitorContinueKind {
            if node.calledExpression.trimmedDescription == "__src", node.arguments.count == 2,
                let literal = node.arguments.last?.expression.as(StringLiteralExprSyntax.self),
                literal.trimmedDescription.hasSuffix(suffix), let first = node.arguments.first
            {
                matches.append(first.expression)
            }
            return .visitChildren
        }
    }

    static func find(in tree: SourceFileSyntax, converter: SourceLocationConverter, mode: SpliceMode, line: Int, column: Int)
        -> ExprSyntax?
    {
        var found: [ExprSyntax] = []
        switch mode {
        case .tagged:
            let finder = TagFinder(suffix: ":\(line):\(column)\"")
            finder.walk(tree)
            found = finder.matches
        case .clean:
            func walk(_ node: Syntax) {
                if let expr = node.as(ExprSyntax.self) {
                    let location = converter.location(for: expr.positionAfterSkippingLeadingTrivia)
                    if location.line == line, location.column == column { found.append(expr) }
                }
                for child in node.children(viewMode: .sourceAccurate) { walk(child) }
            }
            walk(Syntax(tree))
        }
        // A tag split before a render effect appears twice; the outermost is the whole expression.
        return found.max(by: { $0.totalLength.utf8Length < $1.totalLength.utf8Length })
    }

    func locate() throws(SpliceFailure) -> ExprSyntax {
        guard let expr = Self.find(in: tree, converter: converter, mode: mode, line: line, column: column) else {
            throw SpliceFailure("no expression for \(line):\(column) in \(path) (\(mode.rawValue))")
        }
        return expr
    }

    // MARK: Fields

    func target(for field: String, in expr: ExprSyntax) throws(SpliceFailure) -> SpliceTarget {
        if field.hasPrefix("@") { return try leafTarget(field) }
        let (root, modifiers) = chain(of: expr)
        switch field {
        case "paddingTop", "paddingRight", "paddingBottom", "paddingLeft":
            let edge = String(field.dropFirst("padding".count))
            var found: SpliceTarget?
            for modifier in modifiers where modifier.name == "padding" {
                let list = Array(modifier.call.arguments)
                if list.count == 1, list[0].label == nil {
                    if let member = list[0].expression.as(MemberAccessExprSyntax.self), member.base == nil,
                        edgeSets[member.declName.baseName.text] != nil
                    {
                        continue  // `.padding(.horizontal)`: the default amount, no argument to edit
                    }
                    found = SpliceTarget(node: list[0].expression, scope: "all four edges", isString: false)
                } else if list.count == 2, let member = list[0].expression.as(MemberAccessExprSyntax.self), member.base == nil,
                    let edges = edgeSets[member.declName.baseName.text], edges.contains(edge)
                {
                    found = SpliceTarget(node: list[1].expression, scope: edges.sorted().joined(separator: "+"), isString: false)
                }
            }
            if let found { return found }
        case "background":
            if let modifier = modifiers.last(where: { $0.name == "background" || $0.name == "fill" }),
                let first = modifier.call.arguments.first
            {
                return SpliceTarget(node: first.expression, scope: "one argument", isString: false)
            }
        case "foreground":
            if let modifier = modifiers.last(where: { $0.name == "foregroundStyle" }), let first = modifier.call.arguments.first {
                return SpliceTarget(node: first.expression, scope: "one argument", isString: false)
            }
        case "radius":
            final class Radius: SyntaxVisitor {
                var found: ExprSyntax?
                override func visit(_ node: LabeledExprSyntax) -> SyntaxVisitorContinueKind {
                    if found == nil, node.label?.text == "cornerRadius" { found = node.expression }
                    return .visitChildren
                }
            }
            for modifier in modifiers.reversed() {
                let finder = Radius(viewMode: .sourceAccurate)
                finder.walk(modifier.call)
                if let node = finder.found { return SpliceTarget(node: node, scope: "one argument", isString: false) }
            }
        case "text":
            if let call = root.as(FunctionCallExprSyntax.self), call.calledExpression.trimmedDescription == "Text",
                let first = call.arguments.first
            {
                guard let literal = first.expression.as(StringLiteralExprSyntax.self),
                    literal.segments.allSatisfy({ $0.is(StringSegmentSyntax.self) })
                else {
                    throw SpliceFailure(
                        "the text comes from `\(first.expression.trimmedDescription.prefix(30))`, not a literal here")
                }
                return SpliceTarget(node: first.expression, scope: "string literal", isString: true)
            }
        default:
            throw SpliceFailure("unknown field \(field)")
        }
        throw SpliceFailure("no \(field) argument at \(line):\(column)")
    }

    static func kind(of node: ExprSyntax) -> String {
        if node.is(IntegerLiteralExprSyntax.self) || node.is(FloatLiteralExprSyntax.self) { return "literal" }
        if let prefix = node.as(PrefixOperatorExprSyntax.self),
            prefix.expression.is(IntegerLiteralExprSyntax.self) || prefix.expression.is(FloatLiteralExprSyntax.self)
        {
            return "literal"
        }
        if node.is(BooleanLiteralExprSyntax.self) { return "bool" }
        if node.is(StringLiteralExprSyntax.self) { return "string" }
        if node.is(MemberAccessExprSyntax.self) { return "member" }
        if node.is(DeclReferenceExprSyntax.self) { return "name" }
        return "expression"
    }

    /// The last name in the argument: what SourceKit-LSP is asked about.
    static func nameToken(of node: ExprSyntax) -> AbsolutePosition? {
        if let member = node.as(MemberAccessExprSyntax.self) { return member.declName.positionAfterSkippingLeadingTrivia }
        if node.is(DeclReferenceExprSyntax.self) { return node.positionAfterSkippingLeadingTrivia }
        return nil
    }

    /// Line, UTF-8 column (1-based) and UTF-16 column (0-based, as LSP counts) of a position.
    func columns(_ position: AbsolutePosition) -> (line: Int, utf8: Int, utf16: Int) {
        let location = converter.location(for: position)
        let lineStart = position.utf8Offset - (location.column - 1)
        let bytes = Array(source.utf8)[lineStart..<position.utf8Offset]
        return (location.line, location.column, String(decoding: bytes, as: UTF8.self).utf16.count)
    }

    // MARK: Verbs

    public func chainReport() throws(SpliceFailure) -> [String: Any] {
        let (root, modifiers) = chain(of: try locate())
        let name = root.as(FunctionCallExprSyntax.self)?.calledExpression.trimmedDescription ?? root.trimmedDescription
        return ["ok": true, "name": name, "modifiers": modifierWords(modifiers)]
    }

    public func plan(field: String) throws(SpliceFailure) -> [String: Any] {
        let found = try target(for: field, in: try locate())
        return report(found, field: field)
    }

    func report(_ found: SpliceTarget, field: String) -> [String: Any] {
        let place = columns(found.node.positionAfterSkippingLeadingTrivia)
        let kind = found.kind ?? found.node.as(ExprSyntax.self).map { Self.kind(of: $0) } ?? "expression"
        var out: [String: Any] = [
            "ok": true, "field": field, "scope": found.scope, "old": found.node.trimmedDescription, "kind": kind,
            "line": place.line, "column": place.utf8, "column16": place.utf16, "mode": mode.rawValue,
            "start": found.node.positionAfterSkippingLeadingTrivia.utf8Offset,
            "end": found.node.endPositionBeforeTrailingTrivia.utf8Offset,
        ]
        if let expr = found.node.as(ExprSyntax.self), let name = Self.nameToken(of: expr) {
            let at = columns(name)
            out["nameLine"] = at.line
            out["nameColumn"] = at.utf8
            out["nameColumn16"] = at.utf16
        }
        return out
    }

    /// The new file text, after checking the stale value and the new value. Writes nothing.
    public func apply(field: String, expect: String, new value: String) throws(SpliceFailure) -> (text: String, report: [String: Any]) {
        try write(try target(for: field, in: try locate()), field: field, expect: expect, new: value)
    }

    func write(_ found: SpliceTarget, field: String, expect: String, new value: String) throws(SpliceFailure)
        -> (text: String, report: [String: Any])
    {
        let old = found.node.trimmedDescription
        if old != expect { throw SpliceFailure("stale: the file holds `\(old)`, the panel showed `\(expect)`") }
        var replacement = value
        let escaped = value.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"")
            .replacingOccurrences(of: "\n", with: "\\n")
        if found.isSegment {
            replacement = escaped
        } else if found.isString {
            replacement = "\"" + escaped + "\""
        } else if found.isIdentifier {
            guard value.range(of: #"^[A-Za-z_][A-Za-z0-9_]*$"#, options: .regularExpression) != nil else {
                throw SpliceFailure("`\(value)` is not a name")
            }
        } else {
            try Self.checkSingleExpression(replacement)
        }
        if replacement == old {
            // A no-op edit writes nothing (spec 6.5).
            var out = report(found, field: field)
            out["new"] = replacement
            out["unchanged"] = true
            return (source, out)
        }
        var bytes = Array(source.utf8)
        bytes.replaceSubrange(
            found.node.positionAfterSkippingLeadingTrivia.utf8Offset..<found.node.endPositionBeforeTrailingTrivia.utf8Offset,
            with: Array(replacement.utf8))
        let text = String(decoding: bytes, as: UTF8.self)
        let after = Parser.parse(source: text)
        if after.hasError { throw SpliceFailure("the edited file does not parse") }
        var out = report(found, field: field)
        out["new"] = replacement
        out["bytesBefore"] = source.utf8.count
        out["bytesAfter"] = bytes.count
        let afterConverter = SourceLocationConverter(fileName: path, tree: after)
        if !field.hasPrefix("="), let top = Self.find(in: after, converter: afterConverter, mode: mode, line: line, column: column) {
            out["modifiers"] = modifierWords(chain(of: top).modifiers)
        }
        return (text, out)
    }

    /// The new value must be exactly one expression on its own: `24)(`, `1 +` and `24, y: 3` are refused here, though some
    /// of them would parse inside the call.
    public static func checkSingleExpression(_ replacement: String) throws(SpliceFailure) {
        let probe = Parser.parse(source: "let _ = \(replacement)\n")
        guard !probe.hasError, probe.statements.count == 1,
            let declaration = probe.statements.first?.item.as(VariableDeclSyntax.self), declaration.bindings.count == 1,
            let initializer = declaration.bindings.first?.initializer?.value,
            initializer.trimmedDescription == replacement
        else { throw SpliceFailure("`\(replacement)` is not a single expression") }
    }
}

public func jsonLine(_ object: [String: Any]) -> String {
    let data = (try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])) ?? Data("{}".utf8)
    return String(decoding: data, as: UTF8.self)
}

/// The file no longer holds the text the splice read: someone (Claude, during a turn) wrote it meanwhile.
public struct ChangedOnDisk: Error, Sendable {
    public let path: String
}

/// Atomic write in the same folder: a temp file, then rename (plan step 11). With `ifStill`, a compare and swap (slice 2
/// step 4, rule 9): the file is read again just before the rename, and nothing is written unless it still holds exactly
/// `ifStill`, so a write that landed after the splice read the file is never overwritten.
public func atomicWrite(_ text: String, to path: String, ifStill original: String? = nil) throws {
    let url = URL(fileURLWithPath: path)
    let mode = try FileManager.default.attributesOfItem(atPath: path)[.posixPermissions] as? Int
    let temp = url.deletingLastPathComponent().appendingPathComponent(".\(url.lastPathComponent).live-edit-\(getpid())")
    try Data(text.utf8).write(to: temp, options: .withoutOverwriting)
    if let mode { try FileManager.default.setAttributes([.posixPermissions: mode], ofItemAtPath: temp.path) }
    if let original, (try? Data(contentsOf: url)) != Data(original.utf8) {
        try? FileManager.default.removeItem(at: temp)
        throw ChangedOnDisk(path: path)
    }
    if rename(temp.path, url.path) != 0 {
        try? FileManager.default.removeItem(at: temp)
        throw SpliceFailure("could not replace \(path): errno \(errno)")
    }
}
