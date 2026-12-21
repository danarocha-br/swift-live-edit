// What an ordinary app's code says about itself (plan 10 step 5). One reading, two uses: `survey` prints it, and `all` uses
// it to place the guard, the reload start and the window hook. Nothing here is matched by line text: every place is a byte
// offset in the real file, applied with the tagger's own insertions, so a number the value override rewrote on the same
// line can't move it. Every insertion goes on an existing line.
import Foundation
import SwiftParser
import SwiftSyntax

/// `data.redirect` in `live-edit.json`. The only way there is: the private home folder (rule 58).
public enum Redirect: String, Codable, Sendable {
    case home
}

/// The environment variable the guard reads: the private home folder the plugin set for this run (rule 57). Plugin-owned,
/// never in the config. Step 7 sets it, with `CFFIXED_USER_HOME` and `HOME`, to the same folder.
public let homeVariable = "LIVE_EDIT_HOME"

/// What wraps the window's content (contract with the runtime's `LiveEditRoot(attachesWindow:)`, plan 10 step 6).
let hookOpen = "Group { "
let hookClose = " }.id(LiveEditRedraw.rootID).modifier(LiveEditRoot(attachesWindow: true))"

/// The guard: the App struct's first stored property, written in full so it needs no import and works in any build
/// configuration. It stops the app unless the home folder and Application Support it sees are the ones the plugin set, both
/// with links resolved, and that folder isn't the account's real home (a stray `LIVE_EDIT_HOME=$HOME` would pass the rest).
/// `fflush(nil)` flushes every open stream, so the line is out before the exit.
let guardText =
    " private let __liveEditHome: Void = { let __leSet = ProcessInfo.processInfo.environment[\"\(homeVariable)\"] ?? \"\";"
    + " let __leHome = URL(fileURLWithPath: __leSet).resolvingSymlinksInPath().path;"
    + " guard !__leSet.isEmpty, URL(fileURLWithPath: NSHomeDirectory()).resolvingSymlinksInPath().path == __leHome,"
    + " FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first?.resolvingSymlinksInPath().path"
    + " == URL(fileURLWithPath: (__leHome as NSString).appendingPathComponent(\"Library/Application Support\")).resolvingSymlinksInPath().path,"
    + " let __lePw = getpwuid(getuid()), URL(fileURLWithPath: String(cString: __lePw.pointee.pw_dir)).resolvingSymlinksInPath().path != __leHome"
    + " else { print(\"\(redirectNotSetLine)\"); fflush(nil); exit(\(redirectNotSetStatus)) } }();"

/// The reload start, after the guard (never before): the same call as the `reload-start` entry point.
let reloadText = " private let __liveEditReload: Void = MainActor.assumeIsolated { LiveEditReload.start() };"

// MARK: The shape

public struct LineSpan: Codable, Sendable, Equatable {
    public var first: Int
    public var last: Int
}

public struct SceneShape: Codable, Sendable, Equatable {
    public enum Kind: String, Codable, Sendable {
        case windowGroup, window, settings, menuBarExtra, documentGroup, other
    }

    public var kind: Kind
    /// The scene's type as written, without `SwiftUI.`: `WindowGroup`, `UtilityWindow`, `NotesScene`.
    public var name: String
    public var line: Int
    /// The first argument when it's a plain string: `WindowGroup("Notes")`.
    public var title: String?
    /// `id:` when it's a plain string.
    public var id: String?
    /// The content's root view type when the content is one view: `ContentView` for `ContentView().frame(…)`.
    public var root: String?
    /// The lines of the content's statements, 1-based. Nil: the scene has no content closure, or an empty one.
    public var content: LineSpan?
    /// Byte offsets in the file: from where the first statement starts to where the last one ends.
    var contentBytes: Range<Int>? = nil

    enum CodingKeys: String, CodingKey { case kind, name, line, title, id, root, content }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(kind, forKey: .kind)
        try c.encode(name, forKey: .name)
        try c.encode(line, forKey: .line)
        try c.encode(title, forKey: .title)
        try c.encode(id, forKey: .id)
        try c.encode(root, forKey: .root)
        try c.encode(content, forKey: .content)
    }

    /// A window of the app's own that the hook can wrap.
    public var hookable: Bool { (kind == .windowGroup || kind == .window) && contentBytes != nil }
}

/// A place the app could start from: the `@main` App struct, another `@main` type, or a `main.swift`.
public struct AppStart: Codable, Sendable, Equatable {
    public enum Kind: String, Codable, Sendable { case app, other, mainFile }
    public var kind: Kind
    public var file: String
    public var line: Int
    public var type: String?

    enum CodingKeys: String, CodingKey { case kind, file, line, type }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(kind, forKey: .kind)
        try c.encode(file, forKey: .file)
        try c.encode(line, forKey: .line)
        try c.encode(type, forKey: .type)
    }
}

