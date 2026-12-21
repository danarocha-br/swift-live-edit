// The tagger and the body wrappers (spec 4.7, 2.6). Ported from the spikes.
// Every insertion goes on an existing line, so the copy keeps the real file's line numbers.
import Foundation
import SwiftSyntax

/// One tagged view expression, as the manifest records it.
public struct Entry: Codable, Sendable, Equatable {
    public var key: String
    public var path: String
    public var line: Int
    public var column: Int
    public var name: String
    public var enclosing: String
    public var excerpt: String
    public var modifiers: [String]
    public var clips: Bool
    public var decoration: Bool
}

/// Text inserted into a file at a byte offset.
struct Insertion {
    let offset: Int
    /// At one offset: 0 tag close, 1 body close, 2 body open, 3 tag open.
    let order: Int
    let text: String
    /// Bytes of the source this insertion replaces.
    var skip = 0
}

/// Effects that move what's drawn without moving the layout rectangle. A tag outside one reports the unmoved rectangle,
/// so the chain gets a second tag just inside the trailing run of them.
let renderEffects: Set<String> = [
    "offset", "scaleEffect", "rotationEffect", "rotation3DEffect", "transformEffect", "projectionEffect", "visualEffect",
    "geometryEffect",
]

/// After one of these, the tag's rectangle is laid out again around the effect, so it is true as it stands.
let layoutModifiers: Set<String> = [
    "frame", "padding", "fixedSize", "aspectRatio", "position", "layoutPriority", "ignoresSafeArea", "safeAreaPadding",
    "containerRelativeFrame", "scaledToFit", "scaledToFill", "alignmentGuide",
]

let shapes: Set<String> = [
    "RoundedRectangle", "Rectangle", "Capsule", "Circle", "Ellipse", "Color", "UnevenRoundedRectangle", "ContainerRelativeShape",
    "Path", "LinearGradient", "RadialGradient", "AngularGradient",
]

/// Modifiers whose closure builds views. Custom ones with a @ViewBuilder parameter are found by `BuilderParams`.
public let builtinViewModifiers: Set<String> = [
    "overlay", "background", "mask", "safeAreaInset", "safeAreaBar", "contextMenu", "popover", "sheet", "alert",
    "confirmationDialog", "toolbar", "overlayPreferenceValue", "backgroundPreferenceValue", "fullScreenCover", "inspector",
]

/// Uppercase callees whose closures are never view builders.
let notViews: Set<String> = [
    "Task", "Binding", "Canvas", "Timer", "AsyncStream", "AsyncThrowingStream", "Array", "Set", "Dictionary", "Result",
    "Transaction", "Animation", "DispatchWorkItem", "NSHostingView", "NSHostingController",
]

/// First pass: functions with a `@ViewBuilder` parameter are view modifiers too.
final class BuilderParams: SyntaxVisitor {
    var names: Set<String> = []
    init() { super.init(viewMode: .sourceAccurate) }
    override func visit(_ node: FunctionDeclSyntax) -> SyntaxVisitorContinueKind {
        if node.signature.parameterClause.parameters.contains(where: { $0.description.contains("@ViewBuilder") }) {
            names.insert(node.name.text)
        }
        return .visitChildren
    }
}

final class Tagger: SyntaxVisitor {
    let file: String
    let module: String
    let converter: SourceLocationConverter
    let viewModifiers: Set<String>
    var insertions: [Insertion] = []
    var entries: [Entry] = []
    var splits = 0
    private var seen: Set<Int> = []
    /// The modules the file imports. A view named through one of them whose name is also a SwiftUI type (`Settings.Container`,
    /// from the package `Settings`) isn't wrapped: inside `__src(…)` the name resolves to SwiftUI's type (plan 4 step 10).
    /// `FeatureCalendar.TimelineView` or `SwiftUI.TimelineView` are wrapped as before.
    let importedModules: Set<String>

