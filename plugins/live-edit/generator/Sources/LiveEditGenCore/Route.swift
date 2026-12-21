// The route classifier (spec 4.9): which way an edit, or a batch of them, reaches the running app, read from the real files'
// syntax, old text against new. Cheapest first:
//
//   override  every change stays inside a value-override site (Live.swift): shown at once, then reloaded quietly (step 15)
//   reload    InjectionNext recompiles the file and every body runs again with its state kept
//   reset     reload, then the root is rebuilt: the change sits in code that already ran (a @State's first value, appear code)
//   rebuild   xcodebuild and relaunch: the running app can't take it (layout, new symbols other files need, files added or gone)
//
// Ported from the spike's Route.swift. `live-edit-gen route` runs it long-lived, one JSON request per line.
import Foundation
import SwiftParser
import SwiftSyntax

public enum Route: Int, Comparable, Codable, Sendable {
    case override, reload, reset, rebuild
    public static func < (a: Route, b: Route) -> Bool { a.rawValue < b.rawValue }
    var name: String { ["override", "reload", "reset", "rebuild"][rawValue] }
    public func encode(to encoder: any Encoder) throws {
        var c = encoder.singleValueContainer()
        try c.encode(name)
    }
    public init(from decoder: any Decoder) throws {
        let name = try decoder.singleValueContainer().decode(String.self)
        self = Route(rawValue: ["override", "reload", "reset", "rebuild"].firstIndex(of: name) ?? 1) ?? .reload
    }
}

public struct Finding: Codable, Sendable {
    public var route: Route
    public var reason: String
    public var line: Int?
}

public struct FileAnswer: Codable, Sendable {
    public var rel: String
    public var route: Route
    public var findings: [Finding]
    /// override: the sites that changed, so the helper can clear them after the reload, and their new source text.
    public var liveKeys: [String]
    public var liveValues: [String: String] = [:]
    /// Files holding a stored static that captured a changed value: they reload too.
    public var alsoReload: [String]
}

public struct TurnAnswer: Codable, Sendable {
    public var route: Route
    public var reason: String
    public var files: [FileAnswer]
    public var ms: Double
}

public struct RouteRequest: Decodable, Sendable {
    public struct File: Decodable, Sendable {
        public var rel: String
        public var old: String?
        public var new: String?
    }
    public var files: [File]
}

// MARK: Declarations

let stateWrappers: Set<String> = ["State", "StateObject", "SceneStorage", "AppStorage"]
let appearCalls: Set<String> = ["onAppear", "task", "onFirstAppear"]
let launchConformances: Set<String> = ["App", "NSApplicationDelegate"]

struct Decl {
    var key: String
    var name: String
    var kind: String  // var, func, init, type, case, typealias, subscript, extension, conformance, macro
    var signature: String  // tokens of everything but the value or body
    var body: [TokenSyntax]  // tokens of the value or body
    var stored = false
    var stateWrapped = false
    var isStatic = false
    var isPrivate = false
    var launchTime = false  // inside an App, an app delegate or the @main type: it ran once at launch
    var classInit = false
    var line = 0
    var inheritance = ""
}

final class DeclIndex: SyntaxVisitor {
    let converter: SourceLocationConverter
    var decls: [String: Decl] = [:]
    private var containers: [(name: String, kind: String, launch: Bool)] = []

    init(_ tree: SourceFileSyntax, rel: String) {
        converter = SourceLocationConverter(fileName: rel, tree: tree)
        super.init(viewMode: .sourceAccurate)
        walk(tree)
    }

    private var path: String { containers.map(\.name).joined(separator: ".") }
    private func line(_ n: some SyntaxProtocol) -> Int { n.startLocation(converter: converter).line }
    private func text(_ n: (some SyntaxProtocol)?) -> String {
        n.map { $0.tokens(viewMode: .sourceAccurate).map(\.text).joined(separator: " ") } ?? ""
    }
    private func isPrivate(_ m: DeclModifierListSyntax) -> Bool {
        m.contains { [.keyword(.private), .keyword(.fileprivate)].contains($0.name.tokenKind) }
    }
    private func isStatic(_ m: DeclModifierListSyntax) -> Bool {
        m.contains { [.keyword(.static), .keyword(.class)].contains($0.name.tokenKind) }
    }
    private func qualified(_ name: String) -> String { (path.isEmpty ? "" : path + ".") + name }

