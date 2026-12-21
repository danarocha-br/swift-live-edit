// Plan 10 step 9: where the code says the app keeps its data, for `onboard`'s proposal. Only what the code says: a place
// that can't be worked out from the code alone is `unread`, with its line, and never guessed.
//
// The default places, seen in a scratch run on a private home folder (18 Dec 2026): a SwiftData configuration with no name
// and no URL is `Application Support/default.store`, one with a name is `Application Support/<name>.store`, and
// `NSPersistentContainer(name:)` is `Application Support/<app's name>/<name>.sqlite`. The helper turns `how` into those.
import Foundation
import SwiftOperators
import SwiftSyntax

/// One place the code opens a database.
public struct StoreUse: Encodable, Sendable, Equatable {
    public enum Kind: String, Encodable, Sendable { case swiftData, coreData, sqlite }
    public enum How: String, Encodable, Sendable {
        /// SwiftData with no name and no URL: the app's default store.
        case standard
        /// A name and no URL: that name's default store.
        case named
        /// A URL written out from a standard folder.
        case written
        /// The code gives a place, and it can't be worked out from the code.
        case unread
    }

    public var kind: Kind
    public var how: How
    public var file: String
    public var line: Int
    public var name: String?
    /// For `written`: `applicationSupport`, `documents`, `caches`, `home`, `temporary`, `machine` (a folder outside every
    /// user's home) or `absolute`.
    public var base: String?
    /// For `written`: the names under `base`. `{bundle}` stands for the app's bundle id.
    public var path: [String]?
    /// The place is one a redirect entry moves, so the run doesn't open it. Not reported.
    public var redirected = false

    enum CodingKeys: String, CodingKey { case kind, how, file, line, name, base, path }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(kind, forKey: .kind)
        try c.encode(how, forKey: .how)
        try c.encode(file, forKey: .file)
        try c.encode(line, forKey: .line)
        try c.encode(name, forKey: .name)
        try c.encode(base, forKey: .base)
        try c.encode(path, forKey: .path)
    }
}

/// What the redirect entries move in one file, by the line (from 1) each is anchored on.
public struct Redirected: Sendable {
    /// `dataRedirectInit`: the value assigned on the line, which the template puts its own in front of.
    var values: Set<Int> = []
    /// `dataRedirect`: the getter that opens on the line, which the template moves for the one case named.
    var getters: [Int: String] = [:]
}

/// A line of the code that matters to the summary: what it uses, and where.
public struct CodeUse: Encodable, Sendable, Equatable {
    public var file: String
    public var line: Int
    public var what: String
}

public struct DataUses: Sendable, Equatable {
    public var stores: [StoreUse] = []
    /// Code that keeps a bookmark or a file path: the copy of the data still points at the real files there.
    public var fileRefs: [CodeUse] = []
    /// Code that names a folder of its own, or writes a file, one line per file.
    public var diskUses: [CodeUse] = []
    /// The modules the code imports, each once per file: a library the helper doesn't know may keep the app's data.
    public var imports: [CodeUse] = []

    public static func read(
        _ files: [(rel: String, tree: SourceFileSyntax)], redirected: [String: Redirected] = [:]
    ) -> DataUses {
        var out = DataUses()
        for file in files {
            // Folded, so `=`, `??` and `+` are read as operators. The text, and so every position, is unchanged.
            let folded = OperatorTable.standardOperators.foldAll(file.tree) { _ in }
            let finder = StoreFinder(tree: folded, rel: file.rel, redirected: redirected[file.rel] ?? Redirected())
            finder.walk(folded)
            finder.finish()
            out.imports += finder.importUses
            out.stores += finder.stores
            out.fileRefs += finder.fileRefs
            out.diskUses += finder.diskUses
        }
        return out
    }
}

private let fileRefNames: Set<String> = ["NSOpenPanel", "fileImporter", "bookmarkData", "resolvingBookmarkData"]
// A folder of its own, or anything that writes a file.
private let diskNames: Set<String> = [
    "applicationSupportDirectory", "documentsDirectory", "documentDirectory", "NSDocumentDirectory", "homeDirectory",
    "homeDirectoryForCurrentUser", "NSHomeDirectory", "NSApplicationSupportDirectory", "expandingTildeInPath",
    "FileManager", "NSKeyedArchiver", "OutputStream", "fopen", "forWritingTo", "forWritingAtPath", "forUpdatingAtPath",
]

/// Methods that change a URL or a path in place.
private let mutators: Set<String> = [
    "append", "appendPathComponent", "appendPathExtension", "deleteLastPathComponent", "deletePathExtension",
    "standardize", "resolveSymlinksInPath",
]

private final class StoreFinder: SyntaxVisitor {
    let rel: String
    let converter: SourceLocationConverter
    let evaluator: PathEvaluator
    var imports: Set<String> = []
    var stores: [StoreUse] = []
    var fileRefs: [CodeUse] = []
    var diskUses: [CodeUse] = []
    var importUses: [CodeUse] = []
    private let mentionsStores: Bool
    /// Core Data: the file gives its container a place of its own, or adds a second store beside it.
    private var overridesPlace = false
    private var addsStores = false
    /// Core Data: where each named container is made, and the `….url = /dev/null` lines that may replace its place.
    private var namedAt: [Int: Syntax] = [:]
    private var nullURLs: [InfixOperatorExprSyntax] = []
    /// Containers the file makes or declares, and whether it opens a store with `addPersistentStore`.
    private var containers = 0
    private var opensStoresByHand = false
    private let root: Syntax

    init(tree: Syntax, rel: String, redirected: Redirected) {
        let text = tree.description
        mentionsStores = text.contains("persistentStoreDescriptions") || text.contains("NSPersistentContainer")
            || text.contains("NSPersistentCloudKitContainer")
        self.rel = rel
        root = tree
        converter = SourceLocationConverter(fileName: rel, tree: tree)
        evaluator = PathEvaluator(tree: tree, redirected: redirected, converter: converter)
        super.init(viewMode: .sourceAccurate)
    }

    private func line(_ node: some SyntaxProtocol) -> Int { converter.location(for: node.positionAfterSkippingLeadingTrivia).line }

    private func add(
        _ kind: StoreUse.Kind, _ how: StoreUse.How, _ node: some SyntaxProtocol, name: String? = nil, base: String? = nil,
        path: [String]? = nil
    ) {
        stores.append(StoreUse(kind: kind, how: how, file: rel, line: line(node), name: name, base: base, path: path))
    }

    /// A URL given to the file's one named Core Data container replaces that name's default place, and so does
    /// `/dev/null` when it's that container's for certain (`discards`).
    func finish() {
        let named = stores.indices.filter { stores[$0].kind == .coreData && stores[$0].how == .named }
        guard !addsStores, named.count == 1 else { return }
        if overridesPlace || discards(named[0]) { stores.remove(at: named[0]) }
    }

