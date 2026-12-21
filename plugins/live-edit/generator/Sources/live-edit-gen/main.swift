// live-edit-gen: the tagged copy, one-file regeneration and the value splice.
//
//   live-edit-gen all   <real> <copy> <state> --options <file.json>   whole copy; one JSON report line
//   live-edit-gen one   <real> <copy> <state> <rel>...                one JSON report line per file
//   live-edit-gen stdin <real> <copy> <state>                         one rel per line in, one JSON report line out
//   live-edit-gen scan  <real> <copy> <state> --options <file.json> [--files "<rel>\n<rel>…"]
//                                                                    the data-path scan; exit 1 on an uncovered match
//   live-edit-gen survey <real> [--options <file.json>]                 the app's shape (plan 10 step 5): one JSON line,
//                                                                    writes nothing
//   live-edit-gen route <real> <copy> <state> [--override] [--tokens A,B]
//                                                                    long-lived: one JSON request per line in, one route out
//   live-edit-gen splice plan  tagged|clean <file> <L:C> <field>
//   live-edit-gen splice apply tagged|clean <file> <L:C> <field> <expect> <new> [--dry]
//   live-edit-gen splice chain tagged|clean <file> <L:C>
//   live-edit-gen splice fields tagged|clean <file> <L:C>           every value leaf of the view (plan 5 step 1)
//   live-edit-gen splice decl-plan|decl-apply clean <file> <L:1> <name> [<expect> <new>]   a static's value (step 5)
//   live-edit-gen splice insert|remove tagged|clean <file> <L:C> <spec.json> [--dry]   #9's insert and Reset (plan 7 step 6)
//   live-edit-gen census-keys <root> <rel>                            the view keys the tagger would tag in one file
//   live-edit-gen census <root> <rel>...                              value leaves per kind and family over files
//   live-edit-gen index <root>                                        the syntax index: styles, modifiers, metrics, keys, uses
//
// Every argument is one argv item; nothing is ever passed through a shell.
import Foundation
import LiveEditGenCore

func emit(_ value: some Encodable) {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    print(String(decoding: (try? encoder.encode(value)) ?? Data("{}".utf8), as: UTF8.self))
}

func refuse(_ id: String, _ message: String, code: Int32 = 1) -> Never {
    print(jsonLine(["ok": false, "id": id, "error": message]))
    exit(code)
}

let args = Array(CommandLine.arguments.dropFirst())
guard let verb = args.first else { refuse("usage", "usage: live-edit-gen all|one|stdin|splice …", code: 2) }

