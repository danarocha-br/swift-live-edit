// One file in, the compiler's input out (spec 4.7 rules 1 to 6, 10). Nothing here writes to the real tree.
import Foundation
import SwiftParser
import SwiftSyntax

/// What the helper tells the generator, written from `live-edit.json` (plan step 4). Values are paths and names only.
public struct GenOptions: Codable, Sendable {
    /// Globs (relative to the clone) of Swift files to tag. Nil means the default scope: every Swift file outside tests.
    public var tagInclude: [String]?
    public var tagExclude: [String]
    /// The module name of files that are not under a SwiftPM `Sources/<Module>/` folder (the app target).
    public var appModule: String
    /// Where `__src` and `__body` live. Nil: derived (see `deriveRuntime`).
    public var runtimeModule: String?
    /// Gitignored files the build needs, copied through as they are.
    public var copyExtra: [String]
    /// The folder of runtime Swift files to drop into the runtime module's folder in the copy. Nil: none.
    public var runtimeSource: String?
    public var entryPoints: [EntryPointSpec]
    /// Globs of the app target and local packages, for the data-path scan. Nil: every Swift file outside tests.
    public var scanInclude: [String]?
    /// Globs of the code the app is built from, when that differs from `scanInclude`: only its databases are the app's.
    public var storeInclude: [String]?
    /// Globs of the local packages' sources: their `@main` types and `main.swift` files aren't where the app starts.
    public var packages: [String]?
    /// The declared data folder and file (`data.folder`, `data.file`). Nil: `"data": "none"`.
    public var data: DataNames?
    /// `data.redirect`: `"home"` runs the app on a private home folder, behind the guard (plan 10 step 5). Nil: the
    /// `dataRedirect` entries keep the run off the real data, as before.
    public var redirect: Redirect?
    /// `window`: the root view's type name of the window to hook, when the app has several (plan 10 §2).
    public var window: String?
    /// The value override (spec 4.2): layout numbers and tokens in tagged files go through `__v`, so a drag shows at once.
    public var liveOverride: Bool = false
    /// An app with no local SwiftPM module (plan 4 step 10): the app target's folder, in the clone, where the runtime goes
    /// (`<folder>/LiveEditRuntime`) when the app target is the only module with views. The copy's project gets the files.
    public var runtimeAppFolder: String?

    public init(
        tagInclude: [String]? = nil, tagExclude: [String] = [], appModule: String = "App", runtimeModule: String? = nil,
        copyExtra: [String] = [], runtimeSource: String? = nil, entryPoints: [EntryPointSpec] = [],
        scanInclude: [String]? = nil, data: DataNames? = nil, redirect: Redirect? = nil, window: String? = nil,
        packages: [String]? = nil, storeInclude: [String]? = nil
    ) {
        self.packages = packages
        self.redirect = redirect
        self.window = window
        self.scanInclude = scanInclude
        self.storeInclude = storeInclude
        self.data = data
        self.tagInclude = tagInclude
        self.tagExclude = tagExclude
        self.appModule = appModule
        self.runtimeModule = runtimeModule
        self.copyExtra = copyExtra
        self.runtimeSource = runtimeSource
        self.entryPoints = entryPoints
    }

    enum CodingKeys: String, CodingKey {
        case tagInclude, tagExclude, appModule, runtimeModule, copyExtra, runtimeSource, entryPoints, scanInclude, data
        case liveOverride, runtimeAppFolder, redirect, window, packages, storeInclude
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        tagInclude = try c.decodeIfPresent([String].self, forKey: .tagInclude)
        tagExclude = try c.decodeIfPresent([String].self, forKey: .tagExclude) ?? []
        appModule = try c.decodeIfPresent(String.self, forKey: .appModule) ?? "App"
        runtimeModule = try c.decodeIfPresent(String.self, forKey: .runtimeModule)
        copyExtra = try c.decodeIfPresent([String].self, forKey: .copyExtra) ?? []
        runtimeSource = try c.decodeIfPresent(String.self, forKey: .runtimeSource)
        entryPoints = try c.decodeIfPresent([EntryPointSpec].self, forKey: .entryPoints) ?? []
        scanInclude = try c.decodeIfPresent([String].self, forKey: .scanInclude)
        storeInclude = try c.decodeIfPresent([String].self, forKey: .storeInclude)
        data = try c.decodeIfPresent(DataNames.self, forKey: .data)
        liveOverride = try c.decodeIfPresent(Bool.self, forKey: .liveOverride) ?? false
        runtimeAppFolder = try c.decodeIfPresent(String.self, forKey: .runtimeAppFolder)
        redirect = try c.decodeIfPresent(Redirect.self, forKey: .redirect)
        window = try c.decodeIfPresent(String.self, forKey: .window)
        packages = try c.decodeIfPresent([String].self, forKey: .packages)
    }
}