    /// Whether the container at `index` has its one store's URL set to `/dev/null` for certain, so it writes no file. All
    /// of: it's the file's only container, and nothing in the file calls `addPersistentStore`; the line names it as it was
    /// kept (`<name>.persistentStoreDescriptions….url`, `self.` as written); the line comes after it, in the same body,
    /// outside any branch, loop or `#if`; and between them there's no call (a load included), no `return`, `guard`,
    /// `throw`, `break` or `continue`, and nothing that binds or sets the name again. Anything less, such as Xcode's
    /// `if inMemory { … }`, keeps the default place: the real store opens whenever the line doesn't run first.
    private func discards(_ index: Int) -> Bool {
        guard containers == 1, !opensStoresByHand, let made = namedAt[index], let name = boundName(made),
            let scope = body(of: made, allowingBranches: true)
        else { return false }
        return nullURLs.contains { line in
            guard line.position >= made.endPosition, body(of: Syntax(line), allowingBranches: false)?.id == scope.id,
                let target = line.leftOperand.as(MemberAccessExprSyntax.self)?.base?.trimmedDescription,
                target.hasPrefix("\(name).persistentStoreDescriptions")
            else { return false }
            return !Between(name: name, from: made.endPosition, to: line.position).found(in: scope)
        }
    }

    /// What may stop a `/dev/null` line from running first, or point the name elsewhere, between two places of a body.
    private final class Between: SyntaxVisitor {
        let name: String
        let from: AbsolutePosition
        let to: AbsolutePosition
        var hit = false
        init(name: String, from: AbsolutePosition, to: AbsolutePosition) {
            (self.name, self.from, self.to) = (name, from, to)
            super.init(viewMode: .sourceAccurate)
        }
        func found(in scope: Syntax) -> Bool {
            walk(scope)
            return hit
        }
        private func inside(_ node: some SyntaxProtocol) -> Bool { node.position >= from && node.endPosition <= to }
        override func visit(_ node: FunctionCallExprSyntax) -> SyntaxVisitorContinueKind {
            if inside(node) { hit = true }
            return .visitChildren
        }
        override func visit(_ node: PatternBindingSyntax) -> SyntaxVisitorContinueKind {
            if inside(node), node.pattern.tokens(viewMode: .sourceAccurate).contains(where: { $0.text == name }) { hit = true }
            return .visitChildren
        }
        override func visit(_ node: InfixOperatorExprSyntax) -> SyntaxVisitorContinueKind {
            if inside(node), node.operator.is(AssignmentExprSyntax.self), node.leftOperand.trimmedDescription == name {
                hit = true
            }
            return .visitChildren
        }
        override func visit(_ token: TokenSyntax) -> SyntaxVisitorContinueKind {
            let exits: [Keyword] = [.return, .guard, .throw, .break, .continue]
            if inside(token), case .keyword(let word) = token.tokenKind, exits.contains(word) { hit = true }
            return .visitChildren
        }
    }

    /// The name a container is kept under, as written: `let c = NSPersistentContainer(…)`, `container = …`,
    /// `self.container = …`.
    private func boundName(_ call: Syntax) -> String? {
        if let binding = call.parent?.as(InitializerClauseSyntax.self)?.parent?.as(PatternBindingSyntax.self) {
            return binding.pattern.as(IdentifierPatternSyntax.self)?.identifier.text
        }
        if let assignment = call.parent?.as(InfixOperatorExprSyntax.self), assignment.operator.is(AssignmentExprSyntax.self),
            assignment.rightOperand.id == call.id
        {
            return assignment.leftOperand.trimmedDescription
        }
        return nil
    }

    /// The body `node` runs in: a function's, an initializer's, an accessor's or a closure's. Without `allowingBranches`,
    /// nil when `node` sits in a branch, a loop or an `#if` of it, which may not run.
    private func body(of node: Syntax, allowingBranches: Bool) -> Syntax? {
        var current = node
        while let parent = current.parent {
            if parent.is(FunctionDeclSyntax.self) || parent.is(InitializerDeclSyntax.self) || parent.is(AccessorDeclSyntax.self)
                || parent.is(AccessorBlockSyntax.self) || parent.is(ClosureExprSyntax.self)
                || parent.is(DeinitializerDeclSyntax.self)
            {
                return parent
            }
            if !allowingBranches,
                parent.is(IfExprSyntax.self) || parent.is(GuardStmtSyntax.self) || parent.is(SwitchExprSyntax.self)
                    || parent.is(TernaryExprSyntax.self) || parent.is(ForStmtSyntax.self) || parent.is(WhileStmtSyntax.self)
                    || parent.is(RepeatStmtSyntax.self) || parent.is(DoStmtSyntax.self) || parent.is(DeferStmtSyntax.self)
                    || parent.is(IfConfigClauseSyntax.self)
            {
                return nil
            }
            current = parent
        }
        return nil
    }

    // MARK: Flags no other file can change

    /// Whether `expression` is `true` for certain. Only what no other file can change
    /// counts: the literal; a `let` earlier in an enclosing body, with nothing between that may bind the name again; the
    /// enclosing type's own stored `let`, its only member by that name; and, from code outside any type, `Type.name` for a
    /// type declared once in this file, at its top level, with one stored `static let` by that name. Anything else may be
    /// false (a getter a subclass or a conformance may replace, a `var`, a parameter, a name a type may inherit or an
    /// extension elsewhere may add, a nested type by the same name), and then the store counts.
    private func isTrue(_ expression: ExprSyntax?, _ depth: Int = 0) -> Bool {
        guard let expression, depth < 8 else { return false }
        if let literal = expression.as(BooleanLiteralExprSyntax.self) { return literal.literal.tokenKind == .keyword(.true) }
        if let parens = expression.as(TupleExprSyntax.self), parens.elements.count == 1, parens.elements.first?.label == nil {
            return isTrue(parens.elements.first?.expression, depth + 1)
        }
        if let reference = expression.as(DeclReferenceExprSyntax.self), reference.argumentNames == nil {
            return isTrue(constant(reference.baseName.text, at: Syntax(reference)), depth + 1)
        }
        guard let member = expression.as(MemberAccessExprSyntax.self), member.declName.argumentNames == nil,
            let base = member.base?.trimmedDescription
        else { return false }
        let name = member.declName.baseName.text
        if base == "self" || base == "Self" {
            return isTrue(ownMembers(of: Syntax(member)).flatMap { storedLet(name, in: $0, isStatic: base == "Self") },
                          depth + 1)
        }
        guard ownMembers(of: Syntax(member)) == nil, let type = onlyTopLevelType(base) else { return false }
        return isTrue(storedLet(name, in: type, isStatic: true), depth + 1)
    }

