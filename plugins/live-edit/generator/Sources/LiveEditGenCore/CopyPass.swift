// The whole copy (`all`) and one-file regeneration (`one`, `stdin`). The copy mirrors what git lists, plus `copy.extra`
// and the runtime files; anything else in the copy is pruned (spec 2.6).
import Foundation
import SwiftParser
import SwiftSyntax

/// What `all` remembers in the state folder for later one-file runs.
public struct GenState: Codable, Sendable {
    public var options: GenOptions
    public var viewModifiers: [String]
    public var runtime: RuntimePlace?
    /// Token values by `Type.member` (the override's token families and what the page's drag steps through).
    public var tokens: [String: Double]? = nil
    /// Modules that can see the runtime module: only their files get `__v`.
    public var liveModules: [String]? = nil
    /// The `@main` App file, when the guard or the window hook went into it (plan 10 step 5): `one` puts them back.
    public var appFile: String? = nil
    /// The App struct's type there: `one` refuses a `main()` for it that appears in another file.
    public var appType: String? = nil

    /// Token type names and their numeric members (`Type.member`): see `tokenMember`.
    public var tokenTypes: Set<String> {
        let keys = (tokens ?? [:]).keys
        return Set(keys.compactMap { $0.split(separator: ".").first.map(String.init) }).union(keys)
    }
}

public struct RuntimePlace: Codable, Sendable, Equatable {
    public var module: String
    /// In-clone folder the runtime files go to, inside the runtime module.
    public var folder: String
}

public struct AllReport: Codable, Sendable {
    public var files: Int
    public var swift: Int
    public var tagged: Int
    public var wrote: Int
    public var pruned: Int
    public var tags: Int
    public var duplicateKeys: Int
    public var parseErrors: [String]
    public var runtime: RuntimePlace?
    public var ms: Int
}

public struct OneReport: Codable, Sendable {
    public var rel: String
    public var ms: Double
    public var wrote: Bool
    public var parseError: Bool
    public var deleted: Bool
    public var entries: [Entry]
}

public struct CopyPass {
    public let real: URL
    public let copy: URL
    public let state: URL
    private let fm = FileManager.default

    public init(real: String, copy: String, state: String) {
        self.real = URL(fileURLWithPath: real)
        self.copy = URL(fileURLWithPath: copy)
        self.state = URL(fileURLWithPath: state)
    }

    var stateFile: URL { state.appendingPathComponent("gen-state.json") }
    var manifestFile: URL { state.appendingPathComponent("manifest.json") }

    // MARK: all