    private func add(_ d: Decl) {
        var d = d
        d.launchTime = d.launchTime || containers.contains { $0.launch }
        var key = d.key
        var n = 2
        while decls[key] != nil {
            key = "\(d.key)#\(n)"
            n += 1
        }
        d.key = key
        decls[key] = d
    }

    private func enter(
        _ name: String, kind: String, inheritance: InheritanceClauseSyntax?, attributes: AttributeListSyntax,
        modifiers: DeclModifierListSyntax, generics: String, node: some SyntaxProtocol
    ) {
        let inherited = inheritance?.inheritedTypes.map { $0.type.trimmedDescription } ?? []
        let launch = inherited.contains { launchConformances.contains($0) } || attributes.trimmedDescription.contains("@main")
        add(
            Decl(
                key: qualified(name), name: name, kind: "type",
                signature: "\(text(attributes)) \(text(modifiers)) \(kind) \(name) \(generics) \(text(inheritance))", body: [],
                isPrivate: isPrivate(modifiers), line: line(node), inheritance: text(inheritance)))
        containers.append((name, kind, launch))
    }

    override func visit(_ n: StructDeclSyntax) -> SyntaxVisitorContinueKind {
        enter(n.name.text, kind: "struct", inheritance: n.inheritanceClause, attributes: n.attributes, modifiers: n.modifiers,
              generics: text(n.genericParameterClause), node: n)
        return .visitChildren
    }
    override func visitPost(_ n: StructDeclSyntax) { containers.removeLast() }
    override func visit(_ n: ClassDeclSyntax) -> SyntaxVisitorContinueKind {
        enter(n.name.text, kind: "class", inheritance: n.inheritanceClause, attributes: n.attributes, modifiers: n.modifiers,
              generics: text(n.genericParameterClause), node: n)
        return .visitChildren
    }
    override func visitPost(_ n: ClassDeclSyntax) { containers.removeLast() }
    override func visit(_ n: ActorDeclSyntax) -> SyntaxVisitorContinueKind {
        enter(n.name.text, kind: "actor", inheritance: n.inheritanceClause, attributes: n.attributes, modifiers: n.modifiers,
              generics: text(n.genericParameterClause), node: n)
        return .visitChildren
    }
    override func visitPost(_ n: ActorDeclSyntax) { containers.removeLast() }
    override func visit(_ n: EnumDeclSyntax) -> SyntaxVisitorContinueKind {
        enter(n.name.text, kind: "enum", inheritance: n.inheritanceClause, attributes: n.attributes, modifiers: n.modifiers,
              generics: text(n.genericParameterClause), node: n)
        return .visitChildren
    }
    override func visitPost(_ n: EnumDeclSyntax) { containers.removeLast() }
    override func visit(_ n: ProtocolDeclSyntax) -> SyntaxVisitorContinueKind {
        enter(n.name.text, kind: "protocol", inheritance: n.inheritanceClause, attributes: n.attributes, modifiers: n.modifiers,
              generics: "", node: n)
        return .visitChildren
    }
    override func visitPost(_ n: ProtocolDeclSyntax) { containers.removeLast() }
    override func visit(_ n: ExtensionDeclSyntax) -> SyntaxVisitorContinueKind {
        // Members of an extension are keyed under the extended type, so moving a member between the type and an extension
        // is no change.
        let name = n.extendedType.trimmedDescription
        let inherited = n.inheritanceClause?.inheritedTypes.map { $0.type.trimmedDescription } ?? []
        if !inherited.isEmpty {
            add(Decl(key: "\(name)+conformance:\(inherited.joined(separator: ","))", name: name, kind: "conformance",
                     signature: text(n.inheritanceClause), body: [], line: line(n)))
        }
        containers.append((name, "extension", inherited.contains { launchConformances.contains($0) }))
        return .visitChildren
    }
    override func visitPost(_ n: ExtensionDeclSyntax) { containers.removeLast() }