public struct AppStruct: Codable, Sendable, Equatable {
    public var file: String
    public var type: String
    public var line: Int
    /// The line of the struct's opening brace, where the guard goes: the helper looks for it there (step 5's pre-launch check).
    public var guardLine: Int
    /// A `static func main()` of its own, in the struct or in an extension.
    public var ownMain: Bool
    /// The type given to `@NSApplicationDelegateAdaptor`, if any.
    public var delegate: String?
    /// The byte offset just after the struct's opening brace.
    var braceEnd: Int = 0
    /// Where the runtime's `import` goes, on an existing line: the end of the file's `import SwiftUI`, else of its last
    /// top-level `import`. 0 when it has none (then it goes first on line 1).
    var importEnd: Int = 0

    enum CodingKeys: String, CodingKey { case file, type, line, guardLine, ownMain, delegate }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(file, forKey: .file)
        try c.encode(type, forKey: .type)
        try c.encode(line, forKey: .line)
        try c.encode(guardLine, forKey: .guardLine)
        try c.encode(ownMain, forKey: .ownMain)
        try c.encode(delegate, forKey: .delegate)
    }
}

/// A use of the code that a private home folder can't move (the scan's second rule set) or an App Group.
public struct HomeFinding: Codable, Sendable, Equatable {
    public enum Kind: String, Codable, Sendable { case realHome, usersPath, appGroup }
    public var kind: Kind
    public var file: String
    public var line: Int
    public var excerpt: String
}

/// A place the code makes a window or a panel of its own, away from the App's scenes (plan 10 step 10): what an app whose
/// scenes have no window to hook may still show its views in.
public struct OwnWindow: Codable, Sendable, Equatable {
    public var file: String
    public var line: Int
    public var what: String
}

public struct AppShape: Codable, Sendable, Equatable {
    /// The one `@main` App struct, when there is exactly one.
    public var app: AppStruct?
    /// Every start found, the App structs included.
    public var starts: [AppStart]
    /// The App's scenes, in the order its `body` lists them.
    public var scenes: [SceneShape]
    /// App Group folders the code uses.
    public var appGroups: [HomeFinding]
    /// The windows and panels the code makes itself.
    public var ownWindows: [OwnWindow]
    /// The folders of the library targets that start on their own.
    public var tools: [String] = []

    /// Reads the app from its parsed files (paths relative to the clone). A `library` file (a local package's) can't start
    /// the app, so its `@main` types and `main.swift` aren't starts; everything else in it is read as any file's.
    public static func read(
        _ files: [(rel: String, tree: SourceFileSyntax)], library: (String) -> Bool = { _ in false }
    ) -> AppShape {
        var starts: [AppStart] = []
        var apps: [(AppStruct, StructDeclSyntax, SourceLocationConverter)] = []
        var mains: Set<String> = []  // types given a `static func main()` in an extension
        var groups: [HomeFinding] = []
        var windows: [OwnWindow] = []
        var tools: [String] = []  // library folders that start on their own: a tool or a preview app, linked into no app
        for file in files {
            let finder = StartFinder(tree: file.tree, rel: file.rel)
            finder.walk(file.tree)
            let isMainFile = (file.rel as NSString).lastPathComponent == "main.swift"
            if library(file.rel) {
                if isMainFile || !finder.starts.isEmpty { tools.append(packageTarget(of: file.rel)) }
            } else {
                starts += finder.starts
                apps += finder.apps.map { ($0.0, $0.1, finder.converter) }
                mains.formUnion(finder.extensionMains)
                if isMainFile { starts.append(AppStart(kind: .mainFile, file: file.rel, line: 1, type: nil)) }
            }
            let made = WindowFinder(tree: file.tree, rel: file.rel)
            made.walk(file.tree)
            windows += made.windows
            let home = HomeFinder(tree: file.tree, rel: file.rel)
            home.walk(file.tree)
            groups += home.findings.filter { $0.kind == .appGroup }
        }
        var shape = AppShape(app: nil, starts: starts, scenes: [], appGroups: groups, ownWindows: windows, tools: tools)
        guard apps.count == 1, let (found, decl, converter) = apps.first else { return shape }
        var app = found
        if mains.contains(app.type) { app.ownMain = true }  // extensions are keyed by the type's last name
        if let tree = files.first(where: { $0.rel == app.file })?.tree { app.importEnd = importEnd(of: tree) }
        shape.app = app
        shape.scenes = sceneShapes(of: decl, converter: converter)
        return shape
    }
}

// MARK: Reading

final class StartFinder: SyntaxVisitor {
    let rel: String
    let converter: SourceLocationConverter
    var starts: [AppStart] = []
    var apps: [(AppStruct, StructDeclSyntax)] = []
    var extensionMains: Set<String> = []

    init(tree: SourceFileSyntax, rel: String) {
        self.rel = rel
        converter = SourceLocationConverter(fileName: rel, tree: tree)
        super.init(viewMode: .sourceAccurate)
    }

    private func line(_ node: some SyntaxProtocol) -> Int { converter.location(for: node.positionAfterSkippingLeadingTrivia).line }

    private func isMain(_ attributes: AttributeListSyntax) -> Bool {
        attributes.contains {
            // `@NSApplicationMain` is AppKit's older `@main`, on the delegate class.
            ["main", "NSApplicationMain"].contains($0.as(AttributeSyntax.self)?.attributeName.trimmedDescription ?? "")
        }
    }