// MARK: Scope

/// A path is test code when one of its folders is named like a test target.
public func isTestPath(_ rel: String) -> Bool {
    let parts = rel.split(separator: "/").dropLast()
    return parts.contains { part in
        let p = part.lowercased()
        return p.hasSuffix("tests") || p == ".build"
    }
}

/// `*` and `?` match within one path component; `**` matches any number of components.
public func globMatch(_ pattern: String, _ path: String) -> Bool {
    func match(_ p: ArraySlice<Substring>, _ s: ArraySlice<Substring>) -> Bool {
        guard let head = p.first else { return s.isEmpty }
        if head == "**" {
            var rest = s
            while true {
                if match(p.dropFirst(), rest) { return true }
                guard !rest.isEmpty else { return false }
                rest = rest.dropFirst()
            }
        }
        guard let first = s.first, fnmatch(String(head), String(first), 0) == 0 else { return false }
        return match(p.dropFirst(), s.dropFirst())
    }
    let p = pattern.split(separator: "/", omittingEmptySubsequences: true)
    let s = path.split(separator: "/", omittingEmptySubsequences: true)
    return match(p[...], s[...])
}

extension GenOptions {
    /// Swift source the copy rewrites at all (private to internal): every Swift file outside tests.
    func isSource(_ rel: String) -> Bool { rel.hasSuffix(".swift") && !isTestPath(rel) }

    /// Swift source the scan reads, and the app's shape is read from: `scanInclude` when given.
    func isScanned(_ rel: String) -> Bool {
        guard isSource(rel) else { return false }
        return scanInclude.map { $0.contains { globMatch($0, rel) } } ?? true
    }

    /// A file the app is built from: any of them without `storeInclude`.
    func isBuilt(_ rel: String) -> Bool { storeInclude.map { $0.contains { globMatch($0, rel) } } ?? true }

    /// Source the app is built from that the scan doesn't read: a package target with its own `path`.
    func isBuiltOnly(_ rel: String) -> Bool { isSource(rel) && !isScanned(rel) && storeInclude != nil && isBuilt(rel) }

    /// A file a scan with `dataRedirect` entries asks about databases: one the app is built from, read by the scan or not.
    func isAskedAboutDatabases(_ rel: String) -> Bool { isScanned(rel) && isBuilt(rel) || isBuiltOnly(rel) }

    /// A local package's source: it can't be where the app starts.
    func isLibrary(_ rel: String) -> Bool { packages?.contains { globMatch($0, rel) } ?? false }

    /// Swift source that gets tags and body wrappers.
    func isTagged(_ rel: String) -> Bool {
        guard isSource(rel) else { return false }
        if let include = tagInclude, !include.contains(where: { globMatch($0, rel) }) { return false }
        return !tagExclude.contains(where: { globMatch($0, rel) })
    }

    func module(of rel: String) -> String {
        let parts = rel.split(separator: "/").map(String.init)
        if let index = parts.firstIndex(of: "Sources"), index + 2 < parts.count { return parts[index + 1] }
        return appModule
    }
}

/// The folder of a SwiftPM module, from one of its files: everything up to `Sources/<Module>`.
func moduleFolder(of rel: String) -> String? {
    let parts = rel.split(separator: "/").map(String.init)
    guard let index = parts.firstIndex(of: "Sources"), index + 2 < parts.count else { return nil }
    return parts[...(index + 1)].joined(separator: "/")
}

// MARK: Analysis, then rendering

/// What one parse of a file found. Rendering needs the runtime module, which is known only after every file was analysed.
struct Analysis {
    var rel: String
    var source: String
    var parseError: Bool
    var module: String
    var imports: Set<String>
    var insertions: [Insertion] = []
    /// The override's insertions, kept apart: they go in only where the file's module can see the runtime module.
    var live: [Insertion] = []
    var entries: [Entry] = []
    /// The App file's guard, reload start and window hook (plan 10 step 5), and whether they need the runtime module.
    var shape: [Insertion] = []
    var shapeNeedsRuntime = false
    /// Where the runtime's `import` goes when the shape needs it (`AppStruct.importEnd`).
    var runtimeImportAt = 0
}

func imports(of tree: SourceFileSyntax) -> Set<String> {
    var out: Set<String> = []
    for item in tree.statements {
        if let decl = item.item.as(ImportDeclSyntax.self) { out.insert(decl.path.trimmedDescription) }
    }
    return out
}

