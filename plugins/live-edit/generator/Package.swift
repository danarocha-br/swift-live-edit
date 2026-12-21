// swift-tools-version: 6.1
import PackageDescription

// live-edit's generator: the tagged copy, the data-path scan and the value splice.
// Built from this source on first run (plan 5.1, 14.2 row 6); swift-syntax is fetched once.
let package = Package(
    name: "live-edit-gen",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "live-edit-gen", targets: ["live-edit-gen"]),
        .library(name: "LiveEditGenCore", targets: ["LiveEditGenCore"]),
    ],
    dependencies: [
        .package(url: "https://github.com/swiftlang/swift-syntax.git", exact: "604.0.0")
    ],
    targets: [
        .target(
            name: "LiveEditGenCore",
            dependencies: [
                .product(name: "SwiftSyntax", package: "swift-syntax"),
                .product(name: "SwiftParser", package: "swift-syntax"),
                .product(name: "SwiftOperators", package: "swift-syntax"),
            ]),
        .executableTarget(name: "live-edit-gen", dependencies: ["LiveEditGenCore"]),
        .testTarget(name: "LiveEditGenTests", dependencies: ["LiveEditGenCore"]),
    ]
)