    private func addOtherStart(_ attributes: AttributeListSyntax, _ name: TokenSyntax) {
        if isMain(attributes) { starts.append(AppStart(kind: .other, file: rel, line: line(name), type: name.text)) }
    }

    override func visit(_ node: StructDeclSyntax) -> SyntaxVisitorContinueKind {
        guard isMain(node.attributes) else { return .visitChildren }
        let isApp = node.inheritanceClause?.inheritedTypes.contains {
            ["App", "SwiftUI.App"].contains($0.type.trimmedDescription)
        } ?? false
        guard isApp else {
            starts.append(AppStart(kind: .other, file: rel, line: line(node.name), type: node.name.text))
            return .visitChildren
        }
        starts.append(AppStart(kind: .app, file: rel, line: line(node.name), type: node.name.text))
        var delegate: String? = nil
        for member in node.memberBlock.members {
            guard let variable = member.decl.as(VariableDeclSyntax.self) else { continue }
            for attribute in variable.attributes {
                guard let a = attribute.as(AttributeSyntax.self), a.attributeName.trimmedDescription == "NSApplicationDelegateAdaptor",
                    case .argumentList(let arguments) = a.arguments, let first = arguments.first
                else { continue }
                delegate = first.expression.trimmedDescription.replacingOccurrences(of: ".self", with: "")
            }
        }
        let brace = node.memberBlock.leftBrace
        apps.append(
            (AppStruct(
                file: rel, type: node.name.text, line: line(node.name), guardLine: line(brace),
                ownMain: hasStaticMain(node.memberBlock.members),
                delegate: delegate, braceEnd: brace.endPositionBeforeTrailingTrivia.utf8Offset), node))
        return .visitChildren
    }

    override func visit(_ node: ClassDeclSyntax) -> SyntaxVisitorContinueKind {
        addOtherStart(node.attributes, node.name)
        return .visitChildren
    }

    override func visit(_ node: EnumDeclSyntax) -> SyntaxVisitorContinueKind {
        addOtherStart(node.attributes, node.name)
        return .visitChildren
    }

    override func visit(_ node: ActorDeclSyntax) -> SyntaxVisitorContinueKind {
        addOtherStart(node.attributes, node.name)
        return .visitChildren
    }

    override func visit(_ node: ExtensionDeclSyntax) -> SyntaxVisitorContinueKind {
        if hasStaticMain(node.memberBlock.members) { extensionMains.insert(lastName(node.extendedType)) }
        return .visitChildren
    }

    /// Read through `#if`, every branch: a `main()` in any of them could be the one built.
    private func hasStaticMain(_ members: MemberBlockItemListSyntax) -> Bool {
        members.contains { member in
            if let config = member.decl.as(IfConfigDeclSyntax.self) {
                return config.clauses.contains { clause in
                    if case .decls(let inner) = clause.elements { return hasStaticMain(inner) }
                    return false
                }
            }
            guard let f = member.decl.as(FunctionDeclSyntax.self), f.name.text == "main" else { return false }
            return f.modifiers.contains { $0.name.text == "static" || $0.name.text == "class" }
        }
    }
}

/// Where the code makes or holds a window of its own: AppKit's window classes, called, subclassed or declared, and a nib.
/// A notification name (`NSWindow.didBecomeKeyNotification`) is none of these. It errs towards finding one: what's found
/// goes to Claude to read, and nothing found lets a menu bar app be refused.
final class WindowFinder: SyntaxVisitor {
    static let classes: Set<String> = ["NSWindow", "NSPanel", "NSWindowController", "NSPopover", "NSStoryboard"]
    /// First argument labels of `.init` that only a window, a panel, a popover or their controller takes.
    static let windowArguments: Set<String> = ["contentRect", "contentViewController", "window", "windowNibName"]
    let rel: String
    let converter: SourceLocationConverter
    var windows: [OwnWindow] = []

    init(tree: SourceFileSyntax, rel: String) {
        self.rel = rel
        converter = SourceLocationConverter(fileName: rel, tree: tree)
        super.init(viewMode: .sourceAccurate)
    }

    private func add(_ node: some SyntaxProtocol, _ what: String) {
        let line = converter.location(for: node.positionAfterSkippingLeadingTrivia).line
        windows.append(OwnWindow(file: rel, line: line, what: what))
    }

    override func visit(_ node: FunctionCallExprSyntax) -> SyntaxVisitorContinueKind {
        var callee = node.calledExpression
        if let member = callee.as(MemberAccessExprSyntax.self), member.declName.baseName.text == "init", let base = member.base {
            callee = base
        }
        if let generic = callee.as(GenericSpecializationExprSyntax.self) { callee = generic.expression }
        var name = callee.trimmedDescription
        if name.hasPrefix("AppKit.") { name = String(name.dropFirst("AppKit.".count)) }
        if Self.classes.contains(name) || name == "NSNib" { add(node, "\(name)(…)") }
        // `panel = .init(contentRect: …)` names no type, and a window loaded from a nib names none either.
        if let member = callee.as(MemberAccessExprSyntax.self) {
            let method = member.declName.baseName.text
            let label = node.arguments.first?.label?.text ?? ""
            if method == "loadNibNamed" || (member.base == nil && method == "init" && Self.windowArguments.contains(label)) {
                add(node, "\(method)(\(label):…)")
            }
        }
        return .visitChildren
    }

