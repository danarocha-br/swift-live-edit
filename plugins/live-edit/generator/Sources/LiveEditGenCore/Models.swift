import Foundation
import SwiftSyntax

// Plan 10 step 7a: the app's own SwiftData models, read from the code, so the helper can tell whether a copied store is this
// app's (someone else's `default.store`). Only what the code says; the helper turns it into table and column names.
//
// What a store holds, seen in a scratch SwiftData store (17 Dec 2026): one `Z<NAME>` table per root model, with a column
// per stored property; none for a `@Transient`, `@Attribute(.ephemeral)` (written bare) or computed property, or for a to-many relationship; a to-one relationship
// is one column; a Codable struct is flattened into one column per stored property of the struct. So `structs` lists the
// structs a model's property types name, transitively, with their own stored properties. `@Model` doesn't persist a
// property declared inside `#if` (seen: no column, and setting it traps), so a model's `#if` members are left out; a
// struct's are read, since `Codable` encodes them when they're compiled.

/// One stored property, as written: its name and its type (`nil` when the declaration has no type annotation).
public struct ModelProperty: Codable, Sendable, Equatable {
    public var name: String
    public var type: String?

    public init(name: String, type: String?) {
        self.name = name
        self.type = type
    }

    enum CodingKeys: String, CodingKey { case name, type }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(name, forKey: .name)
        try c.encode(type, forKey: .type)
    }
}

/// A `@Model` class: its name, where it is, the first type it inherits from as written (`nil` with none; a protocol such as
/// `Identifiable` too, so the helper counts it as a parent only when it names another model), and its stored properties.
public struct ModelShape: Codable, Sendable, Equatable {
    public var name: String
    public var file: String
    public var line: Int
    public var superclass: String?
    public var properties: [ModelProperty]

    enum CodingKeys: String, CodingKey { case name, file, line, superclass, properties }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(name, forKey: .name)
        try c.encode(file, forKey: .file)
        try c.encode(line, forKey: .line)
        try c.encode(superclass, forKey: .superclass)
        try c.encode(properties, forKey: .properties)
    }
}

/// A struct named by a model's property type, with its stored properties: SwiftData stores it flattened.
public struct StructShape: Codable, Sendable, Equatable {
    public var name: String
    public var file: String
    public var line: Int
    public var properties: [ModelProperty]
}

public struct AppModels: Sendable, Equatable {
    public var models: [ModelShape]
    public var structs: [StructShape]

    /// Reads every `@Model` class in the files (also inside `#if`) and the structs their properties name.
    public static func read(_ files: [(rel: String, tree: SourceFileSyntax)]) -> AppModels {
        var models: [ModelShape] = []
        var structs: [StructShape] = []
        for file in files {
            let finder = ModelFinder(tree: file.tree, rel: file.rel)
            finder.walk(file.tree)
            models += finder.models
            structs += finder.structs
        }
        // Only the structs a model's property names, and the ones those name, in the order first reached.
        var byName: [String: [StructShape]] = [:]
        for s in structs { byName[s.name, default: []].append(s) }
        var named: [StructShape] = []
        var seen: Set<String> = []
        var queue = models.flatMap(\.properties).compactMap(\.type).flatMap(typeNames)
        while !queue.isEmpty {
            let name = queue.removeFirst()
            guard !seen.contains(name), let found = byName[name] else { continue }
            seen.insert(name)
            named += found
            queue += found.flatMap(\.properties).compactMap(\.type).flatMap(typeNames)
        }
        return AppModels(models: models, structs: named)
    }
}

/// The plain type names in a written type: `[Place]?` gives `Place`, `Dictionary<String, Geo.Point>` gives `String`,
/// `Dictionary` and `Point`. Each dotted name counts by its last part, as a nested struct is found by its own name.
func typeNames(_ type: String) -> [String] {
    var names: [String] = []
    var current = ""
    for ch in type {
        if ch.isLetter || ch.isNumber || ch == "_" {
            current.append(ch)
        } else if ch == "." {
            current = ""
        } else {
            if !current.isEmpty { names.append(current) }
            current = ""
        }
    }
    if !current.isEmpty { names.append(current) }
    return names
}

final class ModelFinder: SyntaxVisitor {
    let rel: String
    let converter: SourceLocationConverter
    var models: [ModelShape] = []
    var structs: [StructShape] = []

    init(tree: SourceFileSyntax, rel: String) {
        self.rel = rel
        converter = SourceLocationConverter(fileName: rel, tree: tree)
        super.init(viewMode: .sourceAccurate)
    }