switch verb {
case "all", "one", "stdin", "scan":
    let positional = args.filter { !$0.hasPrefix("--") }
    guard positional.count >= 4 else { refuse("usage", "usage: live-edit-gen \(verb) <real> <copy> <state> …", code: 2) }
    let pass = CopyPass(real: positional[1], copy: positional[2], state: positional[3])
    do {
        var options = GenOptions()
        if let i = args.firstIndex(of: "--options"), i + 1 < args.count {
            options = try JSONDecoder().decode(GenOptions.self, from: Data(contentsOf: URL(fileURLWithPath: args[i + 1])))
        }
        switch verb {
        case "all":
            emit(try pass.all(options: options))
        case "scan":
            var only: [String]? = nil
            if let i = args.firstIndex(of: "--files"), i + 1 < args.count {
                only = args[i + 1].split(separator: "\n").map(String.init).filter { !$0.isEmpty }
            }
            let report = try pass.scan(options: options, only: only)
            emit(report)
            if !report.ok { exit(1) }
        case "one":
            let state = try pass.loadState()
            for rel in positional.dropFirst(4) { emit(try pass.one(rel, state: state)) }
        default:
            let state = try pass.loadState()
            setvbuf(stdout, nil, _IOLBF, 0)
            while let line = readLine() {
                do { emit(try pass.one(line, state: state)) } catch let e as GenError {
                    print(jsonLine(["ok": false, "id": e.id, "error": e.message, "rel": line]))
                }
            }
        }
    } catch let e as GenError {
        refuse(e.id, e.message)
    } catch {
        refuse("io", "\(error)")
    }
case "survey":
    let positional = args.filter { !$0.hasPrefix("--") }
    guard positional.count >= 2 else { refuse("usage", "usage: live-edit-gen survey <real> [--options <file.json>]", code: 2) }
    var options = GenOptions()
    if let i = args.firstIndex(of: "--options"), i + 1 < args.count {
        do {
            options = try JSONDecoder().decode(GenOptions.self, from: Data(contentsOf: URL(fileURLWithPath: args[i + 1])))
        } catch { refuse("io", "\(error)") }
    }
    // `copy` and `state` aren't used: nothing is written.
    let pass = CopyPass(real: positional[1], copy: "/dev/null", state: "/dev/null")
    do { emit(try pass.survey(options: options)) } catch let e as GenError { refuse(e.id, e.message) } catch {
        refuse("io", "\(error)")
    }
case "route":
    let positional = args.filter { !$0.hasPrefix("--") }
    guard positional.count >= 4 else { refuse("usage", "usage: live-edit-gen route <real> <copy> <state>", code: 2) }
    let pass = CopyPass(real: positional[1], copy: positional[2], state: positional[3])
    let state: GenState
    do { state = try pass.loadState() } catch let e as GenError { refuse(e.id, e.message) } catch { refuse("io", "\(error)") }
    var tokenTypes: Set<String>? = nil
    if let i = args.firstIndex(of: "--tokens"), i + 1 < args.count {
        tokenTypes = Set(args[i + 1].split(separator: ",").map(String.init))
    }
    let classifier = RouteClassifier(
        real: positional[1], state: state, overrideOn: args.contains("--override") ? true : nil, tokenTypes: tokenTypes)
    setvbuf(stdout, nil, _IOLBF, 0)
    let warmStart = Date()
    classifier.warm()
    print(jsonLine(["ok": true, "ready": true, "warmMs": Int(Date().timeIntervalSince(warmStart) * 1000)]))
    while let line = readLine() {
        guard let request = try? JSONDecoder().decode(RouteRequest.self, from: Data(line.utf8)) else {
            print(jsonLine(["ok": false, "id": "bad-request", "error": "one JSON object per line: {\"files\": [...]}"]))
            continue
        }
        emit(classifier.classify(request))
    }
case "splice":
    guard args.count >= 5, let mode = SpliceMode(rawValue: args[2]) else {
        refuse("usage", "usage: live-edit-gen splice plan|apply|chain tagged|clean <file> <L:C> …", code: 2)
    }
    let path = args[3]
    guard let source = try? String(contentsOfFile: path, encoding: .utf8) else { refuse("io", "cannot read \(path)") }
    do {
        let splicer = try Splicer(path: path, source: source, mode: mode, key: args[4])
        switch args[1] {
        case "chain":
            print(jsonLine(try splicer.chainReport()))
        case "fields":
            print(jsonLine(try splicer.fieldsReport()))
        case "decl-plan":
            guard args.count >= 6 else { refuse("usage", "decl-plan needs <name>", code: 2) }
            print(jsonLine(try splicer.declPlan(name: args[5])))
        case "decl-apply":
            guard args.count >= 8 else { refuse("usage", "decl-apply needs <name> <expect> <new>", code: 2) }
            let (text, report) = try splicer.declApply(name: args[5], expect: args[6], new: args[7])
            if !args.contains("--dry"), report["unchanged"] as? Bool != true {
                do { try atomicWrite(text, to: path, ifStill: source) } catch is ChangedOnDisk {
                    refuse("claude-changed", "the file changed while the panel was writing it")
                } catch { refuse("io", "\(error)") }
            }
            print(jsonLine(report))
        case "insert", "remove":
            guard args.count >= 6,
                let spec = (try? JSONSerialization.jsonObject(with: Data(args[5].utf8))) as? [String: Any]
            else { refuse("usage", "\(args[1]) needs one JSON object", code: 2) }
            let (text, report) = args[1] == "insert" ? try splicer.insert(spec) : try splicer.remove(spec)
            if !args.contains("--dry") {
                do { try atomicWrite(text, to: path, ifStill: source) } catch is ChangedOnDisk {
                    refuse("claude-changed", "the file changed while the panel was writing it")
                } catch { refuse("io", "\(error)") }
            }
            print(jsonLine(report))
        case "plan":
            guard args.count >= 6 else { refuse("usage", "field missing", code: 2) }
            print(jsonLine(try splicer.plan(field: args[5])))
        case "apply":
            guard args.count >= 8 else { refuse("usage", "apply needs <field> <expect> <new>", code: 2) }
            let (text, report) = try splicer.apply(field: args[5], expect: args[6], new: args[7])
            if !args.contains("--dry"), report["unchanged"] as? Bool != true {
                do { try atomicWrite(text, to: path, ifStill: source) } catch is ChangedOnDisk {
                    refuse("claude-changed", "the file changed while the panel was writing it")
                } catch { refuse("io", "\(error)") }
            }
            print(jsonLine(report))
        default:
            refuse("usage", "unknown splice verb \(args[1])", code: 2)
        }
    } catch {
        refuse("splice", error.message)
    }
case "census-keys":
    guard args.count >= 3, let source = try? String(contentsOfFile: (args[1] as NSString).appendingPathComponent(args[2]), encoding: .utf8)
    else { refuse("usage", "usage: live-edit-gen census-keys <root> <rel>", code: 2) }
    print(jsonLine(["ok": true, "keys": viewKeys(source: source, rel: args[2]).map { "\($0.line):\($0.column)" }]))
case "census":
    guard args.count >= 3 else { refuse("usage", "usage: live-edit-gen census <root> <rel>...", code: 2) }
    print(jsonLine(census(root: args[1], rels: Array(args.dropFirst(2)))))
case "index":
    guard args.count >= 2 else { refuse("usage", "usage: live-edit-gen index <root>", code: 2) }
    do { emit(try buildIndex(root: args[1])) } catch let e as GenError { refuse(e.id, e.message) } catch {
        refuse("io", "\(error)")
    }
default:
    refuse("usage", "unknown verb \(verb)", code: 2)
}
