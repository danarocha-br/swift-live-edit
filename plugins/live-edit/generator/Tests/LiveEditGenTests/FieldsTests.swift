import Foundation
import Testing
import SwiftParser
@testable import LiveEditGenCore

/// Spec 6.2's examples, each as a view on its own line (line 4, column 9), plus three Maccy shapes.
func fieldsSource(_ view: String) -> String {
    """
    import SwiftUI
    struct V: View {
        var body: some View {
            \(view)
        }
    }

    """
}

func leaves(_ view: String) throws -> [[String: Any]] {
    let splicer = try Splicer(path: "V.swift", source: fieldsSource(view), mode: .clean, key: "4:9")
    let report = try splicer.fieldsReport()
    return report["leaves"] as? [[String: Any]] ?? []
}

func summary(_ view: String) throws -> [String] {
    try leaves(view).map { "\($0["text"]!)|\($0["kind"]!)|\($0["family"] ?? "-")" }
}

@Suite struct FieldsTests {
    @Test func `a literal padding is one leaf of the spacing family`() throws {
        #expect(try summary("Text(\"a\").padding(14)") == ["\"a\"|string|text", "14|literal|spacing"])
    }

    @Test func `a call followed by an #if keeps its arguments and the modifiers outside the #if`() throws {
        let view = "Card(title: \"Today\").padding(4)\n#if DEBUG\n.border(.red)\n#endif\n.opacity(0.5)"
        let found = try leaves(view)
        #expect(found.map { $0["text"] as? String } == ["\"Today\"", "4", "0.5"])
        #expect(found.map { $0["id"] as? String } == ["@0.Card.0", "@1.padding.0", "@2.opacity.0"])
        #expect(found[0]["label"] as? String == "title")
    }

    @Test func `a Bool literal argument is a bool leaf`() throws {
        let found = try leaves("Row(title: \"a\", showsAddButton: false)")
        #expect(found.map { "\($0["text"]!)|\($0["kind"]!)" } == ["\"a\"|string", "false|bool"])
        #expect(found[1]["label"] as? String == "showsAddButton")
    }