    init(tree: SourceFileSyntax, file: String, module: String, viewModifiers: Set<String>, importedModules: Set<String> = []) {
        self.file = file
        self.module = module
        self.viewModifiers = viewModifiers
        self.importedModules = importedModules
        converter = SourceLocationConverter(fileName: file, tree: tree)
        super.init(viewMode: .sourceAccurate)
    }

    private func isViewType(_ type: TypeSyntax?) -> Bool { type?.trimmedDescription == "some View" }

    private func hasViewBuilder(_ attributes: AttributeListSyntax) -> Bool {
        attributes.contains { $0.trimmedDescription.hasPrefix("@ViewBuilder") }
    }

    override func visit(_ node: VariableDeclSyntax) -> SyntaxVisitorContinueKind {
        for binding in node.bindings {
            guard isViewType(binding.typeAnnotation?.type) || hasViewBuilder(node.attributes),
                let accessors = binding.accessorBlock?.accessors
            else { continue }
            switch accessors {
            case .getter(let items): block(items)
            case .accessors(let list):
                for accessor in list where accessor.accessorSpecifier.text == "get" {
                    if let body = accessor.body { block(body.statements) }
                }
            }
        }
        return .visitChildren
    }

    override func visit(_ node: FunctionDeclSyntax) -> SyntaxVisitorContinueKind {
        if isViewType(node.signature.returnClause?.type) || hasViewBuilder(node.attributes), let body = node.body {
            block(body.statements)
        }
        return .visitChildren
    }

    /// Tags the view expressions of one builder block.
    private func block(_ items: CodeBlockItemListSyntax) {
        for item in items {
            switch item.item {
            case .expr(let expr): statement(expr)
            case .stmt(let stmt):
                if let ret = stmt.as(ReturnStmtSyntax.self), let expr = ret.expression {
                    statement(expr)
                } else if let exprStmt = stmt.as(ExpressionStmtSyntax.self) {
                    statement(exprStmt.expression)
                }
            case .decl(let decl):
                if let variable = decl.as(VariableDeclSyntax.self) {
                    scan(Syntax(variable))
                } else if let config = decl.as(IfConfigDeclSyntax.self) {
                    for clause in config.clauses {
                        if case .statements(let items)? = clause.elements { block(items) }
                    }
                }
            }
        }
    }

    private func statement(_ expr: ExprSyntax) {
        if let ifExpr = expr.as(IfExprSyntax.self) {
            ifBranches(ifExpr)
            return
        }
        if let switchExpr = expr.as(SwitchExprSyntax.self) {
            for caseItem in switchExpr.cases {
                if case .switchCase(let c) = caseItem { block(c.statements) }
            }
            return
        }
        if canTag(expr) { tag(expr) }
        scan(Syntax(expr))
    }

    private func ifBranches(_ node: IfExprSyntax) {
        block(node.body.statements)
        switch node.elseBody {
        case .ifExpr(let next)?: ifBranches(next)
        case .codeBlock(let code)?: block(code.statements)
        case nil: break
        }
    }

    private func canTag(_ expr: ExprSyntax) -> Bool {
        if expr.is(TryExprSyntax.self) || expr.is(AwaitExprSyntax.self) || expr.is(ClosureExprSyntax.self)
            || expr.is(NilLiteralExprSyntax.self) || expr.is(BooleanLiteralExprSyntax.self)
        {
            return false
        }
        if let sequence = expr.as(SequenceExprSyntax.self) {
            if sequence.elements.contains(where: {
                $0.is(AssignmentExprSyntax.self) || $0.is(TryExprSyntax.self) || $0.is(AwaitExprSyntax.self)
            }) {
                return false
            }
            if let first = sequence.elements.first, !canTag(first) { return false }
        }
        guard let bottom = root(expr) else { return false }
        if let ref = bottom.as(DeclReferenceExprSyntax.self), bottom.id != expr.id, importedModules.contains(ref.baseName.text),
            swiftUITypeNames.contains(ref.baseName.text)
        {
            return false  // `Settings.Container` with `import Settings`: also SwiftUI's `Settings` (plan 4 step 10)
        }
        return true
    }