    override func visit(_ n: VariableDeclSyntax) -> SyntaxVisitorContinueKind {
        let inType = containers.last.map { ["struct", "class", "actor", "enum", "extension"].contains($0.kind) } ?? false
        let wrapped = n.attributes.contains { attr in
            guard let a = attr.as(AttributeSyntax.self) else { return false }
            return stateWrappers.contains(a.attributeName.trimmedDescription)
        }
        for binding in n.bindings {
            let name = binding.pattern.trimmedDescription
            var observersOnly = true
            if let block = binding.accessorBlock {
                if case .accessors(let list) = block.accessors {
                    observersOnly = list.allSatisfy { [.keyword(.willSet), .keyword(.didSet)].contains($0.accessorSpecifier.tokenKind) }
                } else {
                    observersOnly = false
                }
            }
            let isStaticVar = isStatic(n.modifiers)
            let stored = inType && !isStaticVar && observersOnly && containers.last?.kind != "extension"
            let signature = "\(text(n.attributes)) \(text(n.modifiers)) \(n.bindingSpecifier.text) \(name) \(text(binding.typeAnnotation))"
                + (observersOnly ? "" : " {computed}")
            var body: [TokenSyntax] = []
            if let i = binding.initializer { body += Array(i.value.tokens(viewMode: .sourceAccurate)) }
            if let a = binding.accessorBlock { body += Array(a.tokens(viewMode: .sourceAccurate)) }
            add(Decl(key: qualified(name), name: name, kind: "var", signature: signature, body: body, stored: stored,
                     stateWrapped: wrapped, isStatic: isStaticVar, isPrivate: isPrivate(n.modifiers), line: line(binding)))
        }
        return .skipChildren
    }

    private func withoutDefaults(_ s: FunctionSignatureSyntax) -> FunctionSignatureSyntax {
        var s = s
        s.parameterClause.parameters = FunctionParameterListSyntax(s.parameterClause.parameters.map { p in
            var p = p
            p.defaultValue = nil
            return p
        })
        return s
    }

    override func visit(_ n: FunctionDeclSyntax) -> SyntaxVisitorContinueKind {
        let labels = n.signature.parameterClause.parameters.map { $0.firstName.text }.joined(separator: ":")
        let defaults = n.signature.parameterClause.parameters.compactMap { $0.defaultValue }.flatMap {
            Array($0.tokens(viewMode: .sourceAccurate))
        }
        add(Decl(
            key: qualified("\(n.name.text)(\(labels))"), name: n.name.text, kind: "func",
            signature: "\(text(n.attributes)) \(text(n.modifiers)) func \(n.name.text) \(text(n.genericParameterClause)) \(text(withoutDefaults(n.signature))) \(text(n.genericWhereClause))",
            body: defaults + (n.body.map { Array($0.tokens(viewMode: .sourceAccurate)) } ?? []), isStatic: isStatic(n.modifiers),
            isPrivate: isPrivate(n.modifiers), line: line(n)))
        return .skipChildren
    }

    override func visit(_ n: InitializerDeclSyntax) -> SyntaxVisitorContinueKind {
        let labels = n.signature.parameterClause.parameters.map { $0.firstName.text }.joined(separator: ":")
        let defaults = n.signature.parameterClause.parameters.compactMap { $0.defaultValue }.flatMap {
            Array($0.tokens(viewMode: .sourceAccurate))
        }
        let inClass = containers.last.map { ["class", "actor"].contains($0.kind) } ?? false
        add(Decl(
            key: qualified("init(\(labels))"), name: "init", kind: "init",
            signature: "\(text(n.attributes)) \(text(n.modifiers)) init \(text(n.genericParameterClause)) \(text(withoutDefaults(n.signature)))",
            body: defaults + (n.body.map { Array($0.tokens(viewMode: .sourceAccurate)) } ?? []), isPrivate: isPrivate(n.modifiers),
            classInit: inClass, line: line(n)))
        return .skipChildren
    }