    public func all(options: GenOptions) throws -> AllReport {
        let started = Date()
        try checkDataOptions(options)
        try fm.createDirectory(at: state, withIntermediateDirectories: true)
        for extra in options.copyExtra where !fm.fileExists(atPath: real.appendingPathComponent(extra).path) {
            throw GenError("copy-extra-missing", "`\(extra)` is listed in `copy.extra` but isn't in this folder.")
        }
        let listed = try gitFiles().filter { rel in
            var isDir: ObjCBool = false
            let path = real.appendingPathComponent(rel).path
            // git still lists a file deleted in the working tree; it leaves the copy.
            return (fm.fileExists(atPath: path, isDirectory: &isDir) && !isDir.boolValue) || isSymlink(path)
        }
        let swift = listed.filter { options.isSource($0) && !isSymlink(real.appendingPathComponent($0).path) }

        // Pass 1: parse, and find custom view-building modifiers in the tagged files.
        var parsed: [(String, String, SourceFileSyntax)] = []
        var viewModifiers = builtinViewModifiers
        for rel in swift {
            let source = try String(contentsOf: real.appendingPathComponent(rel), encoding: .utf8)
            let tree = Parser.parse(source: source)
            if options.isTagged(rel) {
                let finder = BuilderParams()
                finder.walk(tree)
                viewModifiers.formUnion(finder.names)
            }
            parsed.append((rel, source, tree))
        }
        // The token families: types with three or more numeric static constants (spec 6.4's syntax fallback, narrowed).
        let tokens = tokenValues(parsed.map(\.2))
        let tokenTypes = Set(tokens.keys.compactMap { $0.split(separator: ".").first.map(String.init) }).union(tokens.keys)
        // Pass 2: tag.
        var analyses = parsed.map {
            analyse(rel: $0.0, source: $0.1, tree: $0.2, options: options, viewModifiers: viewModifiers, tokenTypes: tokenTypes)
        }
        // The App file's guard, reload start and window hook (plan 10 step 5).
        var appFile: String? = nil
        var appType: String? = nil
        if options.readsShape {
            let shape = AppShape.read(parsed.filter { options.isScanned($0.0) }.map { ($0.0, $0.2) }, library: options.isLibrary)
            if let plan = try shape.plan(options: options), let index = analyses.firstIndex(where: { $0.rel == plan.file }) {
                try place(plan, in: &analyses[index])
                appFile = plan.file
                appType = shape.app?.type
            }
        }
        let runtime = try deriveRuntime(analyses, options: options)
        let liveModules = modulesSeeingRuntime(analyses, runtime: runtime?.module)

        // Pass 3: write.
        var wrote = 0
        var manifest: [String: Entry] = [:]
        var duplicates = 0
        for a in analyses {
            let text = try render(a, runtimeModule: runtime?.module, entryPoints: options.entryPoints, liveModules: liveModules)
            if try writeIfChanged(rel: a.rel, data: Data(text.utf8)) { wrote += 1 }
            for entry in a.entries {
                if manifest[entry.key] != nil { duplicates += 1 }
                manifest[entry.key] = entry
            }
        }
        try checkEntryPointsFound(options.entryPoints, analysed: Set(analyses.map(\.rel)))
        let swiftSet = Set(swift)
        for rel in listed where !swiftSet.contains(rel) {
            if try copyThrough(rel) { wrote += 1 }
        }
        for extra in options.copyExtra where !swiftSet.contains(extra) {
            if try copyThrough(extra) { wrote += 1 }
        }
        var keep = Set(listed).union(options.copyExtra)
        if let runtime, let source = options.runtimeSource {
            for name in try fm.contentsOfDirectory(atPath: source).sorted() where name.hasSuffix(".swift") {
                let rel = "\(runtime.folder)/\(name)"
                keep.insert(rel)
                if try writeIfChanged(rel: rel, data: Data(contentsOf: URL(fileURLWithPath: source).appendingPathComponent(name))) {
                    wrote += 1
                }
            }
        }
        let pruned = try prune(keep: keep)

        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        try encoder.encode(manifest).write(to: manifestFile, options: .atomic)
        let saved = GenState(
            options: options, viewModifiers: viewModifiers.sorted(), runtime: runtime, tokens: tokens,
            liveModules: liveModules.sorted(), appFile: appFile, appType: appType)
        try encoder.encode(saved).write(to: stateFile, options: .atomic)
        return AllReport(
            files: listed.count, swift: swift.count, tagged: analyses.filter { !$0.entries.isEmpty }.count, wrote: wrote,
            pruned: pruned, tags: manifest.count, duplicateKeys: duplicates,
            parseErrors: analyses.filter(\.parseError).map(\.rel), runtime: runtime,
            ms: Int(Date().timeIntervalSince(started) * 1000))
    }

    // MARK: one

    public func loadState() throws -> GenState {
        do {
            return try JSONDecoder().decode(GenState.self, from: Data(contentsOf: stateFile))
        } catch {
            throw GenError("no-gen-state", "run `all` before `one`: \(stateFile.path) is missing or unreadable")
        }
    }