func analyse(
    rel: String, source: String, tree: SourceFileSyntax, options: GenOptions, viewModifiers: Set<String>,
    tokenTypes: Set<String> = []
) -> Analysis {
    var out = Analysis(
        rel: rel, source: source, parseError: tree.hasError, module: options.module(of: rel), imports: imports(of: tree))
    // A file that doesn't parse goes through untouched, so the compiler's error is about what was written.
    guard !out.parseError, options.isTagged(rel) else { return out }
    let tagger = Tagger(tree: tree, file: rel, module: out.module, viewModifiers: viewModifiers, importedModules: out.imports)
    tagger.walk(tree)
    let wrappers = Wrappers()
    wrappers.walk(tree)
    out.entries = tagger.entries
    out.insertions = tagger.insertions + wrappers.insertions
        + branchInsertions(tree: tree, rel: rel, module: out.module, entries: tagger.entries)
    if options.liveOverride {
        out.live = liveInsertions(liveSites(tree: tree, rel: rel, module: out.module, tokenTypes: tokenTypes), source: source)
    }
    return out
}

func applying(_ insertions: [Insertion], to source: String) -> String {
    guard !insertions.isEmpty else { return source }
    let ordered = insertions.enumerated().sorted { a, b in
        (a.element.offset, a.element.order, a.offset) < (b.element.offset, b.element.order, b.offset)
    }.map(\.element)
    let bytes = Array(source.utf8)
    var result = [UInt8]()
    result.reserveCapacity(bytes.count + ordered.count * 40)
    var at = 0
    for insertion in ordered {
        if insertion.offset > at { result.append(contentsOf: bytes[at..<insertion.offset]) }
        result.append(contentsOf: Array(insertion.text.utf8))
        at = max(at, insertion.offset + insertion.skip)
    }
    result.append(contentsOf: bytes[at...])
    return String(decoding: result, as: UTF8.self)
}

/// `private struct X` / `fileprivate final class X` at the start of a line become internal, so a reload can
/// replace them (spec 4.7). Only top-level declarations at column 1 are touched, on their own line.
func privateToInternal(_ text: String) -> String {
    var lines = text.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
    for i in lines.indices {
        let line = lines[i]
        for prefix in ["private ", "fileprivate "] where line.hasPrefix(prefix) {
            let rest = line.dropFirst(prefix.count)
            let kinds = ["struct ", "enum ", "class ", "final class "]
            if kinds.contains(where: { rest.hasPrefix($0) }) { lines[i] = String(rest) }
        }
    }
    return lines.joined(separator: "\n")
}

func render(_ a: Analysis, runtimeModule: String?, entryPoints: [EntryPointSpec], liveModules: Set<String> = []) throws -> String {
    var text = a.source
    if !a.parseError {
        let insertions = a.insertions + (liveModules.contains(a.module) ? a.live : [])
        var all = insertions + a.shape
        var importByText: String? = nil
        if !insertions.isEmpty || a.shapeNeedsRuntime, let runtime = runtimeModule, a.module != runtime,
            !a.imports.contains(runtime)
        {
            // On an existing line, so line numbers stay. The App file's hook can't go without it: its place is read from
            // the syntax tree.
            if a.shapeNeedsRuntime {
                let at = a.runtimeImportAt
                all.append(Insertion(offset: at, order: 0, text: at == 0 ? "import \(runtime); " : "; import \(runtime)"))
            } else {
                importByText = runtime
            }
        }
        text = applying(all, to: a.source)
        if let runtime = importByText, let range = text.range(of: "import SwiftUI\n") {
            text.replaceSubrange(range, with: "import SwiftUI; import \(runtime)\n")
        }
        if !a.rel.contains("/generated/") { text = privateToInternal(text) }
    }
    text = try applyEntryPoints(
        entryPoints.filter { $0.file == a.rel }, to: text, original: a.source,
        runtimeModule: runtimeModule == a.module ? nil : runtimeModule)  // never `import` a file's own module
    return text
}

public struct GenError: Error, CustomStringConvertible, Sendable {
    public var id: String
    public var message: String
    public var description: String { message }
    public init(_ id: String, _ message: String) {
        self.id = id
        self.message = message
    }
}

/// Modules whose files can see `__v`: the runtime module, and every module where some file imports it (so adding the import
/// to another file of that module compiles).
func modulesSeeingRuntime(_ analyses: [Analysis], runtime: String?) -> Set<String> {
    guard let runtime else { return [] }
    return Set(analyses.filter { $0.imports.contains(runtime) }.map(\.module)).union([runtime])
}
