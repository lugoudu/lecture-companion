// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "LectureCompanionNative",
    platforms: [.macOS(.v26)],
    products: [
        .executable(name: "LectureCompanion", targets: ["LectureCompanionNative"])
    ],
    targets: [
        .executableTarget(
            name: "LectureCompanionNative",
            path: "Sources/LectureCompanionNative",
            swiftSettings: [.swiftLanguageMode(.v6)]
        )
    ]
)
