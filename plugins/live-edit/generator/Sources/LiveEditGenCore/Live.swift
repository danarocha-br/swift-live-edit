// The value override's sites (spec 4.2), shared by the generator, which routes them through `__v` (step 15), and the route
// classifier, which may only say "override" for an edit that stays inside one of them. One definition, so the two can't
// disagree. Ported from the spike's Live.swift.
//
//   use sites:  a numeric literal or a token member (`Space.x`) inside an argument of a layout modifier, through ternaries,
//               arithmetic and parentheses, never into a call or a closure:  .padding(.top, __v("K", 16))
//   statics:    `static let x: CGFloat = <expr>` (or untyped, when it is plainly CGFloat) becomes a computed `static var` that
//               reads the override, so a value captured at first use follows its source.
//
// The key is the real file's "Module/File.swift:line:column" of the leaf (or of the initializer), so it is the same before
// and after an edit that only replaces the leaf, and the copy's insertions never move it.
import Foundation
import SwiftOperators
import SwiftSyntax

let liveCalls: Set<String> = ["padding", "frame", "cornerRadius", "opacity", "offset", "lineSpacing", "shadow"]
let liveLabels: Set<String> = ["spacing", "cornerRadius"]

func numberLiteral(_ e: ExprSyntax) -> Bool { e.is(IntegerLiteralExprSyntax.self) || e.is(FloatLiteralExprSyntax.self) }

func tokenMember(_ e: ExprSyntax, _ tokenTypes: Set<String>) -> Bool {
    guard let m = e.as(MemberAccessExprSyntax.self), let base = m.base?.as(DeclReferenceExprSyntax.self) else { return false }
    let type = base.baseName.text
    guard tokenTypes.contains(type) else { return false }
    // When the set also names the type's numeric members (`Type.member`, from the token scan), only those are live: a
    // metrics type's `EdgeInsets` static (a large app main's `ComposerBarMetrics.fadeOutset`) isn't a number. A set of bare
    // type names (the route CLI's `--tokens`) keeps the old rule.
    let prefix = type + "."
    return !tokenTypes.contains(where: { $0.hasPrefix(prefix) }) || tokenTypes.contains(prefix + m.declName.baseName.text)
}

func isLiveLeaf(_ e: ExprSyntax, _ tokenTypes: Set<String>) -> Bool {
    if numberLiteral(e) || tokenMember(e, tokenTypes) { return true }
    if let p = e.as(PrefixOperatorExprSyntax.self), p.operator.text == "-", numberLiteral(p.expression) { return true }
    return false
}

/// Leaves of an argument, on a folded tree: through ternary branches (never the condition), arithmetic and parentheses.
func liveLeaves(_ e: ExprSyntax, _ tokenTypes: Set<String>) -> [ExprSyntax] {
    if isLiveLeaf(e, tokenTypes) { return [e] }
    if let t = e.as(TernaryExprSyntax.self) { return liveLeaves(t.thenExpression, tokenTypes) + liveLeaves(t.elseExpression, tokenTypes) }
    if let i = e.as(InfixOperatorExprSyntax.self), let op = i.operator.as(BinaryOperatorExprSyntax.self),
        ["+", "-", "*", "/"].contains(op.operator.text)
    {
        return liveLeaves(i.leftOperand, tokenTypes) + liveLeaves(i.rightOperand, tokenTypes)
    }
    if let t = e.as(TupleExprSyntax.self), t.elements.count == 1, let only = t.elements.first, only.label == nil {
        return liveLeaves(only.expression, tokenTypes)
    }
    return []
}

public struct LiveSite: Sendable {
    public var key: String
    public var start: Int  // byte offsets in the real source
    public var end: Int
    public var isStatic: Bool
    // For a static: where `let` sits, where `=` sits, and the type to write when the source has none.
    var letOffset = 0
    var equalsOffset = 0
    var addType: String? = nil
    var typeEnd = 0
    var double = false
}

final class LiveSiteFinder: SyntaxVisitor {
    let converter: SourceLocationConverter
    let prefix: String
    let tokenTypes: Set<String>
    var sites: [LiveSite] = []
    private var typeStack: [Set<String>] = []  // statics already known to be CGFloat, per enclosing type

    init(tree: SourceFileSyntax, rel: String, module: String, tokenTypes: Set<String>) {
        converter = SourceLocationConverter(fileName: rel, tree: tree)
        prefix = "\(module)/\((rel as NSString).lastPathComponent)"
        self.tokenTypes = tokenTypes
        super.init(viewMode: .sourceAccurate)
    }