    public func one(_ rel: String, state saved: GenState) throws -> OneReport {
        let started = Date()
        let url = real.appendingPathComponent(rel)
        func report(wrote: Bool, parseError: Bool = false, deleted: Bool = false, entries: [Entry] = []) -> OneReport {
            OneReport(
                rel: rel, ms: Date().timeIntervalSince(started) * 1000, wrote: wrote, parseError: parseError, deleted: deleted,
                entries: entries)
        }
        // The App file's guard and hook (plan 10 step 5). When they can't go back in, `one` refuses and the copy keeps its last
        // good version.
        let watched = saved.options.readsShape ? saved.appFile : nil
        guard fm.fileExists(atPath: url.path) || isSymlink(url.path) else {
            if rel == watched { throw appMoved(from: rel) }
            try? fm.removeItem(at: copy.appendingPathComponent(rel))
            return report(wrote: true, deleted: true)
        }
        guard saved.options.isSource(rel), !isSymlink(url.path) else { return report(wrote: try copyThrough(rel)) }
        let source = try String(contentsOf: url, encoding: .utf8)
        let tree = Parser.parse(source: source)
        var a = analyse(
            rel: rel, source: source, tree: tree, options: saved.options, viewModifiers: Set(saved.viewModifiers),
            tokenTypes: saved.tokenTypes)
        if let watched, saved.options.isScanned(rel) {
            if rel == watched {
                // Read again from this file alone. Without the guard (no redirect), a file that doesn't parse goes through
                // untouched, as any other.
                if !(a.parseError && saved.options.redirect == nil) {
                    if a.parseError { throw appUnreadable(rel, running: true) }
                    let shape = AppShape.read([(rel, tree)])
                    guard shape.app != nil else { throw appMoved(from: rel) }
                    if let plan = try shape.plan(options: saved.options) { try place(plan, in: &a) }
                }
            } else if !saved.options.isLibrary(rel) {
                // Another start, or a `main()` for the App in an extension here, could run before the guard.
                let finder = StartFinder(tree: tree, rel: rel)
                finder.walk(tree)
                if !finder.starts.isEmpty || saved.appType.map(finder.extensionMains.contains) == true
                    || (rel as NSString).lastPathComponent == "main.swift"
                {
                    throw appAdded(in: rel, appFile: watched)
                }
            }
        }
        let text = try render(
            a, runtimeModule: saved.runtime?.module, entryPoints: saved.options.entryPoints,
            liveModules: Set(saved.liveModules ?? []))
        let wrote = try writeIfChanged(rel: rel, data: Data(text.utf8))
        return report(wrote: wrote, parseError: a.parseError, entries: a.entries)
    }

    // MARK: The App file

    /// Puts the plan's insertions into the App file's analysis. A file that doesn't parse would go through untouched,
    /// without its guard, so it's refused instead.
    func place(_ plan: ShapePlan, in a: inout Analysis) throws(GenError) {
        guard !a.parseError else { throw appUnreadable(a.rel) }
        let (list, needsRuntime) = plan.insertions
        a.shape = list
        a.shapeNeedsRuntime = needsRuntime
        a.runtimeImportAt = plan.importEnd
    }

    // MARK: Runtime module

    /// The module `__src` and `__body` live in: a local module every other tagged module imports, that imports SwiftUI.
    /// Its runtime files go to `<module folder>/LiveEditRuntime`.
    func deriveRuntime(_ analyses: [Analysis], options: GenOptions) throws -> RuntimePlace? {
        // The App file's own hook and reload start need the runtime too, even with no tagged view (a window of `Text`).
        let viewModules = Set(analyses.filter { !$0.entries.isEmpty || $0.shapeNeedsRuntime }.map(\.module))
        guard !viewModules.isEmpty else { return nil }
        var importsByModule: [String: Set<String>] = [:]
        var folders: [String: String] = [:]
        for a in analyses {
            importsByModule[a.module, default: []].formUnion(a.imports)
            if folders[a.module] == nil, let folder = moduleFolder(of: a.rel) { folders[a.module] = folder }
        }
        let chosen: String
        if let named = options.runtimeModule {
            chosen = named
        } else {
            let candidates = viewModules.filter { m in
                folders[m] != nil && importsByModule[m, default: []].contains("SwiftUI")
                    && viewModules.subtracting([m]).allSatisfy { importsByModule[$0, default: []].contains(m) }
            }
            if candidates.isEmpty, viewModules == [options.appModule], let appFolder = options.runtimeAppFolder {
                // No local package, every view in the app target (Maccy): the runtime goes into the app target itself.
                return RuntimePlace(module: options.appModule, folder: "\(appFolder)/LiveEditRuntime")
            }
            guard candidates.count == 1, let only = candidates.first else {
                throw GenError(
                    "runtime-module",
                    candidates.isEmpty
                        ? "No local SwiftUI module is imported by every module with views (\(viewModules.sorted().joined(separator: ", "))), so the runtime has nowhere to go."
                        : "Several modules could hold the runtime: \(candidates.sorted().joined(separator: ", ")).")
            }
            chosen = only
        }
        guard let folder = folders[chosen] else {
            throw GenError("runtime-module", "The runtime module `\(chosen)` is not a local SwiftPM module.")
        }
        return RuntimePlace(module: chosen, folder: "\(folder)/LiveEditRuntime")
    }

