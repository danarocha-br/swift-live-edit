// The scan before building (spec 3b.1, "The plugin checks that every place is covered"). Swift tokens only, outside comments
// and tests, in the app target and local packages. A match is:
//   1. `applicationSupportDirectory` / `NSApplicationSupportDirectory`, or a string containing "Application Support";
//   2. a string with the declared folder as a path component beside a `/`;
//   3. a string with the declared file as a whole path component.
// Cases 1 and 2 are covered when they sit in the same member as a `dataRedirect` anchor; case 3 when its file has a
// `dataRedirect` entry. Path components compare without case, as the Mac's file system does.
//
// With `"redirect": "home"` (plan 10 step 5) a second set of rules replaces those: Application Support paths are fine on
// the private home folder, and what it can't move is refused, never covered:
//   4. a call that still gives the real home (`getpwuid`, `getpwnam`);
//   5. a string that writes out a path in `/Users/`;
//   6. an App Group folder (`groupContainer: .identifier(…)`, `containerURL(forSecurityApplicationGroupIdentifier:)`, or a
//      string with `/Group Containers/`).
//
// Both sets of rules also refuse a database the code keeps outside the home folder (the temporary folder, a folder the whole
// Mac shares, a written path outside `/Users`): neither a redirect nor a private home moves it (`outsideHome`, plan 10
// step 10). With redirect entries, only the code the app builds is asked (`storeInclude`).
//
// With redirect entries, a database inside the home folder that no entry moves is refused too (`notRedirected`):
// the entries move only the values they're anchored on, so a second store in Documents, Caches, elsewhere in `~`, at a
// written `/Users/<name>` path, or at SwiftData's or Core Data's default place would open for real. A place the code
// doesn't spell out (`unread`: built at run time, from a parameter or another file) can't be told apart from the data file
// the entry moves, so it isn't refused here.
import Foundation
import SwiftParser
import SwiftSyntax

public struct DataNames: Codable, Sendable, Equatable {
    /// Nil with `"redirect": "home"` when the file sits directly in Application Support (plan 10 §2).
    public var folder: String?
    public var file: String
    public init(folder: String?, file: String) {
        self.folder = folder
        self.file = file
    }
}

public struct ScanMatch: Codable, Sendable, Equatable {
    public var file: String
    public var line: Int
    public var cases: [Int]
    public var covered: Bool
    public var excerpt: String
}

public struct ScanReport: Codable, Sendable {
    public var ok: Bool
    public var files: Int
    public var matches: [ScanMatch]
    public var id: String?
    public var error: String?
    public var ms: Int
}

final class PathFinder: SyntaxVisitor {
    let names: DataNames
    let converter: SourceLocationConverter
    /// (line, case, member start offset or nil, excerpt)
    var hits: [(line: Int, kind: Int, member: Int?, excerpt: String)] = []

    init(tree: SourceFileSyntax, names: DataNames) {
        self.names = names
        converter = SourceLocationConverter(fileName: "", tree: tree)
        super.init(viewMode: .sourceAccurate)
    }

    private func line(_ node: some SyntaxProtocol) -> Int { converter.location(for: node.positionAfterSkippingLeadingTrivia).line }

    override func visit(_ token: TokenSyntax) -> SyntaxVisitorContinueKind {
        if case .identifier(let text) = token.tokenKind, text == "applicationSupportDirectory" || text == "NSApplicationSupportDirectory" {
            hits.append((line(token), 1, member(of: Syntax(token)), token.parent?.trimmedDescription ?? text))
        }
        return .visitChildren
    }

    override func visit(_ node: StringLiteralExprSyntax) -> SyntaxVisitorContinueKind {
        // Literal text, with each interpolation as one NUL, so `"a large app/\(name)"` splits into ["a large app", "\0"].
        var text = ""
        for segment in node.segments {
            if let plain = segment.as(StringSegmentSyntax.self) { text += plain.content.text } else { text += "\u{0}" }
        }
        let at = line(node)
        let excerpt = String(node.trimmedDescription.prefix(80))
        if text.range(of: "Application Support", options: .caseInsensitive) != nil {
            hits.append((at, 1, member(of: Syntax(node)), excerpt))
        }
        // A web address is not a file path (plan 4 step 10: Maccy's About link, `https://github.com/p0deje/Maccy`, named the
        // data folder as a path component). A `file://` URL still is one.
        let web = text.range(of: "://") != nil && !text.lowercased().hasPrefix("file://")
        let parts = web ? [] : text.split(separator: "/", omittingEmptySubsequences: false).map { $0.lowercased() }
        if parts.count > 1, let folder = names.folder, parts.contains(folder.lowercased()) {
            hits.append((at, 2, member(of: Syntax(node)), excerpt))
        }
        if parts.contains(names.file.lowercased()) {
            hits.append((at, 3, member(of: Syntax(node)), excerpt))
        }
        return .skipChildren
    }