    /// Something that holds a window of its own, however it was made: `var panel: NSPanel?`, an `@IBOutlet` from a nib.
    override func visit(_ node: TypeAnnotationSyntax) -> SyntaxVisitorContinueKind {
        var type = node.type
        while true {
            if let optional = type.as(OptionalTypeSyntax.self) {
                type = optional.wrappedType
            } else if let unwrapped = type.as(ImplicitlyUnwrappedOptionalTypeSyntax.self) {
                type = unwrapped.wrappedType
            } else {
                break
            }
        }
        var name = lastName(type)
        if let generic = name.firstIndex(of: "<") { name = String(name[..<generic]) }
        if Self.classes.contains(name) { add(node, ": \(name)") }
        return .visitChildren
    }

    override func visit(_ node: ClassDeclSyntax) -> SyntaxVisitorContinueKind {
        for inherited in node.inheritanceClause?.inheritedTypes ?? [] {
            var name = lastName(inherited.type)
            if let generic = name.firstIndex(of: "<") { name = String(name[..<generic]) }
            if Self.classes.contains(name) { add(node.name, "class \(node.name.text): \(name)") }
        }
        return .visitChildren
    }
}

func importEnd(of tree: SourceFileSyntax) -> Int {
    let imports = tree.statements.compactMap { $0.item.as(ImportDeclSyntax.self) }
    let swiftUI = imports.first { $0.path.trimmedDescription == "SwiftUI" }
    return (swiftUI ?? imports.last)?.endPositionBeforeTrailingTrivia.utf8Offset ?? 0
}

/// The databases the app's own code opens: a package's tool or preview app isn't linked into it.
func databasesOfTheApp(
    _ files: [(rel: String, tree: SourceFileSyntax)], library: (String) -> Bool, redirected: [String: Redirected] = [:]
) -> [StoreUse] {
    DataUses.read(files, redirected: redirected).stores.excluding(AppShape.read(files, library: library).tools)
}

extension [StoreUse] {
    /// Those in none of these folders.
    func excluding(_ folders: [String]) -> [StoreUse] { filter { store in !folders.contains { store.file.hasPrefix($0) } } }
}

/// The folder of the package target a file is in: `Kit/Sources/seed/` for any file of it, `Kit/Sources/` for a package
/// with its one target there.
func packageTarget(of rel: String) -> String {
    let parts = rel.split(separator: "/")
    guard let sources = parts.lastIndex(of: "Sources") else { return rel }
    return parts[...(sources + 2 < parts.count ? sources + 1 : sources)].joined(separator: "/") + "/"
}

/// `DemoApp` for `DemoApp` or `MyModule.DemoApp`.
func lastName(_ type: TypeSyntax) -> String {
    if let member = type.as(MemberTypeSyntax.self) { return member.name.text }
    return type.trimmedDescription
}

/// The type at the root of a view expression: `ContentView` for `ContentView().frame(…).padding()`.
func rootName(_ expression: ExprSyntax) -> String {
    var current = expression
    while true {
        if let call = current.as(FunctionCallExprSyntax.self) {
            current = call.calledExpression
            continue
        }
        if let member = current.as(MemberAccessExprSyntax.self), let base = member.base, base.is(FunctionCallExprSyntax.self) {
            current = base
            continue
        }
        if let generic = current.as(GenericSpecializationExprSyntax.self) {
            current = generic.expression
            continue
        }
        let text = current.trimmedDescription
        return text.hasPrefix("SwiftUI.") ? String(text.dropFirst("SwiftUI.".count)) : text
    }
}

func plainString(_ expression: ExprSyntax) -> String? {
    guard let literal = expression.as(StringLiteralExprSyntax.self), literal.segments.count == 1,
        let segment = literal.segments.first?.as(StringSegmentSyntax.self)
    else { return nil }
    return segment.content.text
}

/// The scenes of the App struct's `body`, in order. `if` and `#if` are read through, every branch.
func sceneShapes(of decl: StructDeclSyntax, converter: SourceLocationConverter) -> [SceneShape] {
    for member in decl.memberBlock.members {
        guard let variable = member.decl.as(VariableDeclSyntax.self) else { continue }
        for binding in variable.bindings where binding.pattern.trimmedDescription == "body" {
            guard let block = binding.accessorBlock else { continue }
            switch block.accessors {
            case .getter(let items): return scenes(in: items, converter: converter)
            case .accessors(let list):
                for accessor in list where accessor.accessorSpecifier.text == "get" {
                    if let body = accessor.body { return scenes(in: body.statements, converter: converter) }
                }
            }
        }
    }
    return []
}

