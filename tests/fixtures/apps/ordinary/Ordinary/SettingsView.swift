import SwiftUI

struct SettingsView: View {
    @AppStorage("showDates") private var showDates = true
    @AppStorage("fontSize") private var fontSize = 14.0

    var body: some View {
        Form {
            Toggle("Show dates in the list", isOn: $showDates)
            Slider(value: $fontSize, in: 11...24, step: 1) {
                Text("Text size")
            }
        }
        .formStyle(.grouped)
        .frame(width: 360)
        .padding()
    }
}