    /// The expression at the bottom of a modifier chain, or nil for an implicit member, which can't be wrapped.
    private func root(_ expr: ExprSyntax) -> ExprSyntax? {
        var current = expr
        while true {
            if let call = current.as(FunctionCallExprSyntax.self) {
                current = call.calledExpression
            } else if let member = current.as(MemberAccessExprSyntax.self) {
                guard let base = member.base else { return nil }
                current = base
            } else if let optional = current.as(OptionalChainingExprSyntax.self) {
                current = optional.expression
            } else if let force = current.as(ForceUnwrapExprSyntax.self) {
                current = force.expression
            } else if let subscriptCall = current.as(SubscriptCallExprSyntax.self) {
                current = subscriptCall.calledExpression
            } else {
                return current
            }
        }
    }

    private func tag(_ expr: ExprSyntax) {
        let start = expr.positionAfterSkippingLeadingTrivia.utf8Offset
        guard seen.insert(start).inserted else { return }
        let end = expr.endPositionBeforeTrailingTrivia.utf8Offset
        let location = converter.location(for: expr.positionAfterSkippingLeadingTrivia)
        let close = ", \"\\(#fileID):\(location.line):\(location.column)\")"
        insertions.append(Insertion(offset: start, order: 3, text: "__src("))
        insertions.append(Insertion(offset: closeOffset(expr, end), order: 0, text: close))
        if let inside = insideRenderEffects(expr) {
            insertions.append(Insertion(offset: start, order: 3, text: "__src("))
            insertions.append(
                Insertion(offset: closeOffset(inside, inside.endPositionBeforeTrailingTrivia.utf8Offset), order: 0, text: close))
            splits += 1
        }
        let (name, modifiers) = describe(expr)
        let excerpt = expr.trimmedDescription.split(separator: "\n").map { $0.trimmingCharacters(in: .whitespaces) }
            .joined(separator: " ")
        entries.append(
            Entry(
                key: "\(module)/\((file as NSString).lastPathComponent):\(location.line):\(location.column)", path: file,
                line: location.line, column: location.column, name: name, enclosing: enclosing(Syntax(expr)),
                excerpt: String(excerpt.prefix(160)), modifiers: modifiers,
                clips: name == "ScrollView" || name == "List" || modifiers.contains { $0.hasPrefix(".clip") },
                decoration: shapes.contains(name)))
    }

    /// A closing tag can't follow `#endif` on its line, so it goes before the next token, which is on a later line.
    private func closeOffset(_ expr: ExprSyntax, _ end: Int) -> Int {
        guard let last = expr.lastToken(viewMode: .sourceAccurate), last.tokenKind == .poundEndif,
            let next = last.nextToken(viewMode: .sourceAccurate)
        else { return end }
        return next.positionAfterSkippingLeadingTrivia.utf8Offset
    }

    /// What the first render effect of the chain's trailing run applies to, or nil if the chain has no such run.
    private func insideRenderEffects(_ expr: ExprSyntax) -> ExprSyntax? {
        var found: ExprSyntax?
        var current = expr
        while let call = current.as(FunctionCallExprSyntax.self), let member = call.calledExpression.as(MemberAccessExprSyntax.self),
            let base = member.base
        {
            let name = member.declName.baseName.text
            if layoutModifiers.contains(name) { break }
            if renderEffects.contains(name) { found = base }
            current = base
        }
        return found
    }