    /// The start offset of the enclosing member: a function, initializer, subscript, accessor's variable, or a variable.
    func member(of node: Syntax) -> Int? {
        var current = node.parent
        while let parent = current {
            if parent.is(FunctionDeclSyntax.self) || parent.is(InitializerDeclSyntax.self) || parent.is(SubscriptDeclSyntax.self)
                || parent.is(VariableDeclSyntax.self)
            {
                return parent.position.utf8Offset
            }
            current = parent.parent
        }
        return nil
    }

    /// The member start offset of a given 1-based line (the anchor's), found through the first token on it.
    func member(atLine wanted: Int, in tree: SourceFileSyntax) -> Int? {
        for token in tree.tokens(viewMode: .sourceAccurate) where line(token) == wanted {
            if let m = member(of: Syntax(token)) { return m }
        }
        return nil
    }
}

extension CopyPass {
    /// The data-path scan. `only` limits it to those files (slice 2: each batch is scanned before it reaches the copy,
    /// decision E1); a listed file that is gone, a test or a symlink is skipped, as in the whole-tree scan.
    public func scan(options: GenOptions, only: [String]? = nil) throws -> ScanReport {
        let started = Date()
        try checkDataOptions(options)
        if options.redirect == .home { return try homeScan(options: options, only: only, started: started) }
        guard let names = options.data else {
            return ScanReport(ok: true, files: 0, matches: [], ms: 0)
        }
        let redirects = options.entryPoints.filter { redirectTemplates.contains($0.template) }
        let listed = try only ?? gitFiles()
        let files = try scanFiles(options: options, only: listed)
        var matches: [ScanMatch] = []
        // A redirect entry whose anchor line isn't there once (gone, or there twice) covers nothing in its file. That is
        // the cause to name, not the places it no longer covers (data tests C12, 12.7-12). Checked in every file it
        // names, with path hits left or not.
        var lostAnchor: GenError?
        var built: [(rel: String, tree: SourceFileSyntax)] = []
        var moved: [String: Redirected] = [:]
        for rel in files {
            guard let source = try? String(contentsOf: real.appendingPathComponent(rel), encoding: .utf8) else { continue }
            let here = redirects.filter { $0.file == rel }
            var anchorIndexes: [Int] = []
            for entry in here {
                do { anchorIndexes.append(try anchorLine(entry, in: source)) } catch { lostAnchor = lostAnchor ?? error }
            }
            let tree = Parser.parse(source: source)
            if options.isBuilt(rel) { built.append((rel, tree)) }
            moved[rel] = redirected(here, in: source)
            let finder = PathFinder(tree: tree, names: names)
            finder.walk(tree)
            guard !finder.hits.isEmpty else { continue }
            let anchorMembers = Set(anchorIndexes.compactMap { finder.member(atLine: $0 + 1, in: tree) })
            let byLine = Dictionary(grouping: finder.hits, by: \.line)
            for (line, hits) in byLine.sorted(by: { $0.key < $1.key }) {
                let covered = hits.allSatisfy { hit in
                    hit.kind == 3 ? !here.isEmpty : (hit.member.map { anchorMembers.contains($0) } ?? false)
                }
                matches.append(
                    ScanMatch(
                        file: rel, line: line, cases: Array(Set(hits.map(\.kind))).sorted(), covered: covered,
                        excerpt: hits[0].excerpt))
            }
        }
        // The outside-home check alone also reads what the app builds outside the scan's folders.
        for rel in listed where options.isBuiltOnly(rel) && !isSymlink(real.appendingPathComponent(rel).path) {
            guard let source = try? String(contentsOf: real.appendingPathComponent(rel), encoding: .utf8) else { continue }
            built.append((rel, Parser.parse(source: source)))
            moved[rel] = redirected(redirects.filter { $0.file == rel }, in: source)
        }
        let ms = Int(Date().timeIntervalSince(started) * 1000)
        if let lostAnchor {
            return ScanReport(ok: false, files: files.count, matches: matches, id: lostAnchor.id, error: lostAnchor.message, ms: ms)
        }
        if let bad = matches.first(where: { !$0.covered }) {
            let onlyName = bad.cases == [3]
            return ScanReport(
                ok: false, files: files.count, matches: matches, id: onlyName ? "redirect-uncovered-name" : "redirect-uncovered",
                error: onlyName
                    ? "`\(bad.file)` also names your data file (`\(names.file)`), and no `dataRedirect` entry covers it, so I can't keep this run off your real data. Ask Claude to add it."
                    : "`\(bad.file)` also builds a path in Application Support, and no `dataRedirect` entry covers it, so I can't keep this run off your real data. Ask Claude to add it.",
                ms: ms)
        }
        let stores = try appStores(
            built, partial: only != nil, options: options, redirected: moved,
            inWholeScan: options.isAskedAboutDatabases)
        if let (id, error) = outsideHome(stores, redirect: options.redirect) ?? notRedirected(stores) {
            return ScanReport(ok: false, files: files.count, matches: matches, id: id, error: error, ms: ms)
        }
        return ScanReport(ok: true, files: files.count, matches: matches, ms: ms)
    }