    /// The value of the `let` that `name` means at `node`, when that's certain.
    private func constant(_ name: String, at node: Syntax) -> ExprSyntax? {
        var current = node
        while let parent = current.parent {
            if let list = parent.as(CodeBlockItemListSyntax.self) {
                for item in list.reversed() where item.position < current.position {
                    if let variable = item.item.as(VariableDeclSyntax.self) {
                        let bound = Array(variable.bindings).filter { binds($0.pattern, name) }
                        guard !bound.isEmpty else { continue }
                        guard variable.bindingSpecifier.tokenKind == .keyword(.let), bound.count == 1,
                            bound[0].pattern.as(IdentifierPatternSyntax.self)?.identifier.text == name,
                            bound[0].accessorBlock == nil
                        else { return nil }
                        return bound[0].initializer?.value
                    }
                    // `guard let`, a local function or type, or an `#if` that may declare it
                    if item.item.is(GuardStmtSyntax.self) || item.item.is(DeclSyntax.self), binds(item, name) { return nil }
                }
            }
            if let members = parent.as(MemberBlockSyntax.self) {
                return storedLet(name, in: members, isStatic: nil)  // the type's own, or one it may inherit: not certain
            }
            if !parent.is(CodeBlockItemListSyntax.self), mayBind(parent), binds(parent, name, except: current) {
                return nil  // a parameter, a capture, `if let`, `while let`, a loop's or a case's name
            }
            current = parent
        }
        return nil
    }

    /// A construct whose own part (not the body it holds) can bind a name.
    private func mayBind(_ node: Syntax) -> Bool {
        node.is(ClosureExprSyntax.self) || node.is(FunctionDeclSyntax.self) || node.is(InitializerDeclSyntax.self)
            || node.is(SubscriptDeclSyntax.self) || node.is(AccessorDeclSyntax.self) || node.is(ForStmtSyntax.self)
            || node.is(WhileStmtSyntax.self) || node.is(IfExprSyntax.self) || node.is(GuardStmtSyntax.self)
            || node.is(SwitchCaseSyntax.self) || node.is(CatchClauseSyntax.self) || node.is(RepeatStmtSyntax.self)
    }

    /// `name` among `node`'s identifiers, outside `except`: anything that may bind it, read with care to fail closed.
    private func binds(_ node: some SyntaxProtocol, _ name: String, except: Syntax? = nil) -> Bool {
        node.tokens(viewMode: .sourceAccurate).contains { token in
            guard token.text == name else { return false }
            if let except, token.position >= except.position, token.endPosition <= except.endPosition { return false }
            return true
        }
    }

    /// The member block of the type `node` is in: its own members, nothing it inherits.
    private func ownMembers(of node: Syntax) -> MemberBlockSyntax? {
        var current = node
        while let parent = current.parent {
            if let members = parent.as(MemberBlockSyntax.self) { return members }
            current = parent
        }
        return nil
    }

    /// The value of the one stored `let` named `name` among `members`, when nothing else there has that name.
    private func storedLet(_ name: String, in members: MemberBlockSyntax, isStatic: Bool?) -> ExprSyntax? {
        var found: [(VariableDeclSyntax, PatternBindingSyntax)] = []
        for item in members.members {
            if let variable = item.decl.as(VariableDeclSyntax.self) {
                found += Array(variable.bindings).filter { binds($0.pattern, name) }.map { (variable, $0) }
            } else if declaredName(item.decl) == name || (item.decl.is(IfConfigDeclSyntax.self) && binds(item.decl, name)) {
                return nil  // a method, a case or a nested type by that name, or one only some builds declare
            }
        }
        guard found.count == 1, let (variable, binding) = found.first, variable.bindingSpecifier.tokenKind == .keyword(.let),
            binding.pattern.as(IdentifierPatternSyntax.self)?.identifier.text == name, binding.accessorBlock == nil
        else { return nil }
        let isStaticMember = variable.modifiers.contains { ["static", "class"].contains($0.name.text) }
        if let isStatic, isStatic != isStaticMember { return nil }
        return binding.initializer?.value
    }

    private func declaredName(_ decl: DeclSyntax) -> String? {
        if let function = decl.as(FunctionDeclSyntax.self) { return function.name.text }
        if let cases = decl.as(EnumCaseDeclSyntax.self) { return cases.elements.first?.name.text }
        if let type = decl.asProtocol(NamedDeclSyntax.self) { return type.name.text }
        return nil
    }

    /// The members of the type `name` names, when this file declares it once, at its top level, and nothing else in the
    /// file is called that (a nested type, a value or a parameter by the same name could be the one meant).
    private func onlyTopLevelType(_ name: String) -> MemberBlockSyntax? {
        let found = Declarations(name: name)
        found.walk(root)
        guard found.others == 0, found.types.count == 1, let type = found.types.first,
            type.parent?.parent?.parent?.is(SourceFileSyntax.self) == true
        else { return nil }
        return type.as(StructDeclSyntax.self)?.memberBlock ?? type.as(EnumDeclSyntax.self)?.memberBlock
            ?? type.as(ClassDeclSyntax.self)?.memberBlock ?? type.as(ActorDeclSyntax.self)?.memberBlock
    }

    /// Everything a file declares by one name: its types, and any other declaration (a value, a parameter, an alias).
    private final class Declarations: SyntaxVisitor {
        let name: String
        var types: [Syntax] = []
        var others = 0
        init(name: String) {
            self.name = name
            super.init(viewMode: .sourceAccurate)
        }
        private func type(_ node: some SyntaxProtocol, _ named: TokenSyntax) -> SyntaxVisitorContinueKind {
            if named.text == name { types.append(Syntax(node)) }
            return .visitChildren
        }
        private func other(_ named: TokenSyntax?...) -> SyntaxVisitorContinueKind {
            if named.contains(where: { $0?.text == name }) { others += 1 }
            return .visitChildren
        }
        override func visit(_ node: StructDeclSyntax) -> SyntaxVisitorContinueKind { type(node, node.name) }
        override func visit(_ node: EnumDeclSyntax) -> SyntaxVisitorContinueKind { type(node, node.name) }
        override func visit(_ node: ClassDeclSyntax) -> SyntaxVisitorContinueKind { type(node, node.name) }
        override func visit(_ node: ActorDeclSyntax) -> SyntaxVisitorContinueKind { type(node, node.name) }
        override func visit(_ node: ProtocolDeclSyntax) -> SyntaxVisitorContinueKind { other(node.name) }
        override func visit(_ node: TypeAliasDeclSyntax) -> SyntaxVisitorContinueKind { other(node.name) }
        override func visit(_ node: AssociatedTypeDeclSyntax) -> SyntaxVisitorContinueKind { other(node.name) }
        override func visit(_ node: GenericParameterSyntax) -> SyntaxVisitorContinueKind { other(node.name) }
        override func visit(_ node: IdentifierPatternSyntax) -> SyntaxVisitorContinueKind { other(node.identifier) }
        override func visit(_ node: FunctionParameterSyntax) -> SyntaxVisitorContinueKind {
            other(node.firstName, node.secondName)
        }
        override func visit(_ node: ClosureParameterSyntax) -> SyntaxVisitorContinueKind {
            other(node.firstName, node.secondName)
        }
        override func visit(_ node: ClosureShorthandParameterSyntax) -> SyntaxVisitorContinueKind { other(node.name) }
        override func visit(_ node: EnumCaseElementSyntax) -> SyntaxVisitorContinueKind { other(node.name) }
        override func visit(_ node: FunctionDeclSyntax) -> SyntaxVisitorContinueKind { other(node.name) }
    }