    override func visit(_ n: EnumCaseDeclSyntax) -> SyntaxVisitorContinueKind {
        for element in n.elements {
            add(Decl(key: qualified("case " + element.name.text), name: element.name.text, kind: "case", signature: text(element),
                     body: [], line: line(element)))
        }
        return .skipChildren
    }

    override func visit(_ n: TypeAliasDeclSyntax) -> SyntaxVisitorContinueKind {
        add(Decl(key: qualified(n.name.text), name: n.name.text, kind: "typealias", signature: text(n), body: [],
                 isPrivate: isPrivate(n.modifiers), line: line(n)))
        return .skipChildren
    }

    override func visit(_ n: SubscriptDeclSyntax) -> SyntaxVisitorContinueKind {
        add(Decl(key: qualified("subscript\(text(n.parameterClause))"), name: "subscript", kind: "subscript",
                 signature: "\(text(n.modifiers)) subscript \(text(n.parameterClause)) \(text(n.returnClause))",
                 body: n.accessorBlock.map { Array($0.tokens(viewMode: .sourceAccurate)) } ?? [], line: line(n)))
        return .skipChildren
    }

    // Top-level statements and macros: compared as one body.
    override func visit(_ n: MacroExpansionDeclSyntax) -> SyntaxVisitorContinueKind {
        add(Decl(key: qualified("#\(n.macroName.text)"), name: n.macroName.text, kind: "macro", signature: "",
                 body: Array(n.tokens(viewMode: .sourceAccurate)), line: line(n)))
        return .skipChildren
    }
}

// MARK: Token diff

/// Changed ranges, as (old token range, new token range). Longest common subsequence when small enough, else a common
/// prefix and suffix are trimmed and the middle is one hunk.
func tokenHunks(_ a: [String], _ b: [String]) -> [(Range<Int>, Range<Int>)] {
    var lo = 0
    while lo < a.count, lo < b.count, a[lo] == b[lo] { lo += 1 }
    var ha = a.count, hb = b.count
    while ha > lo, hb > lo, a[ha - 1] == b[hb - 1] {
        ha -= 1
        hb -= 1
    }
    if lo == ha && lo == hb { return [] }
    let n = ha - lo, m = hb - lo
    guard n * m <= 4_000_000, n > 0, m > 0 else { return [(lo..<ha, lo..<hb)] }
    var dp = [[Int32]](repeating: [Int32](repeating: 0, count: m + 1), count: n + 1)
    for i in stride(from: n - 1, through: 0, by: -1) {
        for j in stride(from: m - 1, through: 0, by: -1) {
            dp[i][j] = a[lo + i] == b[lo + j] ? dp[i + 1][j + 1] + 1 : max(dp[i + 1][j], dp[i][j + 1])
        }
    }
    var out: [(Range<Int>, Range<Int>)] = []
    var i = 0, j = 0, si = 0, sj = 0
    var open = false
    while i < n || j < m {
        if i < n, j < m, a[lo + i] == b[lo + j] {
            if open {
                out.append(((lo + si)..<(lo + i), (lo + sj)..<(lo + j)))
                open = false
            }
            i += 1
            j += 1
        } else {
            if !open {
                open = true
                si = i
                sj = j
            }
            if j < m, i == n || dp[i][j + 1] >= dp[i + 1][j] { j += 1 } else { i += 1 }
        }
    }
    if open { out.append(((lo + si)..<(lo + n), (lo + sj)..<(lo + m))) }
    return out
}