    @Test func `an edge set is its own leaf, apart from the amount`() throws {
        #expect(try summary("Text(\"a\").padding(.horizontal, Space.s3)") == [
            "\"a\"|string|text", ".horizontal|member|edges", "Space.s3|member|spacing",
        ])
    }

    @Test func `a font helper call gives the helper, the size and the weight`() throws {
        let found = try leaves("Text(\"a\").font(.ui(FontSize.body, weight: TypeWeight.medium))")
        let rows = found.map { "\($0["text"]!)|\($0["kind"]!)|\($0["family"] ?? "-")" }
        #expect(rows == ["\"a\"|string|text", "ui|helper|fontHelper", "FontSize.body|member|fontSize",
                         "TypeWeight.medium|member|weight"])
        let parents = found[2]["parents"] as? [[String: Any]]
        #expect(parents?.first?["kind"] as? String == "call")
        #expect(parents?.first?["fixed"] as? String == "ui")
    }

    @Test func `a ternary gives one leaf per branch and keeps the condition as fixed text`() throws {
        let found = try leaves("Circle().fill(isOn ? Color.accent : .surfaceStrong)")
        #expect(found.map { $0["text"] as? String } == ["Color.accent", ".surfaceStrong"])
        #expect(found.map { $0["family"] as? String } == ["colour", "colour"])
        let p0 = (found[0]["parents"] as? [[String: Any]])?.first
        let p1 = (found[1]["parents"] as? [[String: Any]])?.first
        #expect(p0?["fixed"] as? String == "isOn")
        #expect(p0?["branch"] as? String == "then")
        #expect(p1?["branch"] as? String == "else")
        #expect(p0?["conditionLine"] as? Int == 4)
        #expect(found[0]["id"] as? String == "@1.fill.0/t")
    }

    @Test func `arithmetic gives one leaf per operand and keeps the operator`() throws {
        let found = try leaves("Text(\"a\").padding(Space.s3 + 16)")
        #expect(found.dropFirst().map { $0["text"] as? String } == ["Space.s3", "16"])
        #expect(found.dropFirst().map { $0["kind"] as? String } == ["member", "literal"])
        let p = (found[1]["parents"] as? [[String: Any]])?.first
        #expect(p?["kind"] as? String == "arithmetic")
        #expect(p?["fixed"] as? String == "+")
    }

    @Test func `a literal frame width is a size leaf`() throws {
        #expect(try summary("Image(systemName: \"x\").frame(width: 34)") == ["\"x\"|string|text", "34|literal|size"])
    }

    @Test func `infinity is its own kind`() throws {
        #expect(try summary("Rectangle().frame(maxWidth: .infinity)") == [".infinity|infinity|size"])
    }

    @Test func `an interpolated text lists its literal and expression parts`() throws {
        let found = try leaves("Text(\"Due \\(row.title)!\")")
        #expect(found.count == 1)
        #expect(found[0]["kind"] as? String == "interpolation")
        let segs = (found[0]["segments"] as? [[String: Any]])?.map { "\($0["kind"]!):\($0["text"]!)" }
        #expect(segs == ["text:Due ", "expr:\\(row.title)", "text:!"])
    }

    @Test func `a localized string is a text leaf on its literal`() throws {
        let found = try leaves("Text(String(localized: \"Theme\"))")
        #expect(found.map { "\($0["text"]!)|\($0["kind"]!)" } == ["\"Theme\"|localized"])
    }

    @Test func `a colour with opacity gives the colour and the number`() throws {
        #expect(try summary("Rectangle().background(.black.opacity(0.25))") == [".black|member|colour", "0.25|literal|number"])
    }

    @Test func `a colour built by a call is one leaf`() throws {
        #expect(try summary("Rectangle().fill(Color(nsColor: .windowBackgroundColor))") == [
            "Color(nsColor: .windowBackgroundColor)|colour|colour",
        ])
    }

    @Test func `a closure argument is not a value`() throws {
        #expect(try summary("VStack(spacing: 8) { Text(\"a\") }.background { Color.red }") == ["8|literal|spacing"])
    }

    @Test func `a radius inside a background shape is found`() throws {
        #expect(try summary("Text(\"a\").background(RoundedRectangle(cornerRadius: 8).fill(.red))") == [
            "\"a\"|string|text", "8|literal|radius", ".red|member|colour",
        ])
    }

    // Maccy's shapes.
    @Test func `Maccy: a system font size and weight`() throws {
        #expect(try summary("Text(\"a\").font(.system(size: 13, weight: .semibold))") == [
            "\"a\"|string|text", "system|helper|fontHelper", "13|literal|fontSize", ".semibold|member|weight",
        ])
    }

    @Test func `Maccy: a frame width from a name`() throws {
        #expect(try summary("Image(nsImage: image).frame(width: imageSize)") == ["image|name|-", "imageSize|name|size"])
    }

    @Test func `Maccy: a ternary on a colour`() throws {
        #expect(try summary("Text(\"a\").foregroundStyle(isSelected ? Color.white : .primary)") == [
            "\"a\"|string|text", "Color.white|member|colour", ".primary|member|colour",
        ])
    }

    @Test func `a text style and a fontWeight constant`() throws {
        #expect(try summary("Text(\"a\").font(.title).fontWeight(.medium)") == [
            "\"a\"|string|text", ".title|member|textStyle", ".medium|member|weight",
        ])
    }

    // The splice by leaf id.
    @Test func `a leaf id writes only its range, and an unchanged value writes nothing`() throws {
        let source = fieldsSource("Circle().fill(isOn ? Color.accent : .surfaceStrong).padding(Space.s3 + 16)")
        let splicer = try Splicer(path: "V.swift", source: source, mode: .clean, key: "4:9")
        let (text, report) = try splicer.apply(field: "@2.padding.0/r", expect: "16", new: "18")
        #expect(text == source.replacingOccurrences(of: "+ 16", with: "+ 18"))
        #expect(report["kind"] as? String == "literal")
        let (same, again) = try splicer.apply(field: "@1.fill.0/e", expect: ".surfaceStrong", new: ".surfaceStrong")
        #expect(same == source)
        #expect(again["unchanged"] as? Bool == true)
        #expect(throws: SpliceFailure.self) { try splicer.apply(field: "@1.fill.0/e", expect: ".other", new: ".red") }
        let (branch, _) = try splicer.apply(field: "@1.fill.0/e", expect: ".surfaceStrong", new: ".surface")
        #expect(branch == source.replacingOccurrences(of: ".surfaceStrong", with: ".surface"))
    }

    @Test func `an interpolation's literal part is written escaped, and its expression part is refused`() throws {
        let source = fieldsSource("Text(\"Due \\(row.title)!\")")
        let splicer = try Splicer(path: "V.swift", source: source, mode: .clean, key: "4:9")
        let (text, _) = try splicer.apply(field: "@0.Text.0#0", expect: "Due ", new: "Ends \"on\" ")
        #expect(text.contains("Text(\"Ends \\\"on\\\" \\(row.title)!\")"))
        #expect(throws: SpliceFailure.self) { try splicer.apply(field: "@0.Text.0#1", expect: "x", new: "y") }
        #expect(throws: SpliceFailure.self) { try splicer.apply(field: "@0.Text.0", expect: "x", new: "y") }
    }

    @Test func `a localized literal and a font helper are written`() throws {
        let source = fieldsSource("Text(String(localized: \"Theme\")).font(.ui(FontSize.body))")
        let splicer = try Splicer(path: "V.swift", source: source, mode: .clean, key: "4:9")
        let (text, _) = try splicer.apply(field: "@0.Text.0", expect: "\"Theme\"", new: "Look")
        #expect(text.contains("String(localized: \"Look\")"))
        let (font, _) = try splicer.apply(field: "@1.font.0/n", expect: "ui", new: "display")
        #expect(font.contains(".font(.display(FontSize.body))"))
        #expect(throws: SpliceFailure.self) { try splicer.apply(field: "@1.font.0/n", expect: "ui", new: "display()") }
    }

    @Test func `infinity and an expression are refused by id`() throws {
        let source = fieldsSource("Rectangle().frame(maxWidth: .infinity).opacity(model.level)")
        let splicer = try Splicer(path: "V.swift", source: source, mode: .clean, key: "4:9")
        #expect(throws: SpliceFailure.self) { try splicer.apply(field: "@1.frame.0", expect: ".infinity", new: "20") }
    }

    @Test func `the old field names still answer`() throws {
        let source = fieldsSource("Text(\"a\").padding(.top, 8).foregroundStyle(.red)")
        let splicer = try Splicer(path: "V.swift", source: source, mode: .clean, key: "4:9")
        #expect(try splicer.plan(field: "paddingTop")["old"] as? String == "8")
        #expect(try splicer.plan(field: "foreground")["old"] as? String == ".red")
        #expect(try splicer.plan(field: "text")["old"] as? String == "\"a\"")
    }

    // Step 5: a metric on its declaration.
    @Test func `a metric's declaration is written on its value, and the name survives`() throws {
        let source = """
            enum FilterStepperMetrics {
                static let inset: CGFloat = 4
                static let gap = Space.s2
                static let radius = Radius.lg - inset
                static let label = "Today"
            }

            """
        let a = try Splicer(path: "M.swift", source: source, mode: .clean, key: "2:1")
        #expect(try a.declPlan(name: "inset")["kind"] as? String == "literal")
        let (text, _) = try a.declApply(name: "inset", expect: "4", new: "Space.s1")
        #expect(text.contains("static let inset: CGFloat = Space.s1"))
        #expect(text.utf8.count == source.utf8.count + "Space.s1".utf8.count - 1)
        let b = try Splicer(path: "M.swift", source: source, mode: .clean, key: "3:1")
        #expect(try b.declPlan(name: "gap")["kind"] as? String == "member")
        let c = try Splicer(path: "M.swift", source: source, mode: .clean, key: "4:1")
        #expect(try c.declPlan(name: "radius")["kind"] as? String == "expression")
        #expect(throws: SpliceFailure.self) { try c.declApply(name: "radius", expect: "Radius.lg - inset", new: "4") }
        let d = try Splicer(path: "M.swift", source: source, mode: .clean, key: "5:1")
        let (label, _) = try d.declApply(name: "label", expect: "\"Today\"", new: "Now")
        #expect(label.contains("static let label = \"Now\""))
        #expect(throws: SpliceFailure.self) { try a.declPlan(name: "gap") }  // not on line 2
    }

    // Slice 7 step 8: an environment key's default, for "Change the default…"; a plain stored `var` is no declaration.
    @Test func `an environment key's default is written on its value`() throws {
        let source = """
            extension EnvironmentValues {
                @Entry public var contentMargin: CGFloat = Space.gutter
                var plain: CGFloat = 4
            }

            """
        let a = try Splicer(path: "K.swift", source: source, mode: .clean, key: "2:1")
        #expect(try a.declPlan(name: "contentMargin")["kind"] as? String == "member")
        let (text, _) = try a.declApply(name: "contentMargin", expect: "Space.gutter", new: "14")
        #expect(text.contains("@Entry public var contentMargin: CGFloat = 14"))
        let b = try Splicer(path: "K.swift", source: source, mode: .clean, key: "3:1")
        #expect(throws: SpliceFailure.self) { try b.declPlan(name: "plain") }
    }

    // Step 6: the branch recorder.
    @Test func `the recorder wraps value ternaries only, never a builder if or a closure`() throws {
        let source = """
            import SwiftUI
            struct V: View {
                var body: some View {
                    VStack {
                        if isOn { Text("a") } else { Text("b") }
                        Text(isToday ? "Total today" : "Day total")
                            .foregroundStyle(interaction == .hovered ? Color.accent : .surface)
                            .onTapGesture { flag = flag ? false : true }
                    }
                }
            }

            """
        let tree = Parser.parse(source: source)
        let tagger = Tagger(tree: tree, file: "App/V.swift", module: "App", viewModifiers: builtinViewModifiers)
        tagger.walk(tree)
        let inserted = applying(branchInsertions(tree: tree, rel: "App/V.swift", module: "App", entries: tagger.entries), to: source)
        #expect(inserted.contains("Text(__cond(\"App/V.swift:6:18\", isToday) ? \"Total today\" : \"Day total\")"))
        #expect(inserted.contains(".foregroundStyle(__cond(\"App/V.swift:7:34\", interaction == .hovered) ? Color.accent : .surface)"))
        #expect(inserted.contains("if isOn {"))
        #expect(inserted.contains("flag = flag ? false : true"))
        #expect(inserted.components(separatedBy: "__cond(").count == 3)
        #expect(inserted.split(separator: "\n").count == source.split(separator: "\n").count)
    }
}
