// The closed list of plugin-owned entry-point templates (spec 3.5, 3b.1; plan step 4, 14.4 row 8).
//
// Each entry names a template, the in-clone file, the exact anchor line and arguments. Arguments are identifiers only, and no
// Swift text comes from the config. A template adds text on the anchor's own line, so no line number moves.
import Foundation
import SwiftParser
import SwiftSyntax

public struct EntryPointSpec: Codable, Sendable, Equatable {
    public var template: String
    public var file: String
    public var anchor: String
    public var args: [String: String]

    public init(template: String, file: String, anchor: String, args: [String: String] = [:]) {
        self.template = template
        self.file = file
        self.anchor = anchor
        self.args = args
    }

    enum CodingKeys: String, CodingKey { case template, file, anchor, args }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        template = try c.decode(String.self, forKey: .template)
        file = try c.decode(String.self, forKey: .file)
        anchor = try c.decode(String.self, forKey: .anchor)
        args = try c.decodeIfPresent([String: String].self, forKey: .args) ?? [:]
    }
}

/// The environment variable the data redirect reads (14.4 row 19). Plugin-owned, never in the config.
public let dataDirVariable = "LIVE_EDIT_DATA_DIR"
/// The fixed value a real-data run sets (slice 3). Unused in slice 1, defined now so the line never changes.
public let realDataMarker = "live-edit:real-data"
/// What the app prints before it stops when the redirect variable is missing (`redirect-not-set`, 8.4).
public let redirectNotSetLine = "Data redirect not set: this build won't open a data file without the plugin."
/// The exit status of that stop: EX_CONFIG.
public let redirectNotSetStatus: Int32 = 78
/// A real-data run of an app whose real folder is not the copy's own default path (a sandboxed app whose tagged copy runs
/// unsandboxed, plan 4 step 9): the plugin-built real folder. Read by `dataRedirectInit` only with the marker set.
public let realFolderVariable = "LIVE_EDIT_REAL_FOLDER"
/// The templates that keep the run off the real data. They need no runtime and work in any configuration.
public let redirectTemplates: Set<String> = ["dataRedirect", "dataRedirectInit"]

/// `afterAssign`: right after the anchor line's first ` = ` (a stored property's initializer, plan 4 step 10).
public enum Placement: Sendable { case prefix, suffix, afterAssign }

public struct Template: Sendable {
    public let name: String
    public let required: [String]
    public let optional: [String]
    public let placement: Placement
    /// What the plugin can't do when the anchor is gone, for the refusal sentence.
    public let purpose: String
    let text: @Sendable ([String: String]) -> String
}

/// `^[A-Za-z_][A-Za-z0-9_.]*$`, checked by hand (a `Regex` can't be a global constant in Swift 6).
public func isPlainName(_ value: String) -> Bool {
    guard let first = value.unicodeScalars.first, first == "_" || (first.isASCII && CharacterSet.letters.contains(first))
    else { return false }
    return value.unicodeScalars.allSatisfy { $0.isASCII && ($0 == "_" || $0 == "." || CharacterSet.alphanumerics.contains($0)) }
}