func scenes(in items: CodeBlockItemListSyntax, converter: SourceLocationConverter) -> [SceneShape] {
    var out: [SceneShape] = []
    for item in items {
        if let config = item.item.as(IfConfigDeclSyntax.self) {
            for clause in config.clauses {
                if case .statements(let inner) = clause.elements { out += scenes(in: inner, converter: converter) }
            }
            continue
        }
        if let statement = item.item.as(ReturnStmtSyntax.self), let expression = statement.expression {
            out += scenes(of: expression, converter: converter)
        } else if let statement = item.item.as(ExpressionStmtSyntax.self) {
            out += scenes(of: statement.expression, converter: converter)
        } else if let expression = item.item.as(ExprSyntax.self) {
            out += scenes(of: expression, converter: converter)
        }
    }
    return out
}

func scenes(of expression: ExprSyntax, converter: SourceLocationConverter) -> [SceneShape] {
    if let branch = expression.as(IfExprSyntax.self) {
        var out = scenes(in: branch.body.statements, converter: converter)
        switch branch.elseBody {
        case .codeBlock(let block): out += scenes(in: block.statements, converter: converter)
        case .ifExpr(let next): out += scenes(of: ExprSyntax(next), converter: converter)
        case nil: break
        }
        return out
    }
    // Scene modifiers (`.modelContainer(…)`, `.windowStyle(…)`) sit around the scene's own call.
    var current = expression
    while let call = current.as(FunctionCallExprSyntax.self), let member = call.calledExpression.as(MemberAccessExprSyntax.self),
        let base = member.base, base.is(FunctionCallExprSyntax.self)
    {
        current = base
    }
    guard let call = current.as(FunctionCallExprSyntax.self) else {
        // A scene kept in a property (`mainWindow`): not read, so it could be a window.
        guard current.is(DeclReferenceExprSyntax.self) || current.is(MemberAccessExprSyntax.self) else { return [] }
        let line = converter.location(for: current.positionAfterSkippingLeadingTrivia).line
        return [SceneShape(kind: .other, name: current.trimmedDescription, line: line)]
    }
    let name = rootName(call.calledExpression)
    let kinds: [String: SceneShape.Kind] = [
        "WindowGroup": .windowGroup, "Window": .window, "Settings": .settings, "MenuBarExtra": .menuBarExtra,
        "DocumentGroup": .documentGroup,
    ]
    var scene = SceneShape(
        kind: kinds[name] ?? .other, name: name,
        line: converter.location(for: call.positionAfterSkippingLeadingTrivia).line)
    if let first = call.arguments.first, first.label == nil { scene.title = plainString(first.expression) }
    if let id = call.arguments.first(where: { $0.label?.text == "id" }) { scene.id = plainString(id.expression) }
    let closure = call.trailingClosure
        ?? call.arguments.first(where: { $0.label?.text == "content" })?.expression.as(ClosureExprSyntax.self)
    if let closure, let first = closure.statements.first, let last = closure.statements.last {
        let lastEnd = last.item.endPositionBeforeTrailingTrivia
        // Nothing may follow `#endif` on its line, so then the hook closes before the closure's `}`, on a later line (the
        // tagger's `closeOffset` does the same).
        var closeAt = lastEnd.utf8Offset
        if let token = last.item.lastToken(viewMode: .sourceAccurate), token.tokenKind == .poundEndif,
            let next = token.nextToken(viewMode: .sourceAccurate)
        {
            closeAt = next.positionAfterSkippingLeadingTrivia.utf8Offset
        }
        scene.contentBytes = first.positionAfterSkippingLeadingTrivia.utf8Offset..<closeAt
        scene.content = LineSpan(
            first: converter.location(for: first.positionAfterSkippingLeadingTrivia).line,
            last: converter.location(for: lastEnd).line)
        if closure.statements.count == 1, let only = first.item.as(ExprSyntax.self), !only.is(IfExprSyntax.self),
            !only.is(SwitchExprSyntax.self)
        {
            scene.root = rootName(only)
        }
    }
    return [scene]
}

// MARK: What the private home folder can't move

/// Calls that still give the real home with `CFFIXED_USER_HOME` set, `/Users/…` written out, and App Group
/// folders. Swift tokens only, outside comments.
final class HomeFinder: SyntaxVisitor {
    static let realHomeCalls: Set<String> = ["getpwuid", "getpwuid_r", "getpwnam", "getpwnam_r"]
    let rel: String
    let converter: SourceLocationConverter
    var findings: [HomeFinding] = []

    init(tree: SourceFileSyntax, rel: String) {
        self.rel = rel
        converter = SourceLocationConverter(fileName: rel, tree: tree)
        super.init(viewMode: .sourceAccurate)
    }

    private func add(_ kind: HomeFinding.Kind, _ node: some SyntaxProtocol, _ excerpt: String) {
        let line = converter.location(for: node.positionAfterSkippingLeadingTrivia).line
        findings.append(HomeFinding(kind: kind, file: rel, line: line, excerpt: String(excerpt.prefix(80))))
    }

    override func visit(_ token: TokenSyntax) -> SyntaxVisitorContinueKind {
        if case .identifier(let text) = token.tokenKind, Self.realHomeCalls.contains(text) {
            add(.realHome, token, text)
        }
        return .visitChildren
    }

