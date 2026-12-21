// The syntax index (slice 7 step 2; map #5, #7, #10): where a value can come from, found by syntax alone, so it works in the
// app target too, where SourceKit-LSP has no build server. Per file:
//   - components (a type conforming to `View`) with the line range of `body`;
//   - button styles (`ButtonStyle`, `PrimitiveButtonStyle`) with the line range of `makeBody`, nested or private ones too;
//   - custom modifiers: a `View` (or `Text`, `Image`) extension function whose result chains off `self`, or a
//     `ViewModifier`'s `body(content:)` chaining off `content`, with the body's line range;
//   - font modifiers: a custom modifier whose chain calls `font(…)`, or calls another font modifier, with its parameters;
//   - `*Metrics` statics, with their value and its kind (literal, member, expression);
//   - environment keys (`@Entry`, or an `EnvironmentKey` read through `self[Key.self]`) with their default, and every
//     `.environment(\.key, …)` setter and `@Environment(\.key)` reader;
// and, over the whole tree, every use of those names. Test code is left out, as in the scan.
import Foundation
import SwiftParser
import SwiftSyntax

public struct IndexParam: Codable, Sendable, Equatable {
    public var label: String?
    public var name: String
    public var type: String
    public var defaultValue: String?
}

public struct IndexComponent: Codable, Sendable {
    public var name: String
    public var owner: String?
    public var access: String
    public var line: Int
    public var end: Int
    public var body: [Int]?
}

public struct IndexButtonStyle: Codable, Sendable {
    public var name: String
    public var owner: String?
    public var access: String
    public var line: Int
    public var makeBody: [Int]?
}

public struct IndexModifier: Codable, Sendable {
    public var name: String
    /// "extension" (a function on `extends`) or "viewModifier" (a `ViewModifier` type, applied with `.modifier(…)`).
    public var kind: String
    public var extends: String?
    public var owner: String?
    public var access: String
    public var line: Int
    public var body: [Int]
    /// Names the chain calls (`font`, another modifier): a font modifier is one whose chain reaches `font`.
    public var calls: [String]
    public var font: Bool
    /// When the font comes through another font modifier, its name.
    public var fontVia: String?
    public var params: [IndexParam]
}

public struct IndexMetric: Codable, Sendable {
    public var type: String
    public var name: String
    public var access: String
    public var line: Int
    public var value: String
    /// literal (`14`, `-2`), member (`Space.s3`, `.s3`, `gutter`) or expression.
    public var kind: String
}

public struct IndexEnvKey: Codable, Sendable {
    public var name: String
    public var access: String
    public var line: Int
    public var type: String?
    public var defaultValue: String?
    /// For a key declared the old way: the `EnvironmentKey` type the getter reads.
    public var keyType: String?
}

public struct IndexEnvUse: Codable, Sendable {
    public var key: String
    public var line: Int
    public var column: Int
    /// A setter's value.
    public var value: String?
    /// A reader's variable.
    public var variable: String?
}

public struct IndexFile: Codable, Sendable {
    public var components: [IndexComponent] = []
    public var buttonStyles: [IndexButtonStyle] = []
    public var modifiers: [IndexModifier] = []
    public var metrics: [IndexMetric] = []
    public var envKeys: [IndexEnvKey] = []
    public var envSetters: [IndexEnvUse] = []
    public var envReaders: [IndexEnvUse] = []
    /// `EnvironmentKey` types declared here, with their `defaultValue`.
    public var envKeyDefaults: [String: String] = [:]

    var isEmpty: Bool {
        components.isEmpty && buttonStyles.isEmpty && modifiers.isEmpty && metrics.isEmpty && envKeys.isEmpty
            && envSetters.isEmpty && envReaders.isEmpty && envKeyDefaults.isEmpty
    }
}

/// One indexed name and its uses, keyed in `IndexReport.names` by the name (`typeStyle`, `SheetMetrics.gutter`,
/// `contentMargin`), or by `name@file` where the name is declared in more than one file.
public struct IndexName: Codable, Sendable {
    /// component, buttonStyle, modifier, metric, envKey
    public var kind: String
    /// `file:line` of the declaration.
    public var decl: String
    public var count: Int
    /// `file:line:column` of each use (for an environment key: its setters and readers).
    public var uses: [String]
    public var font: Bool?
    public var defaultValue: String?
    public var setters: [String]?
    public var readers: [String]?
}