/// The `.task`/`.onAppear` call whose own closure argument holds `token`, if any: code that runs when the view appears.
/// Only the closure passed to the call counts, not the content closure of the view the modifier is attached to
/// (`HStack { VStack(spacing: 4) {…} }.task {…}`: the spacing is not appear code; slice 9 step 4, #39 Q3).
func innermostAppearCall(_ token: TokenSyntax) -> String? {
    var node: Syntax? = Syntax(token)
    var nearestClosure: ClosureExprSyntax?
    while let n = node {
        if let closure = n.as(ClosureExprSyntax.self) { nearestClosure = closure }
        if let closure = nearestClosure, let call = n.as(FunctionCallExprSyntax.self), isOwnClosure(closure, of: call) {
            let name = call.calledExpression.as(MemberAccessExprSyntax.self)?.declName.baseName.text
                ?? call.calledExpression.as(DeclReferenceExprSyntax.self)?.baseName.text ?? ""
            if appearCalls.contains(name) { return name }
        }
        node = n.parent
    }
    return nil
}

/// `closure` is one of `call`'s own arguments (trailing or labelled), not part of what it is called on.
private func isOwnClosure(_ closure: ClosureExprSyntax, of call: FunctionCallExprSyntax) -> Bool {
    let id = closure.id
    return call.trailingClosure?.id == id
        || call.additionalTrailingClosures.contains { $0.closure.id == id }
        || call.arguments.contains { $0.expression.id == id }
}

// MARK: The classifier

public final class RouteClassifier {
    let real: URL
    let options: GenOptions
    let runtimeModule: String?
    let liveModules: Set<String>
    /// The override route (step 15). Off: a change inside an override site routes as a reload.
    public var overrideOn: Bool
    /// Types whose static members are tokens (`Space`, `Radius`, …): the override's leaves.
    public var tokenTypes: Set<String>

    private var texts: [String: String] = [:]
    private var stamps: [String: Date] = [:]
    private var files: [String] = []
    private var refreshedAt = Date.distantPast

    public init(real: String, state: GenState, overrideOn: Bool? = nil, tokenTypes: Set<String>? = nil) {
        self.real = URL(fileURLWithPath: real)
        options = state.options
        runtimeModule = state.runtime?.module
        liveModules = Set(state.liveModules ?? [])
        self.overrideOn = overrideOn ?? state.options.liveOverride
        self.tokenTypes = tokenTypes ?? state.tokenTypes
    }

    func isSwiftSource(_ rel: String) -> Bool { rel.hasSuffix(".swift") && options.isSource(rel) }

    /// The real tree's Swift texts, re-read only where the modification date moved (cached: the cold pass costs ~2 s).
    public func warm() { refresh(force: true) }

    func refresh(force: Bool = false) {
        if !force, Date().timeIntervalSince(refreshedAt) < 0.05 { return }
        if files.isEmpty || force {
            files = ((try? CopyPass(real: real.path, copy: "/dev/null", state: "/dev/null").gitFiles()) ?? []).filter(isSwiftSource)
        }
        for rel in files {
            let url = real.appendingPathComponent(rel)
            guard let stamp = (try? FileManager.default.attributesOfItem(atPath: url.path))?[.modificationDate] as? Date else {
                texts[rel] = nil
                continue
            }
            if stamps[rel] != stamp {
                stamps[rel] = stamp
                texts[rel] = (try? String(contentsOf: url, encoding: .utf8)) ?? ""
            }
        }
        refreshedAt = Date()
    }

    func module(of rel: String) -> String { options.module(of: rel) }

    /// Does the copy route this file's sites through `__v`? The same rule as the generator: a tagged file in a module that
    /// can see the runtime module.
    func liveVisible(rel: String, source: String) -> Bool {
        options.isTagged(rel) && liveModules.contains(module(of: rel)) && !rel.contains("/LiveEditRuntime/")
    }