    override func visit(_ node: LabeledExprSyntax) -> SyntaxVisitorContinueKind {
        // `ModelConfiguration(…, groupContainer: .identifier("group.…"))`
        if node.label?.text == "groupContainer", node.expression.trimmedDescription.contains("identifier") {
            add(.appGroup, node, node.trimmedDescription)
        }
        return .visitChildren
    }

    override func visit(_ node: DeclReferenceExprSyntax) -> SyntaxVisitorContinueKind {
        // `FileManager.default.containerURL(forSecurityApplicationGroupIdentifier:)`
        if node.baseName.text == "containerURL", node.argumentNames?.arguments.first?.name.text == "forSecurityApplicationGroupIdentifier"
        {
            add(.appGroup, node, node.trimmedDescription)
        }
        return .visitChildren
    }

    override func visit(_ node: FunctionCallExprSyntax) -> SyntaxVisitorContinueKind {
        if let member = node.calledExpression.as(MemberAccessExprSyntax.self), member.declName.baseName.text == "containerURL",
            node.arguments.first?.label?.text == "forSecurityApplicationGroupIdentifier"
        {
            add(.appGroup, node, node.trimmedDescription)
        }
        // A group container made away from `groupContainer:`, kept in a variable: `ModelConfiguration.GroupContainer
        // .identifier(…)`, or `.identifier("group.…")`. Inside `groupContainer:` the label check above already counts it.
        if let member = node.calledExpression.as(MemberAccessExprSyntax.self), member.declName.baseName.text == "identifier",
            !isGroupContainerArgument(node)
        {
            let named = member.base?.trimmedDescription.hasSuffix("GroupContainer") == true
            let groupID = node.arguments.first.flatMap { plainString($0.expression) }?.hasPrefix("group.") == true
            if named || (member.base == nil && (groupID || isTypedGroupContainer(node))) {
                add(.appGroup, node, node.trimmedDescription)
            }
        }
        return .visitChildren
    }

    /// `let c: ModelConfiguration.GroupContainer = .identifier(id)`.
    private func isTypedGroupContainer(_ node: FunctionCallExprSyntax) -> Bool {
        guard let initializer = node.parent?.as(InitializerClauseSyntax.self),
            let binding = initializer.parent?.as(PatternBindingSyntax.self)
        else { return false }
        return binding.typeAnnotation?.type.trimmedDescription.hasSuffix("GroupContainer") == true
    }

    private func isGroupContainerArgument(_ node: FunctionCallExprSyntax) -> Bool {
        var current = node.parent
        while let parent = current {
            if let labeled = parent.as(LabeledExprSyntax.self) { return labeled.label?.text == "groupContainer" }
            if parent.is(CodeBlockItemSyntax.self) { return false }
            current = parent.parent
        }
        return false
    }

    override func visit(_ node: StringLiteralExprSyntax) -> SyntaxVisitorContinueKind {
        var text = ""
        for segment in node.segments {
            if let plain = segment.as(StringSegmentSyntax.self) { text += plain.content.text } else { text += "\u{0}" }
        }
        let path = text.lowercased().hasPrefix("file://") ? String(text.dropFirst("file://".count)) : text
        if path.hasPrefix("/Users/") { add(.usersPath, node, node.trimmedDescription) }
        if text.range(of: "/Group Containers/", options: .caseInsensitive) != nil {
            add(.appGroup, node, node.trimmedDescription)
        }
        return .visitChildren  // a call inside `\(…)` counts too
    }
}

// MARK: The plan for one run

/// Where the guard, the reload start and the window hook go in the App file, as byte offsets in the real file.
struct ShapePlan: Sendable, Equatable {
    var file: String
    var braceEnd: Int
    var importEnd: Int
    var guarded: Bool
    /// The reload start and the window hook: only when the config has no `entryPoints`, which then place them.
    var hook: Range<Int>?

    /// The insertions, and whether any of them needs the runtime module.
    var insertions: (list: [Insertion], needsRuntime: Bool) {
        var atBrace = guarded ? guardText : ""
        var list: [Insertion] = []
        if let hook {
            atBrace += reloadText
            list.append(Insertion(offset: hook.lowerBound, order: 3, text: hookOpen))
            list.append(Insertion(offset: hook.upperBound, order: 0, text: hookClose))
        }
        if !atBrace.isEmpty { list.append(Insertion(offset: braceEnd, order: 2, text: atBrace)) }
        return (list, hook != nil)
    }
}

extension GenOptions {
    /// The guard goes in with `"redirect": "home"`; the hook and the reload start when there are no `entryPoints`.
    var readsShape: Bool { redirect == .home || entryPoints.isEmpty }
}

func sceneNames(_ scenes: [SceneShape]) -> String {
    scenes.map { $0.root ?? $0.title ?? $0.name }.joined(separator: ", ")
}