public let templates: [String: Template] = [
    "reload-start": Template(
        name: "reload-start", required: [], optional: [], placement: .prefix, purpose: "start the reload code",
        text: { _ in "LiveEditReload.start(); " }),
    "attach-window": Template(
        name: "attach-window", required: ["window"], optional: ["tabs", "tabType", "open", "openWith"], placement: .suffix,
        purpose: "attach the inspector to the window",
        text: { a in
            var s = "; LiveEditInspector.shared.attach(to: \(a["window"]!))"
            if let tabs = a["tabs"], let type = a["tabType"] {
                s += "; LiveEditInspector.shared.readTab = { \"\\(\(tabs).selected)\" }"
                s += "; LiveEditInspector.shared.selectTab = { name in \(type).allCases.first { \"\\($0)\" == name }.map { \(tabs).select($0) } }"
            }
            if let open = a["open"] {
                let arg = a["openWith"].map { ".\($0)" } ?? ""
                s += "; LiveEditInspector.shared.openAtLaunch { [weak self] in self?.\(open)(\(arg)) }"
            }
            return s
        }),
    "hold-keep-open": Template(
        name: "hold-keep-open", required: [], optional: [], placement: .suffix, purpose: "keep the window open while you edit",
        text: { _ in " if LiveEditInspector.keepsOpen { return };" }),
    "root-id": Template(
        name: "root-id", required: [], optional: [], placement: .prefix, purpose: "reset the view tree",
        text: { _ in ".id(LiveEditRedraw.rootID).modifier(LiveEditRoot())" }),
    "dataRedirect": Template(
        name: "dataRedirect", required: ["case", "fileName"], optional: [], placement: .suffix,
        purpose: "keep this run off your real data",
        text: { a in
            " if self == .\(a["case"]!) { guard let __leDir = ProcessInfo.processInfo.environment[\"\(dataDirVariable)\"] else {"
                + " print(\"\(redirectNotSetLine)\"); fflush(stdout); exit(\(redirectNotSetStatus)) };"
                + " if __leDir != \"\(realDataMarker)\" { return URL(fileURLWithPath: __leDir).appending(path: \(a["fileName"]!)) } };"
        }),
    // A data file held in a stored property, `let url = <expression>` (Maccy's `Storage.url`; plan 4 step 10). The redirect
    // goes in front of the app's own expression as `{…}() ?? `, so nothing else on the line changes. `file` is the config's
    // checked `data.file` (the plugin refuses any other value), written as a string literal.
    "dataRedirectInit": Template(
        name: "dataRedirectInit", required: ["file"], optional: [], placement: .afterAssign,
        purpose: "keep this run off your real data",
        text: { a in
            "{ () -> URL? in guard let __leDir = ProcessInfo.processInfo.environment[\"\(dataDirVariable)\"] else {"
                + " print(\"\(redirectNotSetLine)\"); fflush(stdout); exit(\(redirectNotSetStatus)) };"
                + " if __leDir == \"\(realDataMarker)\" { guard let __leReal = ProcessInfo.processInfo.environment[\"\(realFolderVariable)\"] else {"
                + " print(\"\(redirectNotSetLine)\"); fflush(stdout); exit(\(redirectNotSetStatus)) };"
                + " return URL(fileURLWithPath: __leReal).appending(path: \"\(a["file"]!)\") };"
                + " return URL(fileURLWithPath: __leDir).appending(path: \"\(a["file"]!)\") }() ?? "
        }),
]

/// Checks an entry against its template: known template, known arguments, identifier values, and the arguments that go
/// together. The anchor itself is checked against the file in `applyEntryPoints`.
public func validate(_ entry: EntryPointSpec) throws(GenError) {
    guard let template = templates[entry.template] else {
        throw GenError("entry-unknown-template", "`\(entry.template)` isn't an entry-point template I know.")
    }
    for name in template.required where entry.args[name] == nil {
        throw GenError("entry-bad-args", "The `\(entry.template)` entry needs `\(name)`.")
    }
    for (name, value) in entry.args {
        guard template.required.contains(name) || template.optional.contains(name) else {
            throw GenError("entry-bad-args", "The `\(entry.template)` entry has an argument `\(name)` I don't know.")
        }
        guard isPlainName(value) else {
            throw GenError("entry-bad-args", "The `\(entry.template)` argument `\(name)` must be a plain name, not `\(value)`.")
        }
    }
    if (entry.args["tabs"] == nil) != (entry.args["tabType"] == nil) {
        throw GenError("entry-bad-args", "The `attach-window` entry needs `tabs` and `tabType` together.")
    }
    if entry.args["openWith"] != nil, entry.args["open"] == nil {
        throw GenError("entry-bad-args", "The `attach-window` entry has `openWith` without `open`.")
    }
    let anchor = entry.anchor.trimmingCharacters(in: .whitespaces)
    if anchor.isEmpty || anchor.contains("\n") {
        throw GenError("entry-bad-anchor", "The `\(entry.template)` anchor must be one non-empty line.")
    }
    if entry.template == "root-id", !anchor.hasPrefix(".") {
        throw GenError("entry-bad-anchor", "The `root-id` anchor must be a modifier line, starting with `.`.")
    }
    if entry.template == "dataRedirectInit", !anchor.contains(" = ") {
        throw GenError("entry-bad-anchor", "The `dataRedirectInit` anchor must be a stored property's line with ` = `.")
    }
}

public func anchorChanged(_ entry: EntryPointSpec) -> GenError {
    let template = templates[entry.template]
    let purpose = template?.purpose ?? "start live-edit"
    return GenError(
        redirectTemplates.contains(entry.template) ? "redirect-anchor-changed" : "anchor-changed",
        "The line `\(entry.anchor.trimmingCharacters(in: .whitespaces))` in `\(entry.file)` isn't there any more, so I can't \(purpose). Nothing was started. Update the `\(entry.template)` entry in `live-edit.json`."
    )
}