    final class Facts {
        let tree: SourceFileSyntax
        let source: String
        let decls: [String: Decl]
        let sites: [LiveSite]
        let converter: SourceLocationConverter
        init(rel: String, source: String, sites: (SourceFileSyntax) -> [LiveSite]) {
            self.source = source
            tree = Parser.parse(source: source)
            decls = DeclIndex(tree, rel: rel).decls
            self.sites = sites(tree)
            converter = SourceLocationConverter(fileName: rel, tree: tree)
        }
        /// The innermost site that holds the whole change.
        func site(containing tokens: ArraySlice<TokenSyntax>) -> LiveSite? {
            guard let first = tokens.first, let last = tokens.last else { return nil }
            let s = first.positionAfterSkippingLeadingTrivia.utf8Offset, e = last.endPositionBeforeTrailingTrivia.utf8Offset
            return sites.filter { $0.start <= s && e <= $0.end }.min { ($0.end - $0.start) < ($1.end - $1.start) }
        }
        func site(at offset: Int) -> LiveSite? {
            sites.filter { $0.start <= offset && offset < $0.end }.min { ($0.end - $0.start) < ($1.end - $1.start) }
        }
        func text(of site: LiveSite) -> String { String(decoding: Array(source.utf8)[site.start..<site.end], as: UTF8.self) }
    }

    func facts(_ rel: String, _ source: String) -> Facts {
        Facts(rel: rel, source: source) { tree in
            self.overrideOn && self.liveVisible(rel: rel, source: source)
                ? liveSites(tree: tree, rel: rel, module: self.module(of: rel), tokenTypes: self.tokenTypes) : []
        }
    }

    /// A routed static is an override only when its value is one leaf (a number or a token).
    func staticValueIsLeaf(_ text: String) -> Bool {
        let expr = Parser.parse(source: "let _x = \(text)").statements.first?.item.as(VariableDeclSyntax.self)?.bindings.first?
            .initializer?.value
        return expr.map { isLiveLeaf($0, tokenTypes) } ?? false
    }

    /// Another file that mentions `name` (as `.name`, or alone for a type or top-level name). Text search: cheap, and errs
    /// toward rebuild.
    func mentions(_ name: String, member: Bool, except rel: String, turn: [String: String]) -> String? {
        refresh()
        let escaped = NSRegularExpression.escapedPattern(for: name)
        let pattern = member ? "\\.\(escaped)(?![A-Za-z0-9_])" : "(?:^|[^A-Za-z0-9_.])\(escaped)(?![A-Za-z0-9_])"
        guard name.count > 1, let regex = try? Regex(pattern) else { return nil }
        var all = texts
        for (k, v) in turn { all[k] = v }
        for (path, text) in all.sorted(by: { $0.key < $1.key }) where path != rel && text.contains(name) {
            if text.contains(regex) { return path }
        }
        return nil
    }

    /// Files with a `static let` that is not routed (so it is stored) and whose value mentions `Owner.name`.
    func capturers(of qualified: String, except rel: String, turn: [String: String]) -> [String] {
        refresh()
        var all = texts
        for (k, v) in turn { all[k] = v }
        var out: [String] = []
        for (path, text) in all.sorted(by: { $0.key < $1.key }) where path != rel && text.contains(qualified) {
            let f = facts(path, text)
            let routed = Set(f.sites.filter(\.isStatic).map(\.start))
            final class Finder: SyntaxVisitor {
                var hit = false
                let qualified: String
                let routed: Set<Int>
                init(_ q: String, _ r: Set<Int>) {
                    qualified = q
                    routed = r
                    super.init(viewMode: .sourceAccurate)
                }
                override func visit(_ n: VariableDeclSyntax) -> SyntaxVisitorContinueKind {
                    guard n.modifiers.contains(where: { $0.name.tokenKind == .keyword(.static) }),
                        n.bindingSpecifier.tokenKind == .keyword(.let)
                    else { return .skipChildren }
                    for b in n.bindings {
                        if let v = b.initializer?.value, !routed.contains(v.positionAfterSkippingLeadingTrivia.utf8Offset),
                            v.trimmedDescription.contains(qualified)
                        {
                            hit = true
                        }
                    }
                    return .skipChildren
                }
            }
            let finder = Finder(qualified, routed)
            finder.walk(f.tree)
            if finder.hit { out.append(path) }
        }
        return out
    }

