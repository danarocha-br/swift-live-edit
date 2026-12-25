import SwiftUI

/// The mark beside a pinned note. It is also the view that lets Swift Live Edit put its runtime in `Design`, beside the metric.
public struct PinMark: View {
    public init() {}

    public var body: some View {
        Image(systemName: "pin.fill")
            .font(.caption)
            .foregroundStyle(.orange)
    }
}