    private func enclosing(_ node: Syntax) -> String {
        var member: String?
        var types: [String] = []
        var current = node.parent
        while let parent = current {
            if member == nil {
                if let f = parent.as(FunctionDeclSyntax.self) { member = f.name.text }
                if let v = parent.as(VariableDeclSyntax.self), let b = v.bindings.first { member = b.pattern.trimmedDescription }
            }
            if let t = parent.as(StructDeclSyntax.self) { types.insert(t.name.text, at: 0) }
            if let t = parent.as(ClassDeclSyntax.self) { types.insert(t.name.text, at: 0) }
            if let t = parent.as(EnumDeclSyntax.self) { types.insert(t.name.text, at: 0) }
            if let t = parent.as(ExtensionDeclSyntax.self) { types.insert(t.extendedType.trimmedDescription, at: 0) }
            current = parent.parent
        }
        return (types + [member ?? "?"]).joined(separator: ".")
    }

    /// Finds the closures in `node` that build views, without entering the ones that don't.
    private func scan(_ node: Syntax) {
        if let call = node.as(FunctionCallExprSyntax.self) {
            handle(call)
            scan(Syntax(call.calledExpression))
            for argument in call.arguments where !argument.expression.is(ClosureExprSyntax.self) {
                scan(Syntax(argument.expression))
            }
            return
        }
        if node.is(ClosureExprSyntax.self) { return }
        for child in node.children(viewMode: .sourceAccurate) { scan(child) }
    }

    private func handle(_ call: FunctionCallExprSyntax) {
        let callee = calleeName(call)
        guard let first = callee.first else { return }
        guard (first.isUppercase && !notViews.contains(callee)) || viewModifiers.contains(callee) else { return }
        if let trailing = call.trailingClosure {
            let hasAction = call.arguments.contains { $0.label?.text == "action" }
            if callee != "Button" || hasAction { block(trailing.statements) }
        }
        for extra in call.additionalTrailingClosures where !["action", "onDismiss"].contains(extra.label.text) {
            block(extra.closure.statements)
        }
        for argument in call.arguments {
            guard let closure = argument.expression.as(ClosureExprSyntax.self) else { continue }
            if ["label", "content", "header", "footer", "icon", "title"].contains(argument.label?.text ?? "") {
                block(closure.statements)
            }
        }
    }

    private func calleeName(_ call: FunctionCallExprSyntax) -> String {
        if let member = call.calledExpression.as(MemberAccessExprSyntax.self) { return member.declName.baseName.text }
        if let ref = call.calledExpression.as(DeclReferenceExprSyntax.self) { return ref.baseName.text }
        return call.calledExpression.trimmedDescription.split(separator: "<").first.map(String.init) ?? ""
    }
}

/// The view name and the manifest's wording of the modifier list. A `#if … #endif` that follows a call is stepped into the
/// way Fields do (`fieldChain`), so `InboxView(…)` then `#if DEBUG .contextMenu… #endif` is named `InboxView`, not by its
/// whole source (slice 9 step 4, #37 Q5). The modifiers inside the `#if` are left out, as in Fields.
func describe(_ expr: ExprSyntax) -> (String, [String]) {
    let (root, modifiers) = fieldChain(of: expr)
    let words = modifierWords(modifiers)
    if let call = root.as(FunctionCallExprSyntax.self) { return (call.calledExpression.trimmedDescription, words) }
    if let sequence = root.as(SequenceExprSyntax.self) { return (String(sequence.trimmedDescription.prefix(40)), words) }
    return (root.trimmedDescription, words)
}

struct Modifier {
    let call: FunctionCallExprSyntax
    let name: String
}

func chain(of expr: ExprSyntax) -> (root: ExprSyntax, modifiers: [Modifier]) {
    var modifiers: [Modifier] = []
    var current = expr
    while let call = current.as(FunctionCallExprSyntax.self), let member = call.calledExpression.as(MemberAccessExprSyntax.self),
        let base = member.base
    {
        modifiers.insert(Modifier(call: call, name: member.declName.baseName.text), at: 0)
        current = base
    }
    return (current, modifiers)
}