    /// `/dev/null`, as a URL or a path: a store there writes no file.
    private func isNull(_ expression: ExprSyntax) -> Bool {
        switch evaluator.value(expression) {
        case .url(let base, let parts): return base == "absolute" && parts == ["dev", "null"]
        case .string(let text): return text == "/dev/null"
        case nil: return false
        }
    }

    /// The database at `expression` (a URL or a path). Nothing for one that stays in memory.
    private func addPlace(_ kind: StoreUse.Kind, _ expression: ExprSyntax, _ node: some SyntaxProtocol) {
        evaluator.throughRedirect = false
        let found = stores.count
        defer { if evaluator.throughRedirect, stores.count > found { stores[found].redirected = true } }
        switch evaluator.value(expression) {
        case .url(let base, let parts):
            if base == "absolute", parts == ["dev", "null"] { return }
            add(kind, .written, node, base: base, path: parts)
        case .string(let text):
            if text.isEmpty || text.contains(":memory:") || text == "/dev/null" { return }
            guard text.hasPrefix("/") else { return add(kind, .unread, node) }
            add(kind, .written, node, base: "absolute", path: pathParts(text))
        case nil:
            add(kind, .unread, node)
        }
    }

    // Previews open their own stores, and aren't the app.
    override func visit(_ node: MacroExpansionExprSyntax) -> SyntaxVisitorContinueKind {
        node.macroName.text == "Preview" ? .skipChildren : .visitChildren
    }

    override func visit(_ node: MacroExpansionDeclSyntax) -> SyntaxVisitorContinueKind {
        node.macroName.text == "Preview" ? .skipChildren : .visitChildren
    }

    override func visit(_ node: StructDeclSyntax) -> SyntaxVisitorContinueKind {
        inherits(node.inheritanceClause, "PreviewProvider") ? .skipChildren : .visitChildren
    }

    override func visit(_ node: ClassDeclSyntax) -> SyntaxVisitorContinueKind {
        // A container of the app's own can choose its folder in an override.
        if inherits(node.inheritanceClause, "NSPersistentContainer")
            || inherits(node.inheritanceClause, "NSPersistentCloudKitContainer")
        {
            add(.coreData, .unread, node.name)
            containers += 1
        }
        return .visitChildren
    }

    private func inherits(_ clause: InheritanceClauseSyntax?, _ name: String) -> Bool {
        clause?.inheritedTypes.contains { lastName($0.type) == name } ?? false
    }

    override func visit(_ node: ImportDeclSyntax) -> SyntaxVisitorContinueKind {
        if let first = node.path.first, imports.insert(first.name.text).inserted {
            importUses.append(CodeUse(file: rel, line: line(node), what: first.name.text))
        }
        return .skipChildren
    }

    override func visit(_ token: TokenSyntax) -> SyntaxVisitorContinueKind {
        guard case .identifier(let text) = token.tokenKind else { return .visitChildren }
        if fileRefNames.contains(text) {
            let what = text == "resolvingBookmarkData" ? "bookmarkData" : text
            if !fileRefs.contains(where: { $0.what == what }) {
                fileRefs.append(CodeUse(file: rel, line: line(token), what: what))
            }
        }
        if diskNames.contains(text), diskUses.isEmpty { diskUses.append(CodeUse(file: rel, line: line(token), what: text)) }
        return .visitChildren
    }

    override func visit(_ node: StringSegmentSyntax) -> SyntaxVisitorContinueKind {
        let text = node.content.text
        if diskUses.isEmpty, text.contains("Application Support") || text.hasPrefix("~/") {
            diskUses.append(CodeUse(file: rel, line: line(node), what: text.hasPrefix("~/") ? "~/" : "Application Support"))
        }
        return .visitChildren
    }

    override func visit(_ node: FunctionCallExprSyntax) -> SyntaxVisitorContinueKind {
        let arguments = node.arguments
        func argument(_ label: String) -> ExprSyntax? { arguments.first { $0.label?.text == label }?.expression }
        let unlabeled = arguments.first.flatMap { $0.label == nil ? $0.expression : nil }
        let called = calledType(node)

        if called == "write", ["to", "toFile"].contains(arguments.first?.label?.text ?? ""), diskUses.isEmpty {
            diskUses.append(CodeUse(file: rel, line: line(node), what: "write"))
        }
        if ["append", "insert"].contains(called),
            node.calledExpression.trimmedDescription.contains("persistentStoreDescriptions")
        {
            addsStores = true
        }

        switch called {
        case "ModelContainer":
            guard argument("for") != nil else { break }
            // With configurations, the configurations say where the store is: one that can't be followed to where it's
            // made (a dependency's, a parameter) may be a store of its own.
            var label: String?
            var configurations: [ExprSyntax] = []
            for argument in arguments {  // `configurations: a, b`: the unlabeled ones follow their label
                if let text = argument.label?.text { label = text }
                if label == "configurations" { configurations.append(argument.expression) }
            }
            if configurations.isEmpty {
                add(.swiftData, .standard, node)
            } else if !configurations.allSatisfy({ isConfiguration($0) }) {
                add(.swiftData, .unread, node)
            }
        case "modelContainer":
            if arguments.first?.label?.text == "for", !isTrue(argument("inMemory")) {
                add(.swiftData, .standard, node)
            }
        case "ModelConfiguration":
            if isTrue(argument("isStoredInMemoryOnly")) { break }
            if let url = argument("url") {
                addPlace(.swiftData, url, node)
            } else if let first = unlabeled {
                if case .string(let name) = evaluator.value(first), isPlainName(name) {
                    add(.swiftData, .named, node, name: name)
                } else {
                    add(.swiftData, .unread, node)
                }
            } else {
                add(.swiftData, .standard, node)
            }
        case "NSPersistentContainer", "NSPersistentCloudKitContainer":
            containers += 1
            guard let name = argument("name") else { break }
            if case .string(let name) = evaluator.value(name), isPlainName(name) {
                namedAt[stores.count] = Syntax(node)
                add(.coreData, .named, node, name: name)
            } else {
                add(.coreData, .unread, node)
            }
        case "NSPersistentStoreDescription":
            if let url = argument("url") { override(url, node) }
        case "addPersistentStore":
            opensStoresByHand = true
            if let url = argument("at") { addPlace(.coreData, url, node) }
        case "DatabaseQueue", "DatabasePool":
            if let path = argument("path") { addPlace(.sqlite, path, node) }  // none: an in-memory database
        case "Connection":
            guard imports.contains("SQLite"), let first = unlabeled else { break }
            if let member = first.as(MemberAccessExprSyntax.self), member.base == nil {
                if ["inMemory", "temporary"].contains(member.declName.baseName.text) { break }
            }
            addPlace(.sqlite, first, node)
        case "sqlite3_open", "sqlite3_open_v2":
            if let first = unlabeled { addPlace(.sqlite, first, node) }
        case Self.untyped:
            // `.init(…)` whose type nothing here says: it may be the app's container.
            if imports.contains("SwiftData"), ["for", "url"].contains(arguments.first?.label?.text ?? "") {
                add(.swiftData, .unread, node)
            }
        default:
            break
        }
        return .visitChildren
    }