extension AppShape {
    /// The plan for `all`, or the refusal. Nil when the options need nothing from the shape.
    func plan(options: GenOptions) throws(GenError) -> ShapePlan? {
        guard options.readsShape else { return nil }
        let apps = starts.filter { $0.kind == .app }
        if apps.count > 1 {
            let list = apps.map { "`\($0.type ?? "?")` in `\($0.file)`" }.joined(separator: ", ")
            throw GenError(
                "several-apps",
                "This folder has more than one `@main` App struct (\(list)), so I don't know which app to run. Start Swift Live Edit in the folder of the one you want to edit.")
        }
        guard let app else {
            if let start = starts.first {
                let what = start.kind == .mainFile ? "`main.swift`" : "`\(start.type ?? "?")` in `\(start.file)`"
                throw GenError(
                    "no-app",
                    "This app starts from \(what), not from a `@main` SwiftUI App struct, and I need one to keep a run off your real data and to find the window. To edit this app, start it from a SwiftUI App struct marked `@main`.")
            }
            throw GenError(
                "no-app",
                "I found no `@main` SwiftUI App struct in this folder, so I don't know where the app starts. Check that the app's sources are in this folder, and in `scanInclude` if `live-edit.json` has one.")
        }
        if app.ownMain {
            throw GenError(
                "app-own-main",
                "`\(app.type)` has its own `static func main()`, which could open data before Swift Live Edit's check runs, so I can't run this app. Remove that `main()` and let SwiftUI start the app, and I can run it.")
        }
        var plan = ShapePlan(
            file: app.file, braceEnd: app.braceEnd, importEnd: app.importEnd, guarded: options.redirect == .home, hook: nil)
        // Before the entry points: they say where the window is, not that the files it opens are kept off the real ones.
        if let document = scenes.first(where: { $0.kind == .documentGroup }) {
            throw GenError(
                "document-group",
                "`\(app.type)` opens documents (`DocumentGroup`, line \(document.line) of `\(app.file)`), and a run can't keep the files you open off the real ones, so I can't run document apps yet. Swift Live Edit edits apps whose windows are a `WindowGroup` or a `Window`.")
        }
        guard options.entryPoints.isEmpty else { return plan }
        let windows = scenes.filter(\.hookable)
        let chosen: SceneShape
        if let wanted = options.window {
            let matching = windows.filter { $0.root == wanted }
            guard matching.count == 1, let only = matching.first else {
                throw GenError(
                    "window-not-found",
                    "`live-edit.json` names the window `\(wanted)`, but `\(app.type)`'s windows are \(windows.isEmpty ? "none" : sceneNames(windows)). Update `window` in `live-edit.json`.")
            }
            chosen = only
        } else {
            switch windows.count {
            case 1: chosen = windows[0]
            case 0:
                if let item = onlyMenuBar {
                    let settings = scenes.contains { $0.kind == .settings } ? " and a Settings window" : ""
                    throw GenError(
                        "menu-bar-only",
                        "`\(app.type)` shows only a menu bar item (`MenuBarExtra`, line \(item.line) of `\(app.file)`)\(settings), and the code makes no window or panel of its own, so there's no window Swift Live Edit can edit in. Add a `Window` or `WindowGroup` that shows the view you want to edit.")
                }
                let found = scenes.isEmpty ? "no scenes" : sceneNames(scenes)
                throw GenError(
                    "no-window",
                    "`\(app.type)` has no `WindowGroup` or `Window` of its own to edit (found: \(found)), so I don't know which view to edit. To edit a view the app shows another way, ask Claude to add `entryPoints` for it to `live-edit.json`.")
            default:
                throw GenError(
                    "several-windows",
                    "`\(app.type)` has several windows (\(sceneNames(windows))). Say which one to edit with `\"window\"` in `live-edit.json`, set to its root view's name.")
            }
        }
        plan.hook = chosen.contentBytes
        return plan
    }

    /// The `MenuBarExtra` of an app with no other window or panel: every scene is one or Settings, and the code makes none
    /// itself. A scene of another kind, or one that isn't read, could be a window.
    private var onlyMenuBar: SceneShape? {
        guard ownWindows.isEmpty, scenes.allSatisfy({ $0.kind == .menuBarExtra || $0.kind == .settings }) else { return nil }
        return scenes.first { $0.kind == .menuBarExtra }
    }
}

/// The App file doesn't parse: it would go through untouched, without its guard. `running`: `one` found it, mid-run, and
/// the copy keeps its last good version.
func appUnreadable(_ rel: String, running: Bool = false) -> GenError {
    let then =
        running
        ? "The app keeps running from the last version that did. Fix the error the compiler shows there and save again."
        : "Nothing was started. Fix the error the compiler shows there and start again."
    return GenError("app-unreadable", "`\(rel)` doesn't parse, so I can't put Swift Live Edit's check in it. \(then)")
}

/// Mid-run, the `@main` App struct left the App file, or another one appeared: the copy keeps its last good version.
func appMoved(from rel: String) -> GenError {
    GenError(
        "app-moved",
        "The `@main` App struct isn't in `\(rel)` any more, so I can't put Swift Live Edit's check back in. The app keeps running from the last version that built. Stop Swift Live Edit and start it again.")
}

func appAdded(in rel: String, appFile: String) -> GenError {
    GenError(
        "app-moved",
        "`\(rel)` now has a `@main` App struct or a `main()` for it, besides the one in `\(appFile)`, so I can't tell whether Swift Live Edit's check still runs first. The app keeps running from the last version that built. Stop Swift Live Edit and start it again.")
}