public struct IndexReport: Codable, Sendable {
    public var ok: Bool
    public var root: String
    public var ms: Int
    public var fileCount: Int
    /// Every file indexed, for the helper's mtime cache.
    public var list: [String]
    public var files: [String: IndexFile]
    public var names: [String: IndexName]
}

// MARK: One file

/// What one file declares, and every name it refers to (the latter is kept in memory only, for the uses pass).
struct FileIndex: Sendable {
    var rel: String
    var decls = IndexFile()
    /// Identifiers in expressions and types: `FilterChoice`, `CompactButtonStyle`.
    var refs: [String: [[Int]]] = [:]
    /// Names called as a member or on implicit `self`: `.typeStyle(…)`, `typeStyle(…)`.
    var calls: [String: [[Int]]] = [:]
    /// `Type.member`: written so, or as `Self.member` or a bare `member` inside `Type`.
    var members: [String: [[Int]]] = [:]
}

final class IndexVisitor: SyntaxVisitor {
    let converter: SourceLocationConverter
    var out: FileIndex
    /// The enclosing types (an extension counts as its type), innermost last.
    var types: [String] = []

    init(rel: String, tree: SourceFileSyntax) {
        converter = SourceLocationConverter(fileName: rel, tree: tree)
        out = FileIndex(rel: rel)
        super.init(viewMode: .sourceAccurate)
    }

    func at(_ node: some SyntaxProtocol) -> [Int] {
        let l = converter.location(for: node.positionAfterSkippingLeadingTrivia)
        return [l.line, l.column]
    }

    func line(_ node: some SyntaxProtocol) -> Int { at(node)[0] }

    func endLine(_ node: some SyntaxProtocol) -> Int {
        converter.location(for: node.endPositionBeforeTrailingTrivia).line
    }

    func range(_ node: some SyntaxProtocol) -> [Int] { [line(node), endLine(node)] }

    var owner: String? { types.isEmpty ? nil : types.joined(separator: ".") }

    // MARK: Types

    override func visit(_ node: StructDeclSyntax) -> SyntaxVisitorContinueKind {
        nominal(name: node.name.text, modifiers: node.modifiers, inherits: node.inheritanceClause, members: node.memberBlock,
                node: node)
        types.append(node.name.text)
        return .visitChildren
    }
    override func visitPost(_ node: StructDeclSyntax) { types.removeLast() }

    override func visit(_ node: ClassDeclSyntax) -> SyntaxVisitorContinueKind {
        nominal(name: node.name.text, modifiers: node.modifiers, inherits: node.inheritanceClause, members: node.memberBlock,
                node: node)
        types.append(node.name.text)
        return .visitChildren
    }
    override func visitPost(_ node: ClassDeclSyntax) { types.removeLast() }

    override func visit(_ node: EnumDeclSyntax) -> SyntaxVisitorContinueKind {
        nominal(name: node.name.text, modifiers: node.modifiers, inherits: node.inheritanceClause, members: node.memberBlock,
                node: node)
        types.append(node.name.text)
        return .visitChildren
    }
    override func visitPost(_ node: EnumDeclSyntax) { types.removeLast() }

    override func visit(_ node: ActorDeclSyntax) -> SyntaxVisitorContinueKind {
        types.append(node.name.text)
        return .visitChildren
    }
    override func visitPost(_ node: ActorDeclSyntax) { types.removeLast() }

    override func visit(_ node: ExtensionDeclSyntax) -> SyntaxVisitorContinueKind {
        let extended = lastComponent(node.extendedType.trimmedDescription)
        switch extended {
        case "View", "Text", "Image":
            for item in node.memberBlock.members {
                if let f = item.decl.as(FunctionDeclSyntax.self) { extensionModifier(f, extends: extended, outer: node.modifiers) }
            }
        case "EnvironmentValues":
            for item in node.memberBlock.members {
                if let v = item.decl.as(VariableDeclSyntax.self) { environmentKey(v, outer: node.modifiers) }
            }
        default:
            break
        }
        types.append(extended)
        return .visitChildren
    }
    override func visitPost(_ node: ExtensionDeclSyntax) { types.removeLast() }