/// The 0-based line of the anchor in `source`: exactly one line whose trimmed text equals the trimmed anchor.
public func anchorLine(_ entry: EntryPointSpec, in source: String) throws(GenError) -> Int {
    let anchor = entry.anchor.trimmingCharacters(in: .whitespaces)
    let lines = source.split(separator: "\n", omittingEmptySubsequences: false)
    let hits = lines.indices.filter { lines[$0].trimmingCharacters(in: .whitespaces) == anchor }
    guard hits.count == 1 else { throw anchorChanged(entry) }
    return hits[0]
}

/// Applies `entries` (all for this file) to the tagged text. `original` is the real file, where the anchor is looked up.
func applyEntryPoints(_ entries: [EntryPointSpec], to text: String, original: String, runtimeModule: String?) throws -> String {
    guard !entries.isEmpty else { return text }
    var lines = text.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
    for entry in entries {
        try validate(entry)
        let index = try anchorLine(entry, in: original)
        let anchor = entry.anchor.trimmingCharacters(in: .whitespaces)
        guard index < lines.count, let range = lines[index].range(of: anchor) else { throw anchorChanged(entry) }
        let template = templates[entry.template]!
        let insert = template.text(entry.args)
        switch template.placement {
        case .prefix: lines[index].insert(contentsOf: insert, at: range.lowerBound)
        case .suffix: lines[index].insert(contentsOf: insert, at: range.upperBound)
        case .afterAssign:
            guard let assign = lines[index].range(of: " = ", range: range) else { throw anchorChanged(entry) }
            lines[index].insert(contentsOf: insert, at: assign.upperBound)
        }
    }
    // A getter whose body is one expression returns it implicitly. Once `dataRedirect` adds statements on the anchor's
    // line, that body needs an explicit `return`, added on the expression's own line (no line moves).
    if entries.contains(where: { $0.template == "dataRedirect" }) {
        for line in implicitReturnLines(in: original, anchoredAt: entries.compactMap { try? anchorLine($0, in: original) })
        where line < lines.count {
            let indent = lines[line].prefix { $0 == " " || $0 == "\t" }
            lines[line] = indent + "return " + lines[line].dropFirst(indent.count)
        }
    }
    // The runtime's types must be visible in the file: add the import on the first import line, so no line moves.
    let needsRuntime = entries.contains { !redirectTemplates.contains($0.template) }
    if needsRuntime, let runtime = runtimeModule, !lines.contains(where: { $0.hasPrefix("import \(runtime)") }),
        let first = lines.firstIndex(where: { $0.hasPrefix("import ") })
    {
        lines[first] += "; import \(runtime)"
    }
    return lines.joined(separator: "\n")
}

/// 0-based lines where a getter or accessor body that opens on one of `anchored` lines holds a single expression with no
/// `return`, and that expression starts its line.
func implicitReturnLines(in source: String, anchoredAt anchored: [Int]) -> [Int] {
    let tree = Parser.parse(source: source)
    let converter = SourceLocationConverter(fileName: "", tree: tree)
    let wanted = Set(anchored.map { $0 + 1 })
    var out: Set<Int> = []
    final class Finder: SyntaxVisitor {
        var bodies: [(TokenSyntax, CodeBlockItemListSyntax)] = []
        init() { super.init(viewMode: .sourceAccurate) }
        override func visit(_ node: AccessorBlockSyntax) -> SyntaxVisitorContinueKind {
            switch node.accessors {
            case .getter(let items): bodies.append((node.leftBrace, items))
            case .accessors(let list):
                for a in list where a.accessorSpecifier.text == "get" {
                    if let body = a.body { bodies.append((body.leftBrace, body.statements)) }
                }
            }
            return .visitChildren
        }
    }
    let finder = Finder()
    finder.walk(tree)
    for (brace, items) in finder.bodies where wanted.contains(converter.location(for: brace.positionAfterSkippingLeadingTrivia).line) {
        guard items.count == 1, let expr = items.first?.item.as(ExprSyntax.self) else { continue }
        let at = converter.location(for: expr.positionAfterSkippingLeadingTrivia)
        let lineText = source.split(separator: "\n", omittingEmptySubsequences: false)[at.line - 1]
        let indent = lineText.prefix { $0 == " " || $0 == "\t" }.utf8.count
        if at.column == indent + 1 { out.insert(at.line - 1) }
    }
    return out.sorted()
}