    /// Whether `expression` is made of `ModelConfiguration`s this walk reads where they're made.
    private func isConfiguration(_ expression: ExprSyntax, _ depth: Int = 0) -> Bool {
        guard depth < 12 else { return false }
        if let tried = expression.as(TryExprSyntax.self) { return isConfiguration(tried.expression, depth + 1) }
        if let array = expression.as(ArrayExprSyntax.self) {
            return array.elements.allSatisfy { isConfiguration($0.expression, depth + 1) }
        }
        if let call = expression.as(FunctionCallExprSyntax.self) { return calledType(call) == "ModelConfiguration" }
        return evaluator.definition(expression).map { isConfiguration($0, depth + 1) } ?? false
    }

    override func visit(_ node: InfixOperatorExprSyntax) -> SyntaxVisitorContinueKind {
        // Only `persistentStoreDescriptions = [one]` replaces the default; `+=` and the rest keep it beside the others.
        if node.leftOperand.trimmedDescription.hasSuffix("persistentStoreDescriptions") {
            let replaces = node.operator.is(AssignmentExprSyntax.self)
                && node.rightOperand.as(ArrayExprSyntax.self)?.elements.count == 1
            let adds = node.operator.as(BinaryOperatorExprSyntax.self)?.operator.text == "+="
            if adds || (node.operator.is(AssignmentExprSyntax.self) && !replaces) { addsStores = true }
        }
        // `container.persistentStoreDescriptions.first!.url = …`, `description.url = …`
        if imports.contains("CoreData"), node.operator.is(AssignmentExprSyntax.self),
            let member = node.leftOperand.as(MemberAccessExprSyntax.self), member.declName.baseName.text == "url",
            let base = member.base?.trimmedDescription.lowercased()
        {
            if base.contains("desc") || base.contains("persistentstore") {
                if isNull(node.rightOperand) { nullURLs.append(node) }
                override(node.rightOperand, node)
            } else if mentionsStores {
                // A store's description by another name, or something else's `url`: asked, not told apart by guessing.
                overridesPlace = true
                add(.coreData, .unread, node)
            }
        }
        return .visitChildren
    }

    private func override(_ url: ExprSyntax, _ node: some SyntaxProtocol) {
        let before = stores.count
        addPlace(.coreData, url, node)
        if stores.count > before { overridesPlace = true }  // `/dev/null`: only `discards` may say it replaces the place
    }

    private static let untyped = ".init"

    /// The type a call makes, or the method it calls: `ModelContainer(…)`, `SwiftData.ModelContainer(…)`,
    /// `ModelConfiguration.init(…)`, `.init(…)` among `configurations:`, `….modelContainer(…)`.
    private func calledType(_ node: FunctionCallExprSyntax) -> String? {
        var callee = node.calledExpression
        if let generic = callee.as(GenericSpecializationExprSyntax.self) { callee = generic.expression }
        if let reference = callee.as(DeclReferenceExprSyntax.self) { return reference.baseName.text }
        guard let member = callee.as(MemberAccessExprSyntax.self) else { return nil }
        let name = member.declName.baseName.text
        guard name == "init" else { return name }
        if let base = member.base { return base.trimmedDescription.split(separator: ".").last.map(String.init) }
        // `.init(…)`: the type is the argument's it stands for, or the one written on what it's assigned to.
        var current = Syntax(node)
        while let parent = current.parent {
            if let labeled = parent.as(LabeledExprSyntax.self), let list = labeled.parent?.as(LabeledExprListSyntax.self) {
                var label: String?
                for argument in list {  // `configurations: a, b`: the unlabeled ones follow their label
                    if let text = argument.label?.text { label = text }
                    if argument.id == labeled.id { break }
                }
                return label == "configurations" ? "ModelConfiguration" : Self.untyped
            }
            if let binding = parent.as(PatternBindingSyntax.self) { return named(binding.typeAnnotation?.type) }
            if let function = parent.as(FunctionDeclSyntax.self) {
                return named(function.signature.returnClause?.type)
            }
            current = parent
        }
        return Self.untyped
    }

    /// `ModelContainer` for `ModelContainer`, `ModelContainer?` or `[ModelContainer]`.
    private func named(_ type: TypeSyntax?) -> String {
        guard let type else { return Self.untyped }
        let text = type.trimmedDescription.trimmingCharacters(in: CharacterSet(charactersIn: "[]?!"))
        return text.split(separator: ".").last.map(String.init) ?? Self.untyped
    }
}

private func pathParts(_ text: String) -> [String] { text.split(separator: "/").map(String.init) }

// MARK: A URL or a path, worked out from the code

private enum PathValue: Equatable {
    case url(base: String, parts: [String])
    case string(String)
}

/// Works out a URL or path from the standard folders, literals and the names the same file binds once. Anything it can't
/// follow (a parameter, a call of the app's own, a name from another file, a value set twice) is nil.
private final class PathEvaluator {
    /// A standard folder: its base, and the names under it. Library, Desktop and Downloads are written as the home folder
    /// with their name, so what reads `home` (onboard's names, its Application Support under Library) reads them too
    /// (they were `unread`, which a `dataRedirect` start lets pass).
    private static let folders: [String: (base: String, parts: [String])] = [
        "applicationSupportDirectory": ("applicationSupport", []), "documentsDirectory": ("documents", []),
        "documentDirectory": ("documents", []), "cachesDirectory": ("caches", []), "homeDirectory": ("home", []),
        "homeDirectoryForCurrentUser": ("home", []), "temporaryDirectory": ("temporary", []),
        "libraryDirectory": ("home", ["Library"]), "desktopDirectory": ("home", ["Desktop"]),
        "downloadsDirectory": ("home", ["Downloads"]),
    ]
    private let tree: Syntax
    private var depth = 0
    private let redirected: Redirected
    private let converter: SourceLocationConverter
    /// A value was taken from one a redirect entry moves, since this was last cleared.
    var throughRedirect = false

    init(tree: Syntax, redirected: Redirected, converter: SourceLocationConverter) {
        self.tree = tree
        self.redirected = redirected
        self.converter = converter
    }

    private func line(_ token: TokenSyntax) -> Int { converter.location(for: token.positionAfterSkippingLeadingTrivia).line }

    /// Whether `expression` is what a `dataRedirectInit` entry moves: the value after ` = ` on its line.
    private func isMovedValue(_ expression: ExprSyntax) -> Bool {
        if let clause = expression.parent?.as(InitializerClauseSyntax.self) { return takesTheTemplate(clause.equal) }
        guard let infix = expression.parent?.as(InfixOperatorExprSyntax.self), infix.rightOperand.id == expression.id,
            let assignment = infix.operator.as(AssignmentExprSyntax.self)
        else { return false }
        return takesTheTemplate(assignment.equal)
    }

