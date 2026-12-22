// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "Clutch",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "Clutch", targets: ["Clutch"]),
        .executable(name: "clutch-mcp", targets: ["ClutchLauncher"]),
    ],
    dependencies: [
        .package(url: "https://github.com/sparkle-project/Sparkle", exact: "2.10.1"),
    ],
    targets: [
        .executableTarget(
            name: "Clutch",
            dependencies: [.product(name: "Sparkle", package: "Sparkle")],
            // Sparkle.framework is in Contents/Frameworks in the app, and next to the binary with `swift run`.
            linkerSettings: [
                .unsafeFlags(["-Xlinker", "-rpath", "-Xlinker", "@executable_path/../Frameworks"]),
                .unsafeFlags(["-Xlinker", "-rpath", "-Xlinker", "@loader_path"], .when(configuration: .debug)),
            ]
        ),
        .executableTarget(name: "ClutchLauncher"),
    ]
)