/// The manifest's own wording of a modifier list, so the panel reads the same after an edit as before it.
func modifierWords(_ modifiers: [Modifier]) -> [String] {
    modifiers.map { modifier in
        let args = modifier.call.arguments.trimmedDescription.split(separator: "\n")
            .map { $0.trimmingCharacters(in: .whitespaces) }.joined(separator: " ")
        let closure = modifier.call.trailingClosure == nil ? "" : " { … }"
        return ".\(modifier.name)(\(args.prefix(70)))\(closure)"
    }
}

/// `__body { … }` around every `some View` getter and function, and `__bodyOne` where a `body` has exactly one child.
final class Wrappers: SyntaxVisitor {
    var insertions: [Insertion] = []
    var one = 0
    var any = 0
    private let many: Set<String> = ["ForEach", "Group", "Section", "TupleView", "EmptyView", "content", "label"]
    init() { super.init(viewMode: .sourceAccurate) }

    private func isSomeView(_ type: TypeSyntax?) -> Bool { type?.trimmedDescription == "some View" }

    private func root(_ expression: ExprSyntax) -> String {
        var current = expression
        while true {
            if let call = current.as(FunctionCallExprSyntax.self) {
                current = call.calledExpression
                continue
            }
            if let member = current.as(MemberAccessExprSyntax.self), let base = member.base {
                current = base
                continue
            }
            return current.trimmedDescription
        }
    }

    /// One statement that can promise exactly one child: not an `if`/`switch`, and not rooted in a view that yields many.
    private func singleChild(_ items: CodeBlockItemListSyntax) -> Bool {
        guard items.count == 1, let item = items.first?.item.as(ExprSyntax.self) else { return false }
        return !item.is(IfExprSyntax.self) && !item.is(SwitchExprSyntax.self) && !many.contains(root(item))
    }

    private func wrap(open: TokenSyntax, close: TokenSyntax, adaptor: Bool) {
        if adaptor { one += 1 } else { any += 1 }
        insertions.append(
            Insertion(offset: open.endPositionBeforeTrailingTrivia.utf8Offset, order: 2, text: adaptor ? " __bodyOne {" : " __body {"))
        insertions.append(Insertion(offset: close.positionAfterSkippingLeadingTrivia.utf8Offset, order: 1, text: "} "))
    }

    override func visit(_ node: VariableDeclSyntax) -> SyntaxVisitorContinueKind {
        for binding in node.bindings where isSomeView(binding.typeAnnotation?.type) {
            guard let block = binding.accessorBlock else { continue }
            switch block.accessors {
            case .getter(let items):
                let named = binding.pattern.trimmedDescription == "body"
                wrap(open: block.leftBrace, close: block.rightBrace, adaptor: named && singleChild(items))
            case .accessors(let list):
                for accessor in list where accessor.accessorSpecifier.text == "get" {
                    if let body = accessor.body { wrap(open: body.leftBrace, close: body.rightBrace, adaptor: false) }
                }
            }
        }
        return .visitChildren
    }

    override func visit(_ node: FunctionDeclSyntax) -> SyntaxVisitorContinueKind {
        if isSomeView(node.signature.returnClause?.type), let body = node.body {
            wrap(open: body.leftBrace, close: body.rightBrace, adaptor: false)
        }
        return .visitChildren
    }
}

/// SwiftUI type names a package module might also be called [mine]: the base of a module-qualified view that may resolve to
/// SwiftUI's type instead of the module once wrapped.
let swiftUITypeNames: Set<String> = [
    "App", "Button", "Canvas", "Color", "Divider", "Font", "Form", "Gauge", "Grid", "Group", "Image", "Label", "Layout",
    "Link", "List", "Menu", "Path", "Picker", "Scene", "Section", "Settings", "Shape", "Slider", "Spacer", "Stepper", "Table",
    "Text", "TextField", "Toggle", "View", "Window", "WindowGroup",
]
