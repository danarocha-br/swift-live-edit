// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "NoteViews",
    platforms: [.macOS(.v15)],
    products: [.library(name: "NoteViews", targets: ["NoteViews"])],
    dependencies: [.package(path: "../Design")],
    targets: [.target(name: "NoteViews", dependencies: ["Design"])]
)