    /// The template goes after the first ` = ` of its line: a second one on the line keeps its own value.
    private func takesTheTemplate(_ equals: TokenSyntax) -> Bool {
        let wanted = line(equals)
        guard redirected.values.contains(wanted) else { return false }
        var before = equals.previousToken(viewMode: .sourceAccurate)
        while let token = before, line(token) == wanted {
            if token.tokenKind == .equal { return false }
            before = token.previousToken(viewMode: .sourceAccurate)
        }
        return true
    }

    /// Whether `binding` is a getter a `dataRedirect` entry moves. It moves one case, so only an enum with no other case is
    /// sure to open the moved place.
    private func isMovedGetter(_ binding: PatternBindingSyntax) -> Bool {
        guard let block = binding.accessorBlock, let moved = redirected.getters[line(block.leftBrace)] else { return false }
        var current = Syntax(binding)
        while let parent = current.parent {
            if var members = parent.as(MemberBlockSyntax.self) {
                // An extension in the same file: the cases are the type's own.
                if let extended = members.parent?.as(ExtensionDeclSyntax.self)?.extendedType.trimmedDescription {
                    guard let own = typeMembers(extended) else { return false }
                    members = own
                }
                guard members.parent?.is(EnumDeclSyntax.self) == true,
                    !members.members.contains(where: { $0.decl.is(IfConfigDeclSyntax.self) })
                else { return false }
                let cases = members.members.compactMap { $0.decl.as(EnumCaseDeclSyntax.self) }
                    .flatMap { $0.elements.map(\.name.text) }
                return cases == [moved]
            }
            current = parent
        }
        return false
    }

    func value(_ expression: ExprSyntax) -> PathValue? {
        guard depth < 12 else { return nil }
        depth += 1
        defer { depth -= 1 }
        if isMovedValue(expression) { throughRedirect = true }

        if let tuple = expression.as(TupleExprSyntax.self) {
            return tuple.elements.count == 1 ? tuple.elements.first.flatMap { value($0.expression) } : nil
        }
        if let tried = expression.as(TryExprSyntax.self) { return value(tried.expression) }
        if let forced = expression.as(ForceUnwrapExprSyntax.self) { return value(forced.expression) }
        if let chained = expression.as(OptionalChainingExprSyntax.self) { return value(chained.expression) }
        if let literal = expression.as(StringLiteralExprSyntax.self) { return string(literal) }
        if let infix = expression.as(InfixOperatorExprSyntax.self) { return combined(infix) }
        if let subscripted = expression.as(SubscriptCallExprSyntax.self) {
            return isFolderList(subscripted.calledExpression) ? value(subscripted.calledExpression) : nil
        }
        if let call = expression.as(FunctionCallExprSyntax.self) { return called(call) }
        if let member = expression.as(MemberAccessExprSyntax.self) { return accessed(member) }
        if expression.is(DeclReferenceExprSyntax.self) { return definition(expression).flatMap(value) }
        return nil
    }

    private func string(_ literal: StringLiteralExprSyntax) -> PathValue? {
        var text = ""
        for segment in literal.segments {
            if let plain = segment.as(StringSegmentSyntax.self) {
                text += plain.content.text
            } else if let inside = segment.as(ExpressionSegmentSyntax.self), inside.expressions.count == 1,
                let first = inside.expressions.first, case .string(let part) = value(first.expression)
            {
                text += part
            } else if text.isEmpty, let first = segment.as(ExpressionSegmentSyntax.self)?.expressions.first,
                case .url("temporary", _) = value(first.expression)
            {
                return .url(base: "temporary", parts: [])  // "\(NSTemporaryDirectory())notes.store"
            } else {
                return nil
            }
        }
        return .string(text)
    }

    private func combined(_ infix: InfixOperatorExprSyntax) -> PathValue? {
        guard let op = infix.operator.as(BinaryOperatorExprSyntax.self)?.operator.text else { return nil }
        if op == "??" { return value(infix.leftOperand) }
        guard op == "+" else { return nil }
        // The whole chain at once: where one name ends and the next starts is only known from the joined text.
        var rest = ""
        var head = ExprSyntax(infix)
        while let sum = head.as(InfixOperatorExprSyntax.self),
            sum.operator.as(BinaryOperatorExprSyntax.self)?.operator.text == "+"
        {
            guard case .string(let right) = value(sum.rightOperand) else { return nil }
            rest = right + rest
            head = sum.leftOperand
        }
        switch value(head) {
        case .string(let left): return .string(left + rest)
        case .url(let base, var parts):
            if rest.isEmpty { return .url(base: base, parts: parts) }
            if rest.hasSuffix("/") { return nil }  // the slash would be lost, and the next name run into this one
            if !rest.hasPrefix("/") {
                // `folder.path + "-v2.sqlite"` lengthens the last name. After a bare standard folder it would rename it.
                // Renamed or not, the temporary folder is outside the home folder, which is what counts there.
                if parts.isEmpty, base == "temporary" { return .url(base: base, parts: pathParts(rest)) }
                guard let last = parts.popLast() else { return nil }
                rest = last + rest
            }
            return .url(base: base, parts: parts + pathParts(rest))
        case nil: return nil
        }
    }

    private func methodName(_ call: FunctionCallExprSyntax) -> String? {
        if let member = call.calledExpression.as(MemberAccessExprSyntax.self) { return member.declName.baseName.text }
        return call.calledExpression.as(DeclReferenceExprSyntax.self)?.baseName.text
    }

    /// `FileManager.default.urls(…)` and `NSSearchPathForDirectoriesInDomains(…)`: lists whose first item is the folder.
    private func isFolderList(_ expression: ExprSyntax) -> Bool {
        guard let call = expression.as(FunctionCallExprSyntax.self) else { return false }
        return ["urls", "NSSearchPathForDirectoriesInDomains"].contains(methodName(call) ?? "")
    }

    private func folder(_ expression: ExprSyntax?) -> PathValue? {
        guard let member = expression?.as(MemberAccessExprSyntax.self),
            let folder = Self.folders[member.declName.baseName.text]
        else { return nil }
        return .url(base: folder.base, parts: folder.parts)
    }

    /// `FileManager.default` or `FileManager()`, written here or bound to a name in the same file.
    private func isFileManager(_ expression: ExprSyntax) -> Bool {
        let text = (definition(expression) ?? expression).trimmedDescription
        return ["FileManager.default", "FileManager()", "Foundation.FileManager.default"].contains(text)
    }

    /// `.userDomainMask`: the machine's and the system's folders don't move with a private home.
    private func isUsersOwn(_ domain: ExprSyntax?) -> Bool {
        domain?.as(MemberAccessExprSyntax.self)?.declName.baseName.text == "userDomainMask"
    }

    /// A folder asked for in one domain. In the machine's or the system's it's outside every home. A mixed or computed
    /// domain says neither.
    private func folder(_ expression: ExprSyntax?, in domain: ExprSyntax?) -> PathValue? {
        if isUsersOwn(domain) { return folder(expression) }
        let name = domain?.as(MemberAccessExprSyntax.self)?.declName.baseName.text
        guard ["localDomainMask", "systemDomainMask"].contains(name ?? ""), folder(expression) != nil else { return nil }
        return .url(base: "machine", parts: [])
    }