    private func line(_ node: some SyntaxProtocol) -> Int { converter.location(for: node.positionAfterSkippingLeadingTrivia).line }

    override func visit(_ node: ClassDeclSyntax) -> SyntaxVisitorContinueKind {
        if hasAttribute(node.attributes, "Model") {
            models.append(
                ModelShape(
                    name: node.name.text, file: rel, line: line(node.name),
                    superclass: node.inheritanceClause?.inheritedTypes.first?.type.trimmedDescription,
                    properties: storedProperties(node.memberBlock.members, readingIfConfig: false)))
        }
        return .visitChildren
    }

    override func visit(_ node: StructDeclSyntax) -> SyntaxVisitorContinueKind {
        structs.append(
            StructShape(name: node.name.text, file: rel, line: line(node.name), properties: storedProperties(node.memberBlock.members)))
        return .visitChildren
    }
}

/// The stored instance properties of a type's members: no `static` or `class` property, no `@Transient` one, and no
/// computed one (`{ … }` or a `get`). `willSet`/`didSet` keep a property stored. `var a, b: Int` gives both the type.
/// `readingIfConfig`: members inside `#if` count, every branch together (a struct's); else they're left out (a model's).
func storedProperties(_ members: MemberBlockItemListSyntax, readingIfConfig: Bool = true) -> [ModelProperty] {
    var out: [ModelProperty] = []
    for member in members {
        if let clause = member.decl.as(IfConfigDeclSyntax.self) {
            guard readingIfConfig else { continue }
            for branch in clause.clauses {
                if case .decls(let inner) = branch.elements { out += storedProperties(inner) }
            }
            continue
        }
        guard let variable = member.decl.as(VariableDeclSyntax.self) else { continue }
        if variable.modifiers.contains(where: { ["static", "class"].contains($0.name.text) }) { continue }
        if isBare(variable.attributes, "Transient") || isEphemeral(variable.attributes) { continue }
        var pending: [String] = []  // names waiting for the type a later binding gives (`var a, b: Int`)
        for binding in variable.bindings {
            guard let name = binding.pattern.as(IdentifierPatternSyntax.self)?.identifier.text else { continue }
            if let accessors = binding.accessorBlock, isComputed(accessors) { continue }
            if let type = binding.typeAnnotation?.type.trimmedDescription {
                out += (pending + [name]).map { ModelProperty(name: $0, type: type) }
                pending = []
            } else if binding.initializer == nil {
                pending.append(name)
            } else {
                out += (pending + [name]).map { ModelProperty(name: $0, type: nil) }
                pending = []
            }
        }
        out += pending.map { ModelProperty(name: $0, type: nil) }
    }
    return out
}

/// `@<name>` or `@SwiftData.<name>` among `attributes`.
func hasAttribute(_ attributes: AttributeListSyntax, _ name: String) -> Bool {
    attributes.contains { [name, "SwiftData." + name].contains($0.as(AttributeSyntax.self)?.attributeName.trimmedDescription ?? "") }
}

/// `@<name>` written bare. `@Model` reads its members' attributes by how they're spelled: in a scratch store (17 Dec 2026)
/// `@SwiftData.Transient` and `@SwiftData.Attribute(.ephemeral)` were stored, `@Transient` and `@Attribute(.ephemeral)` weren't.
func isBare(_ attributes: AttributeListSyntax, _ name: String) -> Bool {
    attributes.contains { $0.as(AttributeSyntax.self)?.attributeName.trimmedDescription == name }
}

/// `@Attribute(…, .ephemeral, …)`, bare (`isBare`): tracked but not stored, so no column. `.ephemeral` beside another option,
/// and the long `Schema.Attribute.Option.ephemeral`, both left no column (scratch store, 17 Dec 2026).
func isEphemeral(_ attributes: AttributeListSyntax) -> Bool {
    attributes.contains { element in
        guard let attribute = element.as(AttributeSyntax.self),
            attribute.attributeName.trimmedDescription == "Attribute",
            case .argumentList(let arguments) = attribute.arguments
        else { return false }
        return arguments.contains { $0.label == nil && $0.expression.trimmedDescription.hasSuffix(".ephemeral") }
    }
}

private func isComputed(_ block: AccessorBlockSyntax) -> Bool {
    switch block.accessors {
    case .getter: return true
    case .accessors(let list):
        return list.contains { !["willSet", "didSet"].contains($0.accessorSpecifier.text) }
    }
}
