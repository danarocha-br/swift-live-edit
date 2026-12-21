import Foundation
import Testing
@testable import LiveEditGenCore

/// A view body whose expression starts at 4:9, as the other splice tests.
func body(_ expression: String) -> String {
    "import SwiftUI\nstruct V: View {\n    var body: some View {\n        \(expression)\n    }\n}\n"
}

func inserted(_ source: String, _ spec: [String: Any], key: String = "4:9") throws -> String {
    try Splicer(path: "V.swift", source: source, mode: .clean, key: key).insert(spec).text
}

func removed(_ source: String, _ spec: [String: Any], key: String = "4:9") throws -> String {
    try Splicer(path: "V.swift", source: source, mode: .clean, key: key).remove(spec).text
}

nonisolated(unsafe) let typeStyleParams: [[String: Any]] = [
    ["name": "role", "type": "FontRole"], ["name": "size", "type": "CGFloat"],
    ["name": "weight", "label": "weight", "type": "Font.Weight", "defaultValue": "TypeWeight.regular"],
    ["name": "lineHeight", "label": "lineHeight", "type": "CGFloat"],
]

@Suite struct SpliceInsertTests {
    static let full =
        #"Text("a").font(.body).foregroundStyle(.red).lineLimit(2).padding(8).frame(width: 10).background(.blue).opacity(0.5)"#