    private func called(_ call: FunctionCallExprSyntax) -> PathValue? {
        let arguments = call.arguments
        let first = arguments.first
        let base = call.calledExpression.as(MemberAccessExprSyntax.self)?.base
        switch methodName(call) {
        case "urls", "url":
            guard first?.label?.text == "for" else { return nil }
            return folder(first?.expression, in: arguments.first { $0.label?.text == "in" }?.expression)
        case "NSSearchPathForDirectoriesInDomains":
            return folder(first?.expression, in: arguments.dropFirst().first?.expression)
        case "NSHomeDirectory": return .url(base: "home", parts: [])
        case "NSTemporaryDirectory": return .url(base: "temporary", parts: [])
        case "URL", "init":
            if methodName(call) == "init", base?.trimmedDescription != "URL" { return nil }
            guard let first, ["fileURLWithPath", "filePath"].contains(first.label?.text ?? ""),
                !arguments.contains(where: { $0.label?.text == "relativeTo" })
            else { return nil }
            switch value(first.expression) {
            case .string(let text): return text.hasPrefix("/") ? .url(base: "absolute", parts: pathParts(text)) : nil
            case let url: return url
            }
        case "appending", "appendingPathComponent", "appendingPathExtension":
            guard let base, case .url(let root, var parts) = value(base), let first else { return nil }
            let label = first.label?.text
            if methodName(call) == "appending" {
                guard ["path", "component", "components"].contains(label ?? "") else { return nil }
            }
            var names: [String] = []
            for argument in arguments where argument.label?.text != "directoryHint" && argument.label?.text != "isDirectory" {
                guard case .string(let name) = value(argument.expression) else { return nil }
                names += pathParts(name)
            }
            if methodName(call) == "appendingPathExtension" {
                guard let name = names.first, let last = parts.popLast() else { return nil }
                return .url(base: root, parts: parts + ["\(last).\(name)"])
            }
            return .url(base: root, parts: parts + names)
        case "path", "resolvingSymlinksInPath": return base.flatMap(value)
        default: return nil
        }
    }

    private func accessed(_ member: MemberAccessExprSyntax) -> PathValue? {
        let name = member.declName.baseName.text
        let base = member.base?.trimmedDescription
        if name == "bundleIdentifier", base == "Bundle.main" { return .string("{bundle}") }
        if let folder = Self.folders[name], [nil, "URL", "Foundation.URL"].contains(base) {
            return .url(base: folder.base, parts: folder.parts)
        }
        // `FileManager.default.homeDirectoryForCurrentUser`, the one a private home moves too.
        if name == "homeDirectoryForCurrentUser", let inner = member.base, isFileManager(inner) {
            return .url(base: "home", parts: [])
        }
        if name == "temporaryDirectory", let inner = member.base, isFileManager(inner) {
            return .url(base: "temporary", parts: [])
        }
        guard let inner = member.base else { return nil }
        if ["path", "relativePath", "standardizedFileURL", "absoluteURL"].contains(name) { return value(inner) }
        if name == "first" || name == "last" { return isFolderList(inner) ? value(inner) : nil }
        return definition(ExprSyntax(member)).flatMap(value)
    }

    private func enclosingMembers(_ node: Syntax) -> MemberBlockSyntax? {
        var current = node.parent
        while let parent = current {
            if let members = parent.as(MemberBlockSyntax.self) { return members }
            current = parent.parent
        }
        return nil
    }

    private func typeMembers(_ name: String) -> MemberBlockSyntax? {
        final class Finder: SyntaxVisitor {
            let name: String
            var found: [MemberBlockSyntax] = []
            init(name: String) {
                self.name = name
                super.init(viewMode: .sourceAccurate)
            }
            private func keep(_ text: String, _ members: MemberBlockSyntax) -> SyntaxVisitorContinueKind {
                if text == name { found.append(members) }
                return .visitChildren
            }
            override func visit(_ n: StructDeclSyntax) -> SyntaxVisitorContinueKind { keep(n.name.text, n.memberBlock) }
            override func visit(_ n: ClassDeclSyntax) -> SyntaxVisitorContinueKind { keep(n.name.text, n.memberBlock) }
            override func visit(_ n: EnumDeclSyntax) -> SyntaxVisitorContinueKind { keep(n.name.text, n.memberBlock) }
            override func visit(_ n: ActorDeclSyntax) -> SyntaxVisitorContinueKind { keep(n.name.text, n.memberBlock) }
        }
        let finder = Finder(name: name)
        finder.walk(tree)
        return finder.found.count == 1 ? finder.found[0] : nil
    }

    // MARK: Names

    /// What a name stands for: `name`, `self.name`, or `Type.name` for a type this file declares.
    func definition(_ expression: ExprSyntax) -> ExprSyntax? {
        if let reference = expression.as(DeclReferenceExprSyntax.self) {
            return definition(reference.baseName.text, at: Syntax(reference))
        }
        guard let member = expression.as(MemberAccessExprSyntax.self), let base = member.base?.trimmedDescription else {
            return nil
        }
        let name = member.declName.baseName.text
        if base == "self" || base == "Self" {
            return enclosingMembers(Syntax(member)).flatMap { definition(name, in: $0) }
        }
        return typeMembers(base).flatMap { definition(name, in: $0) }
    }

    /// `name` as seen from `node`: the nearest scope that binds it, once.
    private func definition(_ name: String, at node: Syntax) -> ExprSyntax? {
        var current = node
        while let parent = current.parent {
            if let list = parent.as(CodeBlockItemListSyntax.self) {
                var found: [PatternBindingSyntax] = []
                var conditions: [ExprSyntax?] = []
                for item in list where item.position < current.position {
                    if let variable = item.item.as(VariableDeclSyntax.self) {
                        for binding in variable.bindings {
                            if binding.pattern.trimmedDescription == name {
                                found.append(binding)
                            } else if mentions(binding.pattern, name) {
                                return nil  // one of a tuple's names
                            }
                        }
                    }
                    if let guarded = item.item.as(GuardStmtSyntax.self) {
                        if matches(name, guarded.conditions) { return nil }
                        conditions += optionalBindings(name, guarded.conditions)
                    }
                }
                if found.count + conditions.count > 1 { return nil }
                if let binding = found.first { return definition(of: binding, named: name) }
                if let condition = conditions.first { return condition }
            }
            if let branch = parent.as(IfExprSyntax.self), current.id == Syntax(branch.body).id {
                if matches(name, branch.conditions) { return nil }
                let conditions = optionalBindings(name, branch.conditions)
                if let condition = conditions.first { return condition }
            }
            if binds(parent, name) { return nil }  // a parameter or a loop's name: whatever the caller passes
            if let members = parent.as(MemberBlockSyntax.self), declares(members, name) {
                return definition(name, in: members)
            }
            current = parent
        }
        return nil
    }