    // MARK: Files

    func gitFiles() throws -> [String] {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/git")
        process.arguments = ["-C", real.path, "ls-files", "-z", "-co", "--exclude-standard"]
        let pipe = Pipe()
        process.standardOutput = pipe
        try process.run()
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { throw GenError("git", "git ls-files failed in \(real.path)") }
        return data.split(separator: 0).map { String(decoding: $0, as: UTF8.self) }.filter { !$0.isEmpty }
    }

    func isSymlink(_ path: String) -> Bool {
        (try? fm.attributesOfItem(atPath: path)[.type] as? FileAttributeType) == .typeSymbolicLink
    }

    /// Writes only when the bytes differ, atomically. Returns whether it wrote.
    func writeIfChanged(rel: String, data: Data, mode: Int? = nil) throws -> Bool {
        let target = copy.appendingPathComponent(rel)
        if isSymlink(target.path) { try fm.removeItem(at: target) }
        if let old = try? Data(contentsOf: target), old == data { return false }
        try fm.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
        try data.write(to: target, options: .atomic)
        if let mode { try fm.setAttributes([.posixPermissions: mode], ofItemAtPath: target.path) }
        return true
    }

    /// A file that is not rewritten: its bytes and mode, or the symlink itself.
    func copyThrough(_ rel: String) throws -> Bool {
        let source = real.appendingPathComponent(rel)
        let target = copy.appendingPathComponent(rel)
        if isSymlink(source.path) {
            let destination = try fm.destinationOfSymbolicLink(atPath: source.path)
            if isSymlink(target.path), (try? fm.destinationOfSymbolicLink(atPath: target.path)) == destination { return false }
            try? fm.removeItem(at: target)
            try fm.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
            try fm.createSymbolicLink(atPath: target.path, withDestinationPath: destination)
            return true
        }
        let mode = try fm.attributesOfItem(atPath: source.path)[.posixPermissions] as? Int
        return try writeIfChanged(rel: rel, data: Data(contentsOf: source), mode: mode)
    }

    /// Deletes every file in the copy that is not in `keep`. Build folders tools make inside a package are left alone.
    func prune(keep: Set<String>) throws -> Int {
        guard fm.fileExists(atPath: copy.path) else { return 0 }
        let skipped: Set<String> = [".build", ".swiftpm", "xcuserdata", "DerivedData", ".git"]
        var removed = 0
        let base = copy.resolvingSymlinksInPath().path + "/"
        guard
            let walker = fm.enumerator(
                at: copy, includingPropertiesForKeys: [.isDirectoryKey, .isSymbolicLinkKey], options: [])
        else { return 0 }
        for case let url as URL in walker {
            let values = try url.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
            if values.isDirectory == true, values.isSymbolicLink != true {
                if skipped.contains(url.lastPathComponent) { walker.skipDescendants() }
                continue
            }
            let parent = url.deletingLastPathComponent().resolvingSymlinksInPath().path
            let rel = String((parent + "/" + url.lastPathComponent).dropFirst(base.count))
            if !keep.contains(rel) {
                try fm.removeItem(at: url)
                removed += 1
            }
        }
        return removed
    }

    func checkEntryPointsFound(_ entries: [EntryPointSpec], analysed: Set<String>) throws {
        for entry in entries where !analysed.contains(entry.file) {
            throw GenError("redirect-anchor-changed", "Entry point file `\(entry.file)` isn't a Swift file of this folder.")
        }
    }
}