    @Test(arguments: [
        ("kerning", "1", #".foregroundStyle(.red).kerning(1).lineLimit(2)"#),
        ("lineSpacing", "2", ".lineLimit(2).lineSpacing(2).padding(8)"),
        ("padding", ".top, 4", ".padding(8).padding(.top, 4).frame(width: 10)"),
        ("frame", "height: 4", ".frame(width: 10).frame(height: 4).background(.blue)"),
        ("border", ".red", ".background(.blue).border(.red).opacity(0.5)"),
        ("shadow", "radius: 2", ".opacity(0.5).shadow(radius: 2)"),
    ])
    func `each group lands after the last modifier of its group or an earlier one`(
        name: String, args: String, expected: String
    ) throws {
        let text = try inserted(body(Self.full), ["modifier": name, "args": args])
        #expect(text.contains(expected))
    }

    @Test func `in a style's body an offset moves the label: before padding and background, not last`() throws {
        let style = #"configuration.label.font(.body).foregroundStyle(.red).lineLimit(1).padding(8).frame(height: 24).background(.blue).opacity(0.5)"#
        let text = try inserted(body(style), ["modifier": "offset", "args": "y: 1"])
        #expect(text.contains(".lineLimit(1).offset(y: 1).padding(8)"))
        let view = try inserted(body(#"Text("a").padding(8).background(.blue).opacity(0.5)"#), ["modifier": "offset", "args": "y: 1"])
        #expect(view.contains(".opacity(0.5).offset(y: 1)"))
    }

    @Test func `the view's own modifier goes right after the view, before any other`() throws {
        let text = try inserted(body(#"Text("a").padding().opacity(0.5)"#), ["modifier": "font", "args": ".body"])
        #expect(text.contains(#"Text("a").font(.body).padding().opacity(0.5)"#))
    }

    @Test func `a modifier outside the groups goes last; .fixedSize and .id keep their place`() throws {
        let source = body(#"Text("a").fixedSize().font(.body).id(1).padding()"#)
        #expect(try inserted(source, ["modifier": "lineSpacing", "args": "2"])
            .contains(#"Text("a").fixedSize().font(.body).lineSpacing(2).id(1).padding()"#))
        #expect(try inserted(source, ["modifier": "opacity", "args": "0.5"])
            .contains(#".id(1).padding().opacity(0.5)"#))
        #expect(try inserted(source, ["modifier": "controlSize", "args": ".small"])
            .contains(#".padding().controlSize(.small)"#))
        let after = try inserted(body(#"Text("a").padding().id(2).fixedSize()"#), ["modifier": "background", "args": ".red"])
        #expect(after.contains(#"Text("a").padding().background(.red).id(2).fixedSize()"#))
    }

    @Test func `a one-per-line chain gets a new indented line`() throws {
        let source = "import SwiftUI\nstruct V: View {\n    var body: some View {\n        Text(\"a\")\n            .font(.body)\n            .padding(8) // pad\n    }\n}\n"
        let middle = try inserted(source, ["modifier": "lineSpacing", "args": "2"])
        #expect(middle.contains("            .font(.body)\n            .lineSpacing(2)\n            .padding(8) // pad\n"))
        let last = try inserted(source, ["modifier": "opacity", "args": "0.5"])
        #expect(last.contains("            .padding(8) // pad\n            .opacity(0.5)\n    }"))
    }

    @Test func `a block with no modifiers gets a new line at its indent`() throws {
        let source = "import SwiftUI\nstruct V: View {\n    var body: some View {\n        VStack {\n            Text(\"a\")\n        }\n    }\n}\n"
        let text = try inserted(source, ["modifier": "padding", "args": "8"])
        #expect(text.contains("        }\n        .padding(8)\n    }"))
    }

    @Test func `request 15: .lineSpacing(2) lands inline after .foregroundStyle(.textMuted)`() throws {
        let source = """
            import SwiftUI
            struct V: View {
                var body: some View {
                    Text(
                        "Used for estimated and actual costs on projects that inherit this rate, including hours already recorded."
                    )
                    .font(.ui(FontSize.small)).foregroundStyle(.textMuted).fixedSize(horizontal: false, vertical: true)
                }
            }

            """
        let splicer = try Splicer(path: "PersonRateField.swift", source: source, mode: .clean, key: "4:9")
        let (text, report) = try splicer.insert([
            "modifier": "lineSpacing", "args": "2", "expectChain": ["font", "foregroundStyle", "fixedSize"],
        ])
        #expect(text == source.replacingOccurrences(
            of: ".foregroundStyle(.textMuted).fixedSize", with: ".foregroundStyle(.textMuted).lineSpacing(2).fixedSize"))
        #expect(report["line"] as? Int == 7)
        #expect(report["start"] as? Int == report["end"] as? Int)
        #expect(report["text"] as? String == ".lineSpacing(2)")
    }

    @Test func `one byte range: the rest of the file is byte-identical`() throws {
        let source = body(Self.full)
        let splicer = try Splicer(path: "V.swift", source: source, mode: .clean, key: "4:9")
        let (text, report) = try splicer.insert(["modifier": "lineSpacing", "args": "2"])
        let start = report["start"] as! Int
        let piece = report["text"] as! String
        var bytes = Array(source.utf8)
        bytes.insert(contentsOf: Array(piece.utf8), at: start)
        #expect(String(decoding: bytes, as: UTF8.self) == text)
    }

    @Test func `a stale chain, a bad value or a bad name is refused`() throws {
        let source = body(#"Text("a").padding()"#)
        #expect(throws: SpliceFailure.self) {
            try inserted(source, ["modifier": "font", "args": ".body", "expectChain": ["padding", "opacity"]])
        }
        #expect(throws: SpliceFailure.self) { try inserted(source, ["modifier": "font", "args": ".body)("]) }
        #expect(throws: SpliceFailure.self) { try inserted(source, ["modifier": "fo nt", "args": ".body"]) }
    }

    // MARK: Init arguments

    @Test(arguments: [
        ("VStack {", ["argument": "spacing", "value": "Space.s"], "VStack(spacing: Space.s) {"),
        ("VStack(spacing: 4) {", ["argument": "alignment", "value": ".leading"], "VStack(alignment: .leading, spacing: 4) {"),
        ("HStack(alignment: .top) {", ["argument": "spacing", "value": "8"], "HStack(alignment: .top, spacing: 8) {"),
        ("LazyVStack() {", ["argument": "spacing", "value": "8"], "LazyVStack(spacing: 8) {"),
    ] as [(String, [String: String], String)])
    func `an init argument goes in SwiftUI's order`(head: String, spec: [String: String], expected: String) throws {
        let source = body("\(head)\n            Text(\"a\")\n        }")
        #expect(try inserted(source, spec).contains(expected))
    }

    @Test func `a shape's argument, multi-line arguments, and refusals`() throws {
        #expect(try inserted(body("RoundedRectangle(cornerRadius: 4)"), ["argument": "style", "value": ".continuous"])
            .contains("RoundedRectangle(cornerRadius: 4, style: .continuous)"))
        let lines = body("VStack(\n            spacing: 4\n        ) {\n            Text(\"a\")\n        }")
        #expect(try inserted(lines, ["argument": "alignment", "value": ".leading"])
            .contains("VStack(\n            alignment: .leading,\n            spacing: 4\n        ) {"))
        #expect(throws: SpliceFailure.self) {
            try inserted(body("VStack(spacing: 4) {\n            Text(\"a\")\n        }"), ["argument": "spacing", "value": "8"])
        }
        #expect(throws: SpliceFailure.self) { try inserted(body("Card {\n        }"), ["argument": "spacing", "value": "8"]) }
    }

    // MARK: Font modifiers

    @Test func `a whole font modifier call is filled in the declaration's order, as group 1`() throws {
        let source = body(#"Text("a").padding()"#)
        let text = try inserted(source, [
            "call": "typeStyle", "params": typeStyleParams,
            "values": ["role": ".body", "size": "FontSize.small", "lineHeight": "LineHeight.small"],
        ])
        #expect(text.contains(#"Text("a").typeStyle(.body, FontSize.small, lineHeight: LineHeight.small).padding()"#))
    }

    @Test func `a font modifier call with a required argument nothing fills is refused with a reason`() throws {
        let source = body(#"Text("a").padding()"#)
        do {
            _ = try inserted(source, [
                "call": "typeStyle", "params": typeStyleParams, "values": ["role": ".body", "size": "FontSize.small"],
            ])
            Issue.record("expected a refusal")
        } catch let error as SpliceFailure {
            #expect(error.message == "`typeStyle` needs `lineHeight:`, and nothing fills it")
        }
    }

    @Test func `an argument joins an existing font modifier call; the font modifier counts as group 1`() throws {
        let source = body(#"Text("a").typeStyle(.body, 13, lineHeight: 18).padding()"#)
        #expect(try inserted(source, ["argument": "weight", "value": ".bold", "in": "typeStyle", "params": typeStyleParams])
            .contains(".typeStyle(.body, 13, weight: .bold, lineHeight: 18)"))
        #expect(try inserted(source, ["modifier": "foregroundStyle", "args": ".red", "fontModifiers": ["typeStyle"]])
            .contains(".typeStyle(.body, 13, lineHeight: 18).foregroundStyle(.red).padding()"))
        #expect(throws: SpliceFailure.self) {
            try inserted(source, ["call": "typeStyle", "params": typeStyleParams, "values": ["role": ".body"]])
        }
    }

    // MARK: Remove

    @Test func `remove a modifier inline or on its own line`() throws {
        #expect(try removed(body(#"Text("a").font(.body).lineSpacing(2).padding()"#), [
            "modifier": "lineSpacing", "expect": ".lineSpacing(2)",
        ]).contains(#"Text("a").font(.body).padding()"#))
        let lines = "import SwiftUI\nstruct V: View {\n    var body: some View {\n        Text(\"a\")\n            // keep\n            .lineSpacing(2) // spacing\n            .padding()\n    }\n}\n"
        #expect(try removed(lines, ["modifier": "lineSpacing", "expect": ".lineSpacing(2)"])
            .contains("        Text(\"a\")\n            // keep\n            .padding()\n"))
    }

    @Test func `remove picks the named copy among same-named modifiers`() throws {
        let source = body(#"Text("a").padding(.top, 4).padding(8)"#)
        #expect(try removed(source, ["modifier": "padding", "expect": ".padding(.top, 4)"]).contains(#"Text("a").padding(8)"#))
        #expect(try removed(source, ["modifier": "padding", "expect": ".padding(8)", "index": 1])
            .contains(#"Text("a").padding(.top, 4)"#))
    }

    @Test func `remove an argument: middle, last, the only one before a trailing closure`() throws {
        let stack = "\n            Text(\"a\")\n        }"
        #expect(try removed(body("VStack(alignment: .leading, spacing: 4) {" + stack), [
            "argument": "alignment", "expect": ".leading",
        ]).contains("VStack(spacing: 4) {"))
        #expect(try removed(body("VStack(alignment: .leading, spacing: 4) {" + stack), [
            "argument": "spacing", "expect": "4",
        ]).contains("VStack(alignment: .leading) {"))
        #expect(try removed(body("VStack(spacing: 4) {" + stack), ["argument": "spacing", "expect": "4"])
            .contains("VStack {\n"))
        #expect(try removed(body(#"Text("a").typeStyle(.body, 13, weight: .bold, lineHeight: 18)"#), [
            "argument": "weight", "in": "typeStyle", "expect": ".bold", "params": typeStyleParams,
        ]).contains(".typeStyle(.body, 13, lineHeight: 18)"))
    }

    @Test func `remove refuses a stale value and a required argument`() throws {
        #expect(throws: SpliceFailure.self) {
            try removed(body(#"Text("a").lineSpacing(3)"#), ["modifier": "lineSpacing", "expect": ".lineSpacing(2)"])
        }
        #expect(throws: SpliceFailure.self) {
            try removed(body(#"Text("a").typeStyle(.body, 13, lineHeight: 18)"#), [
                "argument": "lineHeight", "in": "typeStyle", "expect": "18", "params": typeStyleParams,
            ])
        }
        #expect(throws: SpliceFailure.self) {
            try removed(body(#"Text("a").padding()"#), ["modifier": "lineSpacing", "expect": ".lineSpacing(2)"])
        }
    }

    @Test func `fields reports the chain's groups and layout`() throws {
        let splicer = try Splicer(path: "V.swift", source: body(#"Text("a").font(.body).fixedSize().padding(8)"#), mode: .clean,
                                  key: "4:9")
        let chain = try splicer.fieldsReport()["chain"] as! [[String: Any]]
        #expect(chain.map { $0["name"] as? String } == ["font", "fixedSize", "padding"])
        #expect(chain.map { $0["group"] as? Double } == [1, nil, 3])
        #expect(chain[2]["text"] as? String == ".padding(8)")
    }
}