    private func optionalBindings(_ name: String, _ conditions: ConditionElementListSyntax) -> [ExprSyntax?] {
        conditions.compactMap { condition -> ExprSyntax?? in
            guard let binding = condition.condition.as(OptionalBindingConditionSyntax.self),
                binding.pattern.trimmedDescription == name
            else { return nil }
            return .some(binding.initializer?.value)
        }
    }

    /// `name` among what a pattern can bind: not a case's (`.url`), nor a label's (`url:`).
    private func mentions(_ node: some SyntaxProtocol, _ name: String) -> Bool {
        node.tokens(viewMode: .sourceAccurate).contains { token in
            guard token.tokenKind == .identifier(name) else { return false }
            let before = token.previousToken(viewMode: .sourceAccurate)?.tokenKind
            let label = token.nextToken(viewMode: .sourceAccurate)?.tokenKind == .colon && (before == .leftParen || before == .comma)
            return before != .period && !label
        }
    }

    /// `if case .custom(let url) = …`.
    private func matches(_ name: String, _ conditions: ConditionElementListSyntax) -> Bool {
        conditions.contains {
            $0.condition.as(MatchingPatternConditionSyntax.self).map { mentions($0.pattern, name) } ?? false
        }
    }

    private func binds(_ node: Syntax, _ name: String) -> Bool {
        if let chosen = node.as(SwitchCaseSyntax.self) {
            let label = chosen.label
            return mentions(label, name)
                && label.tokens(viewMode: .sourceAccurate).contains { ["let", "var"].contains($0.text) }
        }
        if let caught = node.as(CatchClauseSyntax.self) { return mentions(caught.catchItems, name) }
        func has(_ parameters: FunctionParameterListSyntax) -> Bool {
            parameters.contains { ($0.secondName ?? $0.firstName).text == name }
        }
        if let function = node.as(FunctionDeclSyntax.self) { return has(function.signature.parameterClause.parameters) }
        if let initializer = node.as(InitializerDeclSyntax.self) {
            return has(initializer.signature.parameterClause.parameters)
        }
        if let loop = node.as(ForStmtSyntax.self) { return mentions(loop.pattern, name) }
        if let closure = node.as(ClosureExprSyntax.self), let clause = closure.signature?.parameterClause {
            switch clause {
            case .simpleInput(let list): return list.contains { $0.name.text == name }
            case .parameterClause(let list):
                return list.parameters.contains { ($0.secondName ?? $0.firstName).text == name }
            }
        }
        return false
    }

    private func declares(_ members: MemberBlockSyntax, _ name: String) -> Bool { !bindings(name, in: members).isEmpty }

    private func bindings(_ name: String, in members: MemberBlockSyntax) -> [PatternBindingSyntax] {
        // `Array` first: a syntax list's own `filter` rebuilds the tree without the rest, and the lines move.
        members.members.compactMap { $0.decl.as(VariableDeclSyntax.self) }
            .flatMap { Array($0.bindings).filter { $0.pattern.trimmedDescription == name } }
    }

    private func definition(_ name: String, in members: MemberBlockSyntax) -> ExprSyntax? {
        let found = bindings(name, in: members)
        return found.count == 1 ? definition(of: found[0], named: name) : nil
    }

    private func definition(of binding: PatternBindingSyntax, named name: String) -> ExprSyntax? {
        if isMovedGetter(binding) { throughRedirect = true }
        if let declaration = binding.parent?.parent?.as(VariableDeclSyntax.self),
            declaration.bindingSpecifier.text == "var", binding.initializer != nil, isAssigned(name, declaredBy: binding)
        {
            return nil
        }
        if let initializer = binding.initializer { return initializer.value }
        // A computed property that is one expression.
        guard case .getter(let items) = binding.accessorBlock?.accessors, items.count == 1, let only = items.first else {
            return nil
        }
        if let statement = only.item.as(ReturnStmtSyntax.self) { return statement.expression }
        if let statement = only.item.as(ExpressionStmtSyntax.self) { return statement.expression }
        return only.item.as(ExprSyntax.self)
    }

    /// `name` set again or changed in place where it can mean this declaration: a spot where something else is seen to
    /// declare the name is left out, one where that isn't told counts.
    private func isAssigned(_ name: String, declaredBy binding: PatternBindingSyntax) -> Bool {
        final class Finder: SyntaxVisitor {
            let name: String
            var sites: [(at: Syntax, throughSelf: Bool)] = []
            init(name: String) {
                self.name = name
                super.init(viewMode: .sourceAccurate)
            }
            private func note(_ text: String, _ node: some SyntaxProtocol) {
                if text == name || text == "self.\(name)" { sites.append((Syntax(node), text != name)) }
            }
            override func visit(_ node: FunctionCallExprSyntax) -> SyntaxVisitorContinueKind {
                if let member = node.calledExpression.as(MemberAccessExprSyntax.self), let base = member.base,
                    mutators.contains(member.declName.baseName.text)
                {
                    note(base.trimmedDescription, node)
                }
                return .visitChildren
            }
            override func visit(_ node: InOutExprSyntax) -> SyntaxVisitorContinueKind {
                note(node.expression.trimmedDescription, node)
                return .visitChildren
            }
            override func visit(_ node: InfixOperatorExprSyntax) -> SyntaxVisitorContinueKind {
                let assigns = node.operator.is(AssignmentExprSyntax.self)
                    || node.operator.as(BinaryOperatorExprSyntax.self)?.operator.text == "+="
                if assigns { note(node.leftOperand.trimmedDescription, node) }
                return .visitChildren
            }
        }
        let finder = Finder(name: name)
        finder.walk(tree)
        return finder.sites.contains { site in
            guard let other = declaring(name, at: site.at, membersOnly: site.throughSelf) else { return true }
            return other == binding.id
        }
    }

    /// What declares `name` where `node` stands (`self.name` looks at members only), the way `definition(_:at:)` looks.
    /// Nil when that isn't told here: a type that doesn't declare it may inherit or extend one, so nothing further out counts.
    private func declaring(_ name: String, at node: Syntax, membersOnly: Bool) -> SyntaxIdentifier? {
        var current = node
        while let parent = current.parent {
            if !membersOnly {
                if let list = parent.as(CodeBlockItemListSyntax.self) {
                    for item in list where item.position < current.position {
                        if let variable = item.item.as(VariableDeclSyntax.self),
                            let own = variable.bindings.first(where: { mentions($0.pattern, name) })
                        {
                            return own.id
                        }
                        if let guarded = item.item.as(GuardStmtSyntax.self), conditionsBind(name, guarded.conditions) {
                            return guarded.id
                        }
                    }
                }
                if let branch = parent.as(IfExprSyntax.self), current.id == Syntax(branch.body).id,
                    conditionsBind(name, branch.conditions)
                {
                    return branch.id
                }
                if binds(parent, name) { return parent.id }
            }
            if let members = parent.as(MemberBlockSyntax.self) { return bindings(name, in: members).first?.id }
            current = parent
        }
        return nil
    }

    private func conditionsBind(_ name: String, _ conditions: ConditionElementListSyntax) -> Bool {
        matches(name, conditions) || !optionalBindings(name, conditions).isEmpty
    }
}