    /// What this file's redirect entries move. A lost anchor moves nothing: the scan refuses it by name already.
    private func redirected(_ entries: [EntryPointSpec], in source: String) -> Redirected {
        var out = Redirected()
        for entry in entries {
            guard let index = try? anchorLine(entry, in: source) else { continue }
            if entry.template == "dataRedirectInit" {
                out.values.insert(index + 1)
            } else {
                out.getters[index + 1] = entry.args["case"]
            }
        }
        return out
    }

    /// The Swift files the scan reads: in the app target and local packages, outside tests, not links.
    func scanFiles(options: GenOptions, only: [String]?) throws -> [String] {
        try (only ?? gitFiles()).filter { rel in
            options.isScanned(rel) && !isSymlink(real.appendingPathComponent(rel).path)
        }
    }

    /// `databasesOfTheApp` of what a scan read. A reload reads the changed files only, and what says a package target is a
    /// tool may be in another of its files: those are read too, so it answers as a whole scan does.
    private func appStores(
        _ read: [(rel: String, tree: SourceFileSyntax)], partial: Bool, options: GenOptions,
        redirected: [String: Redirected] = [:], inWholeScan: (String) -> Bool
    ) throws -> [StoreUse] {
        let stores = databasesOfTheApp(read, library: options.isLibrary, redirected: redirected)
        let inPackages = stores.filter { options.isLibrary($0.file) }
        guard partial, !inPackages.isEmpty else { return stores }
        let others: [(rel: String, tree: SourceFileSyntax)] = try gitFiles().compactMap { rel in
            guard options.isLibrary(rel), inWholeScan(rel),
                inPackages.contains(where: { $0.file.hasPrefix(packageTarget(of: rel)) }),
                !isSymlink(real.appendingPathComponent(rel).path),
                let source = try? String(contentsOf: real.appendingPathComponent(rel), encoding: .utf8)
            else { return nil }
            return (rel, Parser.parse(source: source))
        }
        return stores.excluding(AppShape.read(others, library: options.isLibrary).tools)
    }

    /// The second rule set, for the private home folder: nothing is covered, every match is refused.
    func homeScan(options: GenOptions, only: [String]?, started: Date) throws -> ScanReport {
        let files = try scanFiles(options: options, only: only)
        var findings: [HomeFinding] = []
        var parsed: [(rel: String, tree: SourceFileSyntax)] = []
        for rel in files {
            guard let source = try? String(contentsOf: real.appendingPathComponent(rel), encoding: .utf8) else { continue }
            let tree = Parser.parse(source: source)
            parsed.append((rel, tree))
            let finder = HomeFinder(tree: tree, rel: rel)
            finder.walk(tree)
            findings += finder.findings
        }
        let byLine = Dictionary(grouping: findings) { "\($0.file)\u{0}\($0.line)" }
        let matches = byLine.values.map { hits in
            ScanMatch(
                file: hits[0].file, line: hits[0].line, cases: Array(Set(hits.map(\.kind.scanCase))).sorted(),
                covered: false, excerpt: hits[0].excerpt)
        }.sorted { ($0.file, $0.line) < ($1.file, $1.line) }
        let ms = Int(Date().timeIntervalSince(started) * 1000)
        // An App Group first: nothing the app's code could change makes it runnable. Then a database outside the home folder,
        // then the rest in file order.
        let group = findings.first(where: { $0.kind == .appGroup })
        if group == nil, let (id, error) = outsideHome(
            try appStores(parsed, partial: only != nil, options: options, inWholeScan: options.isScanned), redirect: .home) {
            return ScanReport(ok: false, files: files.count, matches: matches, id: id, error: error, ms: ms)
        }
        guard let bad = group ?? findings.sorted(by: { ($0.file, $0.line) < ($1.file, $1.line) }).first
        else { return ScanReport(ok: true, files: files.count, matches: [], ms: ms) }
        let (id, error) = bad.refusal
        return ScanReport(ok: false, files: files.count, matches: matches, id: id, error: error, ms: ms)
    }
}

extension HomeFinding.Kind {
    /// The scan's case number (see the header).
    var scanCase: Int {
        switch self {
        case .realHome: 4
        case .usersPath: 5
        case .appGroup: 6
        }
    }
}

