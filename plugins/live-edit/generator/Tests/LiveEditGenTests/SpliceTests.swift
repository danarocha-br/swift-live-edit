import Foundation
import Testing
@testable import LiveEditGenCore

let spliceSource = """
    import SwiftUI
    struct V: View {
        var body: some View {
            Text("Olá → é").padding(.top, 8).foregroundStyle(.red)
        }
    }

    """

@Suite struct SpliceTests {
    @Test(arguments: ["24)(", "1 +", "24, y: 3"])
    func `a value that is not one expression is refused`(value: String) {
        #expect(throws: SpliceFailure.self) { try Splicer.checkSingleExpression(value) }
    }

    @Test(arguments: ["24", "-4", "Spacing.lg", ".red"])
    func `a single expression is accepted`(value: String) throws {
        try Splicer.checkSingleExpression(value)
    }

    @Test func `UTF-8 and UTF-16 columns hold on a line with é and an arrow`() throws {
        let splicer = try Splicer(path: "V.swift", source: spliceSource, mode: .clean, key: "4:9")
        let plan = try splicer.plan(field: "paddingTop")
        #expect(plan["old"] as? String == "8")
        #expect(plan["line"] as? Int == 4)
        // `        Text("Olá → é").padding(.top, ` : 8 spaces + 31 more characters; á, → and é take 2, 3 and 2 bytes.
        let prefix = "        Text(\"Olá → é\").padding(.top, "
        #expect(plan["column"] as? Int == prefix.utf8.count + 1)
        #expect(plan["column16"] as? Int == prefix.utf16.count)
        let fg = try splicer.plan(field: "foreground")
        #expect(fg["kind"] as? String == "member")
        #expect(fg["nameColumn16"] as? Int == (prefix + "8).foregroundStyle(.").utf16.count)
    }

    @Test func `apply changes one byte range, and refuses a stale value`() throws {
        let splicer = try Splicer(path: "V.swift", source: spliceSource, mode: .clean, key: "4:9")
        let (text, _) = try splicer.apply(field: "paddingTop", expect: "8", new: "Spacing.lg")
        #expect(text == spliceSource.replacingOccurrences(of: ".top, 8)", with: ".top, Spacing.lg)"))
        #expect(throws: SpliceFailure.self) { try splicer.apply(field: "paddingTop", expect: "9", new: "4") }
        let (renamed, _) = try splicer.apply(field: "text", expect: "\"Olá → é\"", new: "Teste")
        #expect(renamed.contains("Text(\"Teste\")"))
    }

    @Test func `tagged mode finds the expression by its tag`() throws {
        let tagged = spliceSource.replacingOccurrences(
            of: "Text(\"Olá → é\").padding(.top, 8).foregroundStyle(.red)",
            with: "__src(Text(\"Olá → é\").padding(.top, 8).foregroundStyle(.red), \"\\(#fileID):4:9\")")
        let splicer = try Splicer(path: "V.swift", source: tagged, mode: .tagged, key: "4:9")
        #expect(try splicer.plan(field: "paddingTop")["old"] as? String == "8")
    }
}

@Suite struct AtomicWriteTests {
    @Test func `a write that landed after the read is never overwritten`() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("aw-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let path = dir.appendingPathComponent("V.swift").path
        try "let a = 1\n".write(toFile: path, atomically: false, encoding: .utf8)
        try "let a = 1 // Claude\n".write(toFile: path, atomically: false, encoding: .utf8)  // after the splice read "let a = 1"
        #expect(throws: ChangedOnDisk.self) { try atomicWrite("let a = 2\n", to: path, ifStill: "let a = 1\n") }
        #expect(try String(contentsOfFile: path, encoding: .utf8) == "let a = 1 // Claude\n")
        #expect(try FileManager.default.contentsOfDirectory(atPath: dir.path) == ["V.swift"])  // no temp file left
        try atomicWrite("let a = 3\n", to: path, ifStill: "let a = 1 // Claude\n")
        #expect(try String(contentsOfFile: path, encoding: .utf8) == "let a = 3\n")
    }
}