/// Rule 58 as the generator checks it again (data has exactly one way of being kept off, named by the options), and
/// that `window` is a name.
func checkDataOptions(_ options: GenOptions) throws(GenError) {
    let entries = options.entryPoints.contains { redirectTemplates.contains($0.template) }
    if options.redirect == .home, entries {
        throw GenError(
            "redirect-both",
            "`live-edit.json` keeps this app off its real data in two ways, `\"redirect\": \"home\"` and a `dataRedirect` entry. Ask Claude to keep only one.")
    }
    if options.data != nil, options.redirect == nil, !entries {
        throw GenError(
            "redirect-missing",
            "Nothing keeps this run off your real data: `live-edit.json` names a data file, but has no `\"redirect\": \"home\"` and no `dataRedirect` entry. Ask Claude to add one.")
    }
    if let window = options.window, !isPlainName(window) {
        // The words of the config's own check (S10-7, `config.py`), so one mistake reads the same wherever it's caught (S10-16).
        throw GenError(
            "window-bad",
            "`window` in `live-edit.json` must be the plain name of the window's root view, such as `LibraryView`, not `\(window)`.")
    }
}

// MARK: survey

/// What `survey` prints (plan 10 step 5; step 9's `onboard.py` reads it). Every key is always there; null when unknown.
public struct SurveyReport: Encodable, Sendable {
    public struct Refusal: Encodable, Sendable {
        public var id: String
        public var error: String
    }

    public var ok = true
    public var app: AppStruct?
    public var starts: [AppStart]
    public var scenes: [SceneShape]
    public var appGroups: [HomeFinding]
    public var ownWindows: [OwnWindow]
    /// The index in `scenes` of the window the hook would wrap. Null when there's no window or several and no `window`.
    public var window: Int?
    /// What `all` would refuse with, for these options. Null when it would run.
    public var refusal: Refusal?
    /// The app's `@Model` classes and the structs their properties name (step 7a: whose `default.store` a copy is).
    public var models: [ModelShape] = []
    public var structs: [StructShape] = []
    /// Where the code opens databases, keeps bookmarks or file paths, and names folders of its own (step 9).
    public var stores: [StoreUse] = []
    public var fileRefs: [CodeUse] = []
    public var diskUses: [CodeUse] = []
    public var imports: [CodeUse] = []
    public var files: Int
    public var ms: Int

    enum CodingKeys: String, CodingKey {
        case ok, app, starts, scenes, appGroups, ownWindows, window, refusal, models, structs, stores, fileRefs, diskUses, imports
        case files, ms
    }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(ok, forKey: .ok)
        try c.encode(app, forKey: .app)
        try c.encode(starts, forKey: .starts)
        try c.encode(scenes, forKey: .scenes)
        try c.encode(appGroups, forKey: .appGroups)
        try c.encode(ownWindows, forKey: .ownWindows)
        try c.encode(window, forKey: .window)
        try c.encode(refusal, forKey: .refusal)
        try c.encode(models, forKey: .models)
        try c.encode(structs, forKey: .structs)
        try c.encode(stores, forKey: .stores)
        try c.encode(fileRefs, forKey: .fileRefs)
        try c.encode(diskUses, forKey: .diskUses)
        try c.encode(imports, forKey: .imports)
        try c.encode(files, forKey: .files)
        try c.encode(ms, forKey: .ms)
    }
}

extension CopyPass {
    /// Reads the app's shape from the real folder (`scanInclude` when given), and what `all` would do with it. Writes nothing.
    public func survey(options: GenOptions) throws -> SurveyReport {
        let started = Date()
        let files = try scanFiles(options: options, only: nil)
        var parsed: [(rel: String, tree: SourceFileSyntax)] = []
        for rel in files {
            guard let source = try? String(contentsOf: real.appendingPathComponent(rel), encoding: .utf8) else { continue }
            parsed.append((rel, Parser.parse(source: source)))
        }
        let shape = AppShape.read(parsed, library: options.isLibrary)
        var window: Int? = nil
        var refusal: SurveyReport.Refusal? = nil
        do throws(GenError) {
            try checkDataOptions(options)
            if let plan = try shape.plan(options: options) {
                if parsed.first(where: { $0.rel == plan.file })?.tree.hasError == true { throw appUnreadable(plan.file) }
                if let hook = plan.hook { window = shape.scenes.firstIndex { $0.contentBytes == hook } }
            }
        } catch {
            refusal = SurveyReport.Refusal(id: error.id, error: error.message)
        }
        let models = AppModels.read(parsed)
        let data = DataUses.read(parsed)
        return SurveyReport(
            app: shape.app, starts: shape.starts, scenes: shape.scenes, appGroups: shape.appGroups,
            ownWindows: shape.ownWindows, window: window,
            refusal: refusal, models: models.models, structs: models.structs,
            stores: data.stores.excluding(shape.tools), fileRefs: data.fileRefs,
            diskUses: data.diskUses, imports: data.imports, files: files.count, ms: Int(Date().timeIntervalSince(started) * 1000))
    }
}
