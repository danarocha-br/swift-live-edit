// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "NotesKit",
    platforms: [.macOS(.v15)],
    products: [.library(name: "NotesKit", targets: ["NotesKit"])],
    targets: [
        .target(name: "NotesKit"),
        .executableTarget(name: "preview"),
        .executableTarget(name: "seed"),
    ]
)