    func classifyFile(_ f: RouteRequest.File, turn: [String: String]) -> FileAnswer {
        var answer = FileAnswer(rel: f.rel, route: .override, findings: [], liveKeys: [], alsoReload: [])
        func note(_ route: Route, _ reason: String, _ line: Int? = nil) {
            answer.findings.append(Finding(route: route, reason: reason, line: line))
            answer.route = max(answer.route, route)
        }
        func base(_ path: String) -> String { (path as NSString).lastPathComponent }
        guard f.rel.hasSuffix(".swift") else {
            note(.reload, "not Swift source")
            return answer
        }
        guard let oldText = f.old else {
            note(.rebuild, "\(base(f.rel)) is a new file: the running build has no compile command for it")
            return answer
        }
        guard let newText = f.new else {
            note(.rebuild, "\(base(f.rel)) was deleted: its code stays in the running app until a rebuild")
            return answer
        }
        let old = facts(f.rel, oldText), new = facts(f.rel, newText)
        if new.tree.hasError {
            note(.reload, "doesn't parse: the reload fails and shows the error")
            return answer
        }
        let oldTokens = old.tree.tokens(viewMode: .sourceAccurate).map(\.text)
        let newTokens = new.tree.tokens(viewMode: .sourceAccurate).map(\.text)
        if oldTokens == newTokens {
            note(.reload, "comments or layout only")
            return answer
        }

        let added = Set(new.decls.keys).subtracting(old.decls.keys), removed = Set(old.decls.keys).subtracting(new.decls.keys)
        for key in added.union(removed).sorted() {
            let d = new.decls[key] ?? old.decls[key]!
            let verb = added.contains(key) ? "added" : "removed"
            switch d.kind {
            case "var" where d.stored:
                note(.rebuild, "stored property `\(d.name)` \(verb): views in the running app have the old layout", d.line)
            case "case":
                note(.rebuild, "enum case `\(d.name)` \(verb): the running app's switches know the old cases", d.line)
            case "conformance":
                note(.rebuild, "a conformance \(verb) on `\(d.name)`: other files look it up in the running app's tables", d.line)
            default:
                if verb == "removed" {
                    note(.reload, "`\(d.name)` removed", d.line)
                } else if d.isPrivate {
                    note(.reload, "new private `\(d.name)`, used only in this file", d.line)
                } else if let other = mentions(
                    d.kind == "init" ? owner(key) : d.name,
                    member: key.contains(".") && !["type", "typealias", "init"].contains(d.kind), except: f.rel, turn: turn)
                {
                    note(.rebuild, "new `\(d.name)` is used from \(base(other)): a reloaded file can't see another file's new symbols", d.line)
                } else {
                    note(.reload, "new `\(d.name)`, used only in this file", d.line)
                }
            }
        }

        for key in Set(old.decls.keys).intersection(new.decls.keys).sorted() {
            let o = old.decls[key]!, n = new.decls[key]!
            if o.signature != n.signature {
                if n.stored || o.stored {
                    note(.rebuild, "stored property `\(n.name)` changed its type or wrapper: the running app has the old layout", n.line)
                } else if n.kind == "type" && o.inheritance != n.inheritance {
                    note(.rebuild, "`\(n.name)` changed what it conforms to", n.line)
                } else if n.isPrivate && o.isPrivate {
                    note(.reload, "private `\(n.name)` changed its signature, used only in this file", n.line)
                } else if let other = mentions(
                    n.kind == "init" ? owner(key) : n.name, member: key.contains(".") && !["type", "init"].contains(n.kind),
                    except: f.rel, turn: turn)
                {
                    note(.rebuild, "`\(n.name)` changed its signature and \(base(other)) calls it", n.line)
                } else {
                    note(.reload, "`\(n.name)` changed its signature, used only in this file", n.line)
                }
                continue
            }
            let ob = o.body.map(\.text), nb = n.body.map(\.text)
            if ob == nb { continue }
            if n.stored && n.stateWrapped {
                note(.reset, "@State `\(n.name)`'s first value: the running view keeps the value it has", n.line)
                continue
            }
            if n.launchTime {
                note(.rebuild, "`\(n.name)` runs once at launch", n.line)
                continue
            }
            if n.classInit {
                note(.rebuild, "a class's init: objects that already exist keep what it made", n.line)
                continue
            }
            for (oh, nh) in tokenHunks(ob, nb) {
                let oldSlice = o.body[oh], newSlice = n.body[nh]
                let lineNo = (newSlice.first ?? n.body[max(0, min(nh.lowerBound, n.body.count - 1))])
                    .startLocation(converter: new.converter).line
                if let call = newSlice.first.flatMap(innermostAppearCall) ?? oldSlice.first.flatMap(innermostAppearCall) {
                    note(.reset, "`.\(call)` code: it ran when the view appeared and won't run again on its own", lineNo)
                    continue
                }
                let anchorNew = newSlice.first?.positionAfterSkippingLeadingTrivia.utf8Offset
                    ?? (nh.lowerBound < n.body.count ? n.body[nh.lowerBound].positionAfterSkippingLeadingTrivia.utf8Offset : -1)
                let anchorOld = oldSlice.first?.positionAfterSkippingLeadingTrivia.utf8Offset
                    ?? (oh.lowerBound < o.body.count ? o.body[oh.lowerBound].positionAfterSkippingLeadingTrivia.utf8Offset : -1)
                let newSite = newSlice.isEmpty ? new.site(at: anchorNew) : new.site(containing: newSlice)
                let oldSite = oldSlice.isEmpty ? old.site(at: anchorOld) : old.site(containing: oldSlice)
                if let ns = newSite, let os = oldSite, ns.isStatic == os.isStatic,
                    !ns.isStatic || (staticValueIsLeaf(new.text(of: ns)) && staticValueIsLeaf(old.text(of: os)))
                {
                    note(.override, ns.isStatic ? "a constant's value" : "a number or token in a layout argument", lineNo)
                    answer.liveKeys.append(ns.key)
                    answer.liveValues[ns.key] = new.text(of: ns)
                    continue
                }
                if n.isStatic, n.kind == "var" {
                    note(.reload, "static `\(n.name)`'s value", lineNo)
                    continue
                }
                note(.reload, n.kind == "func" || n.kind == "var" ? "code in `\(n.name)`" : "`\(n.name)` changed", lineNo)
            }
            // A stored static elsewhere that read this one at first use keeps the old value until its own file reloads.
            if n.isStatic, n.kind == "var", let owner = key.split(separator: ".").dropLast().last.map(String.init) {
                for path in capturers(of: "\(owner).\(n.name)", except: f.rel, turn: turn) where !answer.alsoReload.contains(path) {
                    answer.alsoReload.append(path)
                    note(.reload, "\(base(path)) holds a stored static that captured `\(owner).\(n.name)`: it reloads too", n.line)
                }
            }
        }
        if answer.findings.isEmpty { note(.reload, "changed outside any declaration the classifier reads") }
        return answer
    }