extension HomeFinding {
    /// The refusal for a finding of the second rule set (rule 61: what was found, and what to do).
    var refusal: (id: String, error: String) {
    let f = self
    let at = "`\(f.file)` line \(f.line)"
    switch f.kind {
    case .realHome:
        return (
            "home-real-home",
            "\(at) asks the system for your real home folder (`\(f.excerpt)`), which a run on a private copy can't move, so I can't keep this run off your real data. Ask Claude to use `FileManager.default.homeDirectoryForCurrentUser` there instead."
        )
    case .usersPath:
        return (
            "home-users-path",
            "\(at) writes out a path in your home folder (`\(f.excerpt)`), which a run on a private copy can't move, so I can't keep this run off your real data. Ask Claude to build it from `FileManager.default.homeDirectoryForCurrentUser` instead."
        )
    case .appGroup:
        return (
            "app-group",
            "\(at) keeps data in an App Group folder (`\(f.excerpt)`), which a run on a private copy can't move, so I can't run this app yet. The scan reads every `#if` branch, so the App Group has to leave the app's code before I can: ask Claude whether the app still needs it."
        )
    }
    }
}

extension StoreUse {
    /// Where the store is, when the private home folder can't move it: nothing else moves it either (plan 10 step 10). A
    /// path written out under `/Users` isn't one (the private home's rules refuse it on their own), except `/Users/Shared`,
    /// which is everyone's.
    var outsideHome: String? {
        guard how == .written, !redirected, let base else { return nil }
        let names = path ?? []
        switch base {
        case "temporary": return "the temporary folder"
        case "machine": return "a folder the whole Mac shares"
        case "absolute" where !(names.first == "Users" && names.dropFirst().first != "Shared"):
            return "`/\(names.joined(separator: "/"))`"
        default: return nil
        }
    }
}

extension StoreUse {
    /// Where the store is, when it's inside the home folder at a place the code spells out and no `dataRedirect` entry
    /// moves it. Nil for one an entry moves, one outside the home folder (`outsideHome` says so), and one whose
    /// place the code doesn't spell out.
    var notRedirected: String? {
        guard !redirected, outsideHome == nil else { return nil }
        switch how {
        case .standard: return "SwiftData's default store, `Application Support/default.store`"
        case .named where kind == .swiftData: return "`Application Support/\(name ?? "?").store`"
        case .named: return "Core Data's default place for `\(name ?? "?")`, in Application Support"
        case .unread: return nil
        case .written:
            let base = base ?? "?"
            let rest = (path ?? []).map { $0 == "{bundle}" ? "<bundle id>" : $0 }
            let folder: String
            switch base {
            case "applicationSupport": folder = "Application Support"
            case "documents": folder = "Documents"
            case "caches": folder = "Caches"
            case "home": folder = "~"
            case "absolute": return "`/\(rest.joined(separator: "/"))`"
            default: folder = base  // a place this reader learns later: refused, never let through
            }
            return "`\(([folder] + rest).joined(separator: "/"))`"
        }
    }
}

/// The refusal for databases inside the home folder that no `dataRedirect` entry moves, or nil when there is none
///. Only asked with redirect entries: the private home moves all of these.
func notRedirected(_ stores: [StoreUse]) -> (id: String, error: String)? {
    guard let found = places(stores, \.notRedirected) else { return nil }
    return (
        "database-not-redirected",
        "The code opens a database in your home folder that no `dataRedirect` entry moves (\(found)). The entries only move your data file, not this one, so a run could change the real file, and I can't run this app. Ask Claude to keep it off your real data with a `dataRedirect` entry."
    )
}

/// The refusal for databases the code keeps outside the home folder, or nil when there is none.
/// The sentence says what would have moved the database, so it differs with the redirect.
func outsideHome(_ stores: [StoreUse], redirect: Redirect?) -> (id: String, error: String)? {
    guard let found = places(stores, \.outsideHome) else { return nil }
    let (moves, fix) = redirect == .home
        ? ("The private home folder Swift Live Edit runs the app on doesn't move it", "Keep the database in Application Support")
        : ("The `dataRedirect` entries only move your data file, not this one", "Keep the database in Application Support, with a `dataRedirect` entry for it,")
    return (
        "database-outside-home",
        "The code keeps a database outside your home folder (\(found)). \(moves), so a run could change the real file, and I can't run this app. \(fix) and I can."
    )
}

/// Each store `place` says something of, as "`<file>` line <n>, in <place>", separated by semicolons; nil for none.
private func places(_ stores: [StoreUse], _ place: KeyPath<StoreUse, String?>) -> String? {
    let found = stores.compactMap { store in store[keyPath: place].map { "`\(store.file)` line \(store.line), in \($0)" } }
    return found.isEmpty ? nil : found.joined(separator: "; ")
}