    func key(_ node: some SyntaxProtocol) -> String {
        let l = node.startLocation(converter: converter)
        return "\(prefix):\(l.line):\(l.column)"
    }

    private func add(_ leaf: ExprSyntax) {
        sites.append(
            LiveSite(
                key: key(leaf), start: leaf.positionAfterSkippingLeadingTrivia.utf8Offset,
                end: leaf.endPositionBeforeTrailingTrivia.utf8Offset, isStatic: false))
    }

    override func visit(_ node: FunctionCallExprSyntax) -> SyntaxVisitorContinueKind {
        let name = node.calledExpression.as(MemberAccessExprSyntax.self)?.declName.baseName.text
        for argument in node.arguments {
            let label = argument.label?.text
            if let name, liveCalls.contains(name) {
                liveLeaves(argument.expression, tokenTypes).forEach(add)
            } else if let label, liveLabels.contains(label) {
                liveLeaves(argument.expression, tokenTypes).forEach(add)
            }
        }
        return .visitChildren
    }

    override func visit(_ node: StructDeclSyntax) -> SyntaxVisitorContinueKind { typeStack.append([]); return .visitChildren }
    override func visitPost(_ node: StructDeclSyntax) { typeStack.removeLast() }
    override func visit(_ node: EnumDeclSyntax) -> SyntaxVisitorContinueKind { typeStack.append([]); return .visitChildren }
    override func visitPost(_ node: EnumDeclSyntax) { typeStack.removeLast() }
    override func visit(_ node: ClassDeclSyntax) -> SyntaxVisitorContinueKind { typeStack.append([]); return .visitChildren }
    override func visitPost(_ node: ClassDeclSyntax) { typeStack.removeLast() }
    override func visit(_ node: ExtensionDeclSyntax) -> SyntaxVisitorContinueKind { typeStack.append([]); return .visitChildren }
    override func visitPost(_ node: ExtensionDeclSyntax) { typeStack.removeLast() }

    override func visit(_ node: VariableDeclSyntax) -> SyntaxVisitorContinueKind {
        if let site = routedStatic(node) { sites.append(site) }
        return .visitChildren
    }

    /// Plainly CGFloat: every leaf is a token, a number or a static already known as CGFloat in this type, with one token.
    private func plainlyCGFloat(_ e: ExprSyntax) -> Bool {
        var sawToken = false
        func ok(_ e: ExprSyntax) -> Bool {
            if tokenMember(e, tokenTypes) { sawToken = true; return true }
            if numberLiteral(e) { return true }
            if let r = e.as(DeclReferenceExprSyntax.self) { return typeStack.last?.contains(r.baseName.text) == true }
            if let p = e.as(PrefixOperatorExprSyntax.self), p.operator.text == "-" { return ok(p.expression) }
            if let i = e.as(InfixOperatorExprSyntax.self), let op = i.operator.as(BinaryOperatorExprSyntax.self),
                ["+", "-", "*", "/"].contains(op.operator.text)
            {
                return ok(i.leftOperand) && ok(i.rightOperand)
            }
            if let t = e.as(TupleExprSyntax.self), t.elements.count == 1, let only = t.elements.first { return ok(only.expression) }
            return false
        }
        return ok(e) && sawToken
    }

    func routedStatic(_ node: VariableDeclSyntax) -> LiveSite? {
        guard !typeStack.isEmpty, node.bindingSpecifier.tokenKind == .keyword(.let), node.attributes.isEmpty,
            node.modifiers.contains(where: { $0.name.tokenKind == .keyword(.static) }),
            !node.modifiers.contains(where: { $0.name.tokenKind == .keyword(.lazy) }),
            node.bindings.count == 1, let binding = node.bindings.first, binding.accessorBlock == nil,
            let pattern = binding.pattern.as(IdentifierPatternSyntax.self), let initializer = binding.initializer,
            // An `if` or `switch` expression can't be a function's argument, so it can't go through `__v` (plan 4 step 10:
            // Maccy's `Popup.cornerRadius = if #available(…) { 7 } else { 4 }`). It stays as written.
            !initializer.value.is(IfExprSyntax.self), !initializer.value.is(SwitchExprSyntax.self)
        else { return nil }
        let name = pattern.identifier.text
        var site = LiveSite(
            key: key(initializer.value), start: initializer.value.positionAfterSkippingLeadingTrivia.utf8Offset,
            end: initializer.value.endPositionBeforeTrailingTrivia.utf8Offset, isStatic: true)
        site.letOffset = node.bindingSpecifier.positionAfterSkippingLeadingTrivia.utf8Offset
        site.equalsOffset = initializer.equal.positionAfterSkippingLeadingTrivia.utf8Offset
        if let type = binding.typeAnnotation?.type.trimmedDescription {
            guard type == "CGFloat" || type == "Double" else { return nil }
            site.double = type == "Double"
        } else {
            guard plainlyCGFloat(initializer.value) else { return nil }
            site.addType = ": CGFloat"
            site.typeEnd = pattern.endPositionBeforeTrailingTrivia.utf8Offset
        }
        if !site.double { typeStack[typeStack.count - 1].insert(name) }
        return site
    }
}