    func nominal(
        name: String, modifiers: DeclModifierListSyntax, inherits: InheritanceClauseSyntax?, members: MemberBlockSyntax,
        node: some SyntaxProtocol
    ) {
        let conforms = Set((inherits?.inheritedTypes ?? []).map { lastComponent($0.type.trimmedDescription) })
        let access = accessLevel(modifiers)
        let functions = members.members.compactMap { $0.decl.as(FunctionDeclSyntax.self) }
        if conforms.contains("View") {
            let body = members.members.compactMap { $0.decl.as(VariableDeclSyntax.self) }
                .first { $0.bindings.first?.pattern.as(IdentifierPatternSyntax.self)?.identifier.text == "body" }
            out.decls.components.append(
                IndexComponent(name: name, owner: owner, access: access, line: line(node), end: endLine(node),
                               body: body.map(range)))
        }
        if conforms.contains("ButtonStyle") || conforms.contains("PrimitiveButtonStyle") {
            let makeBody = functions.first { $0.name.text == "makeBody" }
            out.decls.buttonStyles.append(
                IndexButtonStyle(name: name, owner: owner, access: access, line: line(node), makeBody: makeBody.map(range)))
        }
        if conforms.contains("ViewModifier"), let body = functions.first(where: { $0.name.text == "body" }),
            let code = body.body
        {
            let param = body.signature.parameterClause.parameters.first
            let content = param.map { ($0.secondName ?? $0.firstName).text } ?? "content"
            if let calls = chainCalls(code, root: content) {
                let params = members.members.compactMap { $0.decl.as(VariableDeclSyntax.self) }
                    .filter { v in !v.modifiers.contains { $0.name.text == "static" } }
                    .flatMap { v in
                        v.bindings.compactMap { b -> IndexParam? in
                            guard let id = b.pattern.as(IdentifierPatternSyntax.self), b.accessorBlock == nil, v.attributes.isEmpty
                            else { return nil }
                            return IndexParam(label: id.identifier.text, name: id.identifier.text,
                                              type: b.typeAnnotation?.type.trimmedDescription ?? "",
                                              defaultValue: b.initializer?.value.trimmedDescription)
                        }
                    }
                out.decls.modifiers.append(
                    IndexModifier(name: name, kind: "viewModifier", extends: nil, owner: owner, access: access,
                                  line: line(node), body: range(code), calls: calls, font: calls.contains("font"),
                                  fontVia: nil, params: params))
            }
        }
        if conforms.contains("EnvironmentKey") {
            for v in members.members.compactMap({ $0.decl.as(VariableDeclSyntax.self) }) {
                for b in v.bindings where b.pattern.as(IdentifierPatternSyntax.self)?.identifier.text == "defaultValue" {
                    out.decls.envKeyDefaults[name] = b.initializer?.value.trimmedDescription
                        ?? b.accessorBlock.flatMap(singleExpression)?.trimmedDescription
                }
            }
        }
        if name.hasSuffix("Metrics") {
            for v in members.members.compactMap({ $0.decl.as(VariableDeclSyntax.self) })
            where v.modifiers.contains(where: { $0.name.text == "static" }) {
                for b in v.bindings {
                    guard let id = b.pattern.as(IdentifierPatternSyntax.self) else { continue }
                    let value = b.initializer?.value ?? b.accessorBlock.flatMap(singleExpression)
                    guard let value else { continue }
                    out.decls.metrics.append(
                        IndexMetric(type: name, name: id.identifier.text, access: access, line: line(v),
                                    value: value.trimmedDescription, kind: valueKind(value)))
                }
            }
        }
    }

    func extensionModifier(_ f: FunctionDeclSyntax, extends: String, outer: DeclModifierListSyntax) {
        guard let code = f.body, let calls = chainCalls(code, root: "self") else { return }
        let params = f.signature.parameterClause.parameters.map { p in
            IndexParam(label: p.firstName.text == "_" ? nil : p.firstName.text, name: (p.secondName ?? p.firstName).text,
                       type: p.type.trimmedDescription, defaultValue: p.defaultValue?.value.trimmedDescription)
        }
        let access = f.modifiers.isEmpty ? accessLevel(outer) : accessLevel(f.modifiers)
        out.decls.modifiers.append(
            IndexModifier(name: f.name.text, kind: "extension", extends: extends, owner: nil, access: access,
                          line: line(f.name), body: range(code), calls: calls, font: calls.contains("font"), fontVia: nil,
                          params: params))
    }