    func owner(_ key: String) -> String { key.split(separator: ".").dropLast().last.map(String.init) ?? key }

    func rank(_ reason: String) -> Int {
        let words = ["stored property", "@State", ".onAppear", ".task", "enum case", "new file", "deleted", "conformance",
                     "signature", "is used from"]
        for (i, word) in words.enumerated() where reason.contains(word) { return i }
        return 99
    }

    public func classify(_ request: RouteRequest) -> TurnAnswer {
        let t = Date()
        var turn: [String: String] = [:]
        for f in request.files { if let new = f.new { turn[f.rel] = new } }
        var files = request.files.map { classifyFile($0, turn: turn) }
        let named = Set(files.map(\.rel))
        for extra in Set(files.flatMap(\.alsoReload)).subtracting(named).sorted() {
            files.append(FileAnswer(rel: extra, route: .reload, findings: [
                Finding(route: .reload, reason: "reloaded so its stored static reads the new value", line: nil)
            ], liveKeys: [], alsoReload: []))
        }
        let worst = files.map(\.route).max() ?? .reload
        let ranked = files.flatMap(\.findings).filter { $0.route == worst }.sorted { rank($0.reason) < rank($1.reason) }
        return TurnAnswer(route: worst, reason: ranked.first?.reason ?? "", files: files, ms: Date().timeIntervalSince(t) * 1000)
    }
}