/// Sites of one file, on the folded tree (positions are the same: folding keeps every token).
func liveSites(tree: SourceFileSyntax, rel: String, module: String, tokenTypes: Set<String>) -> [LiveSite] {
    let folded = OperatorTable.standardOperators.foldAll(tree) { _ in }.as(SourceFileSyntax.self) ?? tree
    let finder = LiveSiteFinder(tree: folded, rel: rel, module: module, tokenTypes: tokenTypes)
    finder.walk(folded)
    return finder.sites
}

/// The copy's text changes for those sites, as insertions (and same-length or skipped replacements for a static).
func liveInsertions(_ sites: [LiveSite], source: String) -> [Insertion] {
    var out: [Insertion] = []
    for site in sites {
        if site.isStatic {
            // `static let x: CGFloat = 8`  ->  `static var x: CGFloat { __v("K", 8) }`; "let" and "var" have the same length.
            out.append(Insertion(offset: site.letOffset, order: 2, text: "var", skip: 3))
            if let type = site.addType { out.append(Insertion(offset: site.typeEnd, order: 2, text: type)) }
            out.append(Insertion(offset: site.equalsOffset, order: 2, text: "{ \(site.double ? "__vd" : "__v")(\"\(site.key)\",", skip: 1))
            out.append(Insertion(offset: site.end, order: 0, text: ") }"))
        } else {
            out.append(Insertion(offset: site.start, order: 4, text: "__v(\"\(site.key)\", "))
            out.append(Insertion(offset: site.end, order: -1, text: ")"))
        }
    }
    return out
}

/// Numeric token values, `Type.member` -> value, from every type with at least three `static let` members whose value is a
/// number literal, typed `CGFloat` or `Double` or untyped.
func tokenValues(_ trees: [SourceFileSyntax]) -> [String: Double] {
    final class Finder: SyntaxVisitor {
        var byType: [String: [String: Double]] = [:]
        var stack: [String] = []
        init() { super.init(viewMode: .sourceAccurate) }
        override func visit(_ n: EnumDeclSyntax) -> SyntaxVisitorContinueKind { stack.append(n.name.text); return .visitChildren }
        override func visitPost(_ n: EnumDeclSyntax) { stack.removeLast() }
        override func visit(_ n: StructDeclSyntax) -> SyntaxVisitorContinueKind { stack.append(n.name.text); return .visitChildren }
        override func visitPost(_ n: StructDeclSyntax) { stack.removeLast() }
        override func visit(_ n: ExtensionDeclSyntax) -> SyntaxVisitorContinueKind {
            stack.append(n.extendedType.trimmedDescription)
            return .visitChildren
        }
        override func visitPost(_ n: ExtensionDeclSyntax) { stack.removeLast() }
        override func visit(_ n: ClassDeclSyntax) -> SyntaxVisitorContinueKind { .skipChildren }
        override func visit(_ n: VariableDeclSyntax) -> SyntaxVisitorContinueKind {
            guard let type = stack.last, n.bindingSpecifier.tokenKind == .keyword(.let),
                n.modifiers.contains(where: { $0.name.tokenKind == .keyword(.static) })
            else { return .skipChildren }
            for b in n.bindings {
                guard let name = b.pattern.as(IdentifierPatternSyntax.self)?.identifier.text, let value = b.initializer?.value
                else { continue }
                if let t = b.typeAnnotation?.type.trimmedDescription, t != "CGFloat" && t != "Double" { continue }
                var text = value.trimmedDescription.replacingOccurrences(of: "_", with: "")
                var sign = 1.0
                if text.hasPrefix("-") { sign = -1; text.removeFirst() }
                guard numberLiteral(value) || (value.is(PrefixOperatorExprSyntax.self) && Double(text) != nil), let v = Double(text)
                else { continue }
                byType[type, default: [:]][name] = sign * v
            }
            return .skipChildren
        }
    }
    let finder = Finder()
    for tree in trees { finder.walk(tree) }
    var out: [String: Double] = [:]
    for (type, members) in finder.byType where members.count >= 3 {
        for (name, value) in members { out["\(type).\(name)"] = value }
    }
    return out
}