    func environmentKey(_ v: VariableDeclSyntax, outer: DeclModifierListSyntax) {
        let entry = v.attributes.contains { $0.as(AttributeSyntax.self)?.attributeName.trimmedDescription == "Entry" }
        let access = v.modifiers.contains(where: { ["public", "private", "fileprivate", "internal", "package"].contains($0.name.text) })
            ? accessLevel(v.modifiers) : accessLevel(outer)
        for b in v.bindings {
            guard let id = b.pattern.as(IdentifierPatternSyntax.self) else { continue }
            let type = b.typeAnnotation?.type.trimmedDescription
            if entry {
                let fallback = type.map { $0.hasSuffix("?") } == true ? "nil" : nil
                out.decls.envKeys.append(
                    IndexEnvKey(name: id.identifier.text, access: access, line: line(v), type: type,
                                defaultValue: b.initializer?.value.trimmedDescription ?? fallback, keyType: nil))
            } else if let accessors = b.accessorBlock, let key = subscriptKey(accessors) {
                out.decls.envKeys.append(
                    IndexEnvKey(name: id.identifier.text, access: access, line: line(v), type: type, defaultValue: nil,
                                keyType: key))
            }
        }
    }

    /// `self[FooKey.self]` in a getter: `FooKey`.
    func subscriptKey(_ accessors: AccessorBlockSyntax) -> String? {
        let text = accessors.trimmedDescription
        guard let r = text.range(of: #"self\[\s*([A-Za-z_][\w.]*)\.self\s*\]"#, options: .regularExpression) else { return nil }
        let inner = text[r].dropFirst(5).drop { $0 == " " }
        return lastComponent(String(inner.prefix { $0 != "]" }).replacingOccurrences(of: ".self", with: "")
            .trimmingCharacters(in: .whitespaces))
    }

    // MARK: Uses and environment

    override func visit(_ node: DeclReferenceExprSyntax) -> SyntaxVisitorContinueKind {
        let name = node.baseName.text
        let pos = at(node)
        out.refs[name, default: []].append(pos)
        let parent = node.parent
        if let member = parent?.as(MemberAccessExprSyntax.self), member.declName.id == node.id {
            if member.parent?.as(FunctionCallExprSyntax.self)?.calledExpression.id == member.id {
                out.calls[name, default: []].append(pos)
            }
            if let base = member.base {
                let b = lastComponent(base.trimmedDescription)
                let type = b == "Self" ? types.last : b
                if let type { out.members["\(type).\(name)", default: []].append(pos) }
            }
        } else {
            if parent?.as(FunctionCallExprSyntax.self)?.calledExpression.id == node.id {
                out.calls[name, default: []].append(pos)
            }
            if let type = types.last { out.members["\(type).\(name)", default: []].append(pos) }
        }
        return .visitChildren
    }

    override func visit(_ node: IdentifierTypeSyntax) -> SyntaxVisitorContinueKind {
        out.refs[node.name.text, default: []].append(at(node))
        return .visitChildren
    }

    override func visit(_ node: MemberTypeSyntax) -> SyntaxVisitorContinueKind {
        out.refs[node.name.text, default: []].append(at(node.name))
        return .visitChildren
    }

    override func visit(_ node: FunctionCallExprSyntax) -> SyntaxVisitorContinueKind {
        let callee = node.calledExpression.as(MemberAccessExprSyntax.self)?.declName
            ?? node.calledExpression.as(DeclReferenceExprSyntax.self)
        if let callee, callee.baseName.text == "environment", node.arguments.count == 2,
            let key = keyPathName(node.arguments.first?.expression)
        {
            let pos = at(callee)
            out.decls.envSetters.append(
                IndexEnvUse(key: key, line: pos[0], column: pos[1],
                            value: node.arguments.dropFirst().first?.expression.trimmedDescription, variable: nil))
        }
        return .visitChildren
    }

    override func visit(_ node: AttributeSyntax) -> SyntaxVisitorContinueKind {
        guard node.attributeName.trimmedDescription == "Environment", case .argumentList(let args)? = node.arguments,
            let key = keyPathName(args.first?.expression)
        else { return .visitChildren }
        let variable = node.parent?.parent?.as(VariableDeclSyntax.self)?.bindings.first?.pattern.trimmedDescription
        let pos = at(node)
        out.decls.envReaders.append(IndexEnvUse(key: key, line: pos[0], column: pos[1], value: nil, variable: variable))
        return .visitChildren
    }
}

// MARK: Helpers

func lastComponent(_ type: String) -> String {
    let bare = type.split(separator: "<").first.map(String.init) ?? type
    return bare.split(separator: ".").last.map(String.init) ?? bare
}

func accessLevel(_ modifiers: DeclModifierListSyntax) -> String {
    for m in modifiers {
        switch m.name.text {
        case "public", "open": return "public"
        case "private": return "private"
        case "fileprivate": return "fileprivate"
        case "package": return "package"
        case "internal": return "internal"
        default: continue
        }
    }
    return "internal"
}

/// `\.contentMargin`: `contentMargin`.
func keyPathName(_ expr: ExprSyntax?) -> String? {
    guard let kp = expr?.as(KeyPathExprSyntax.self), kp.root == nil, kp.components.count == 1,
        case .property(let p) = kp.components.first?.component
    else { return nil }
    return p.declName.baseName.text
}

/// A getter's single expression: `{ 14 }` or `{ get { 14 } }`.
func singleExpression(_ block: AccessorBlockSyntax) -> ExprSyntax? {
    switch block.accessors {
    case .getter(let items):
        return items.count == 1 ? items.first?.item.as(ExprSyntax.self) ?? returned(items.first?.item) : nil
    case .accessors(let list):
        guard let get = list.first(where: { $0.accessorSpecifier.text == "get" })?.body?.statements, get.count == 1
        else { return nil }
        return get.first?.item.as(ExprSyntax.self) ?? returned(get.first?.item)
    }
}

func returned(_ item: CodeBlockItemSyntax.Item?) -> ExprSyntax? {
    item?.as(ReturnStmtSyntax.self)?.expression
}

func valueKind(_ e: ExprSyntax) -> String {
    if e.is(IntegerLiteralExprSyntax.self) || e.is(FloatLiteralExprSyntax.self) || e.is(BooleanLiteralExprSyntax.self)
        || e.is(StringLiteralExprSyntax.self)
    {
        return "literal"
    }
    if let p = e.as(PrefixOperatorExprSyntax.self), p.operator.text == "-", valueKind(p.expression) == "literal" {
        return "literal"
    }
    return isMemberPath(e) ? "member" : "expression"
}

func isMemberPath(_ e: ExprSyntax) -> Bool {
    if e.is(DeclReferenceExprSyntax.self) { return true }
    if let m = e.as(MemberAccessExprSyntax.self) { return m.base.map(isMemberPath) ?? true }
    return false
}

/// The names a body's result calls along its chain, when the chain starts at `root` (`self`, implicit, or a
/// `ViewModifier`'s content); nil when no result does. `font(role.font(…)).lineSpacing(x)` off implicit self gives
/// ["font", "lineSpacing"]; `VStack { self }` gives nil.
func chainCalls(_ body: CodeBlockSyntax, root: String) -> [String]? {
    var results: [ExprSyntax] = []
    if body.statements.count == 1, let e = body.statements.first?.item.as(ExprSyntax.self) { results.append(e) }
    for item in body.statements {
        if let r = returned(item.item) { results.append(r) }
    }
    // A `return` inside an `if` or `#if` in the body.
    for token in body.tokens(viewMode: .sourceAccurate) where token.tokenKind == .keyword(.return) {
        if let r = token.parent?.as(ReturnStmtSyntax.self)?.expression, !results.contains(where: { $0.id == r.id }),
            !insideClosure(r, below: body)
        {
            results.append(r)
        }
    }
    var found: [String]? = nil
    for r in results {
        if let names = chain(r, root: root) { found = (found ?? []) + names.filter { !(found ?? []).contains($0) } }
    }
    return found
}

func insideClosure(_ node: some SyntaxProtocol, below top: some SyntaxProtocol) -> Bool {
    var cur = node.parent
    while let c = cur, c.id != top.id {
        if c.is(ClosureExprSyntax.self) { return true }
        cur = c.parent
    }
    return false
}

func chain(_ expr: ExprSyntax, root: String) -> [String]? {
    var names: [String] = []
    var cur = expr
    var called = false
    while true {
        if let call = cur.as(FunctionCallExprSyntax.self) {
            cur = call.calledExpression
            called = true
            continue
        }
        if let m = cur.as(MemberAccessExprSyntax.self) {
            if called { names.append(m.declName.baseName.text) }
            guard let base = m.base else { return nil }
            cur = base
            called = false
            continue
        }
        if let p = cur.as(PostfixIfConfigExprSyntax.self), let base = p.base {
            cur = base
            called = false
            continue
        }
        if let t = cur.as(TryExprSyntax.self) {
            cur = t.expression
            continue
        }
        if let d = cur.as(DeclReferenceExprSyntax.self) {
            let name = d.baseName.text
            if name == root { return names.reversed() }
            // A lowercase function called on implicit self: `font(…)`, `modifier(…)`, `typeStyle(…)`.
            if root == "self", called, let first = name.first, first.isLowercase {
                names.append(name)
                return names.reversed()
            }
            return nil
        }
        return nil
    }
}

// MARK: The tree

public func indexFiles(root: String) throws -> [String] {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/usr/bin/git")
    process.arguments = ["-C", root, "ls-files", "-z", "-co", "--exclude-standard"]
    let pipe = Pipe()
    process.standardOutput = pipe
    try process.run()
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    process.waitUntilExit()
    guard process.terminationStatus == 0 else { throw GenError("git", "git ls-files failed in \(root)") }
    let fm = FileManager.default
    return data.split(separator: 0).map { String(decoding: $0, as: UTF8.self) }.filter { rel in
        guard rel.hasSuffix(".swift"), !isTestPath(rel) else { return false }
        let path = (root as NSString).appendingPathComponent(rel)
        guard let type = try? fm.attributesOfItem(atPath: path)[.type] as? FileAttributeType else { return false }
        return type == .typeRegular
    }.sorted()
}

final class Collected: @unchecked Sendable {
    let lock = NSLock()
    var files: [FileIndex] = []
    func add(_ f: FileIndex) {
        lock.lock()
        files.append(f)
        lock.unlock()
    }
}

func indexSource(_ source: String, rel: String) -> FileIndex {
    let tree = Parser.parse(source: source)
    let visitor = IndexVisitor(rel: rel, tree: tree)
    visitor.walk(tree)
    return visitor.out
}

/// The index of `rels` under `root` (every non-test Swift file when nil).
public func buildIndex(root: String, rels: [String]? = nil) throws -> IndexReport {
    let started = Date()
    let list = try rels ?? indexFiles(root: root)
    let collected = Collected()
    DispatchQueue.concurrentPerform(iterations: list.count) { i in
        let rel = list[i]
        guard let source = try? String(contentsOfFile: (root as NSString).appendingPathComponent(rel), encoding: .utf8)
        else { return }
        collected.add(indexSource(source, rel: rel))
    }
    var report = merge(collected.files.sorted { $0.rel < $1.rel })
    report.root = root
    report.list = list
    report.ms = Int(Date().timeIntervalSince(started) * 1000)
    return report
}

/// Every file's declarations, and the uses of each declared name across all of them.
func merge(_ files: [FileIndex]) -> IndexReport {
    struct Decl {
        var key: String
        var kind: String
        var rel: String
        var line: Int
        var access: String
        var font: Bool? = nil
        var defaultValue: String? = nil
    }
    var decls: [Decl] = []
    var outFiles: [String: IndexFile] = [:]
    var keyDefaults: [String: String] = [:]
    for f in files { keyDefaults.merge(f.decls.envKeyDefaults) { a, _ in a } }

    // Font modifiers through other font modifiers: `GlassBar`'s label style calls `typeStyle(…)`, which calls `font(…)`.
    var fontNames = Set(files.flatMap { $0.decls.modifiers.filter(\.font).map(\.name) })
    var via: [String: String] = [:]
    var grew = true
    while grew {
        grew = false
        for f in files {
            for m in f.decls.modifiers where !fontNames.contains(m.name) {
                if let through = m.calls.first(where: { fontNames.contains($0) }) {
                    fontNames.insert(m.name)
                    via[m.name] = through
                    grew = true
                }
            }
        }
    }

    for var f in files {
        for i in f.decls.modifiers.indices where !f.decls.modifiers[i].font {
            if let v = via[f.decls.modifiers[i].name] {
                f.decls.modifiers[i].font = true
                f.decls.modifiers[i].fontVia = v
            }
        }
        for i in f.decls.envKeys.indices where f.decls.envKeys[i].defaultValue == nil {
            if let k = f.decls.envKeys[i].keyType { f.decls.envKeys[i].defaultValue = keyDefaults[k] }
        }
        let d = f.decls
        for c in d.components { decls.append(Decl(key: c.name, kind: "component", rel: f.rel, line: c.line, access: c.access)) }
        for s in d.buttonStyles {
            decls.append(Decl(key: s.name, kind: "buttonStyle", rel: f.rel, line: s.line, access: s.access))
        }
        for m in d.modifiers {
            decls.append(Decl(key: m.name, kind: "modifier", rel: f.rel, line: m.line, access: m.access, font: m.font))
        }
        for m in d.metrics {
            decls.append(Decl(key: "\(m.type).\(m.name)", kind: "metric", rel: f.rel, line: m.line, access: m.access))
        }
        for k in d.envKeys {
            decls.append(Decl(key: k.name, kind: "envKey", rel: f.rel, line: k.line, access: k.access,
                              defaultValue: k.defaultValue))
        }
        if !d.isEmpty { outFiles[f.rel] = d }
    }

    let setters = files.flatMap { f in f.decls.envSetters.map { (f.rel, $0) } }
    let readers = files.flatMap { f in f.decls.envReaders.map { (f.rel, $0) } }
    let byKey = Dictionary(grouping: decls, by: \.key)
    var names: [String: IndexName] = [:]
    for (key, group) in byKey {
        for decl in group {
            let name = group.count == 1 ? key : "\(key)@\(decl.rel)"
            // A use in a file that declares the name is that file's; elsewhere it goes to the one visible declaration
            // (private and fileprivate ones are visible only in their file).
            let visible = group.filter { $0.access != "private" && $0.access != "fileprivate" }
            func owns(_ rel: String) -> Bool {
                if group.contains(where: { $0.rel == rel }) { return decl.rel == rel }
                return visible.first?.rel == decl.rel && visible.first?.line == decl.line
            }
            func positions(_ table: KeyPath<FileIndex, [String: [[Int]]]>, _ k: String) -> [String] {
                files.flatMap { f -> [String] in
                    guard owns(f.rel), let at = f[keyPath: table][k] else { return [] }
                    return at.map { "\(f.rel):\($0[0]):\($0[1])" }
                }
            }
            var entry = IndexName(kind: decl.kind, decl: "\(decl.rel):\(decl.line)", count: 0, uses: [], font: decl.font,
                                  defaultValue: decl.defaultValue)
            switch decl.kind {
            case "modifier":
                // A `ViewModifier` type is used by name, in `.modifier(Name())`; an extension function by its calls.
                entry.uses = key.first?.isUppercase == true ? positions(\.refs, key) : positions(\.calls, key)
            case "metric":
                entry.uses = positions(\.members, key)
            case "envKey":
                entry.setters = setters.filter { owns($0.0) && $0.1.key == key }.map { "\($0.0):\($0.1.line):\($0.1.column)" }
                entry.readers = readers.filter { owns($0.0) && $0.1.key == key }.map { "\($0.0):\($0.1.line):\($0.1.column)" }
                entry.uses = (entry.setters ?? []) + (entry.readers ?? [])
            default:
                entry.uses = positions(\.refs, key)
            }
            entry.uses = Array(Set(entry.uses)).sorted()
            entry.count = entry.uses.count
            names[name] = entry
        }
    }
    return IndexReport(ok: true, root: "", ms: 0, fileCount: files.count, list: [], files: outFiles, names: names)
}
