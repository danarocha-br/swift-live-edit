import SwiftParser
import Testing
@testable import LiveEditGenCore

/// Slice 9 step 4 (#37 Q5): a layer whose call is followed by a `#if … #endif` is named by the call, as Fields read it,
/// not by its whole source. The shape is the trial's `InboxPage`: `InboxView(…)` then `#if DEBUG .contextMenu {…} #endif`.
@Suite struct TaggerTests {
    func entries(_ source: String) -> [Entry] {
        let tree = Parser.parse(source: source)
        let tagger = Tagger(tree: tree, file: "App/Page.swift", module: "App", viewModifiers: builtinViewModifiers)
        tagger.walk(tree)
        return tagger.entries
    }

    @Test func `a call followed by an #if is named by the call`() throws {
        let source = """
            import SwiftUI

            struct Page: View {
                var body: some View {
                    InboxView(
                        model: model, isActive: true,
                        addBlock: { add($0) }
                    )
                    .padding(4)
                    #if DEBUG
                        .contextMenu {
                            Button("Reset") { reset() }
                        }
                    #endif
                    .opacity(0.5)
                }
            }
            """
        let page = try #require(entries(source).first { $0.line == 5 })
        #expect(page.name == "InboxView")
        #expect(page.modifiers == [".padding(4)", ".opacity(0.5)"])  // the #if's own modifiers are left out, as in Fields
    }

    @Test func `a call with no #if is named as before`() throws {
        let source = """
            import SwiftUI

            struct Page: View {
                var body: some View {
                    InboxView(model: model).padding(4)
                }
            }
            """
        let page = try #require(entries(source).first { $0.line == 5 })
        #expect(page.name == "InboxView")
        #expect(page.modifiers == [".padding(4)"])
    }
}
