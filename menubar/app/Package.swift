// swift-tools-version: 6.0
// The crashwarden menu-bar app: the count of crashes needing triage, the health of the
// agents that keep, sort and pull them, and a few actions. A tested core, a thin live layer, and
// the executable.
import PackageDescription

let package = Package(
  name: "CrashwardenMenubar",
  platforms: [.macOS(.v14)],
  products: [.executable(name: "crashwarden-menubar", targets: ["crashwarden-menubar"])],
  dependencies: [.package(path: "../../menubar_kit/swift")],
  targets: [
    .target(
      name: "MenubarCore", dependencies: [.product(name: "MenubarKitCore", package: "swift")]),
    .target(
      name: "MenubarLive",
      dependencies: [
        "MenubarCore",
        .product(name: "MenubarKitCore", package: "swift"),
        .product(name: "MenubarKitViews", package: "swift"),
      ]),
    .executableTarget(name: "crashwarden-menubar", dependencies: ["MenubarCore", "MenubarLive"]),
    // The unit tests never see the live layer: the tripwire that keeps every test off the
    // real host, since nothing they can reach runs a process or reads a real file.
    .testTarget(
      name: "MenubarCoreTests",
      dependencies: ["MenubarCore", .product(name: "MenubarKitCore", package: "swift")]),
    // The live layer's smoke tests at its file boundary and its drawing: files in a
    // temporary folder of each test's own, and the bar label rendered to pixels. Nothing in
    // them reaches the real state folder, the waiting file, the sweep page, or launchd. The
    // kit's own smoke tests cover the process runner, the file watch, and the window fit.
    .testTarget(
      name: "MenubarLiveTests",
      dependencies: [
        "MenubarCore", "MenubarLive", .product(name: "MenubarKitCore", package: "swift"),
      ]),
  ]
)
