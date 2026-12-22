// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "Clutch",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "Clutch", targets: ["Clutch"]),
        .executable(name: "clutch-mcp", targets: ["ClutchLauncher"]),
    ],
    targets: [
        .executableTarget(name: "Clutch"),
        .executableTarget(name: "ClutchLauncher"),
    ]
)
