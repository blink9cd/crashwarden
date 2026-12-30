import Foundation
import Testing

@testable import MenubarCore

/// The folder `levels` above this test file: 4 is the menu-bar folder, 5 crashwarden's.
private func folderAbove(_ levels: Int) -> URL {
  var url = URL(fileURLWithPath: #filePath)
  for _ in 0..<levels { url = url.deletingLastPathComponent() }
  return url
}

/// The `version` in the `[project]` table of `toml`, read line by line: the one key this
/// test needs, without a TOML parser.
private func projectVersion(_ toml: String) -> String? {
  var inProject = false
  for line in toml.split(separator: "\n").map({ $0.trimmingCharacters(in: .whitespaces) }) {
    if line.hasPrefix("[") {
      inProject = line == "[project]"
    } else if inProject, line.hasPrefix("version = \"") {
      return String(line.dropFirst("version = \"".count).dropLast())
    }
  }
  return nil
}

@Test func swiftConstantsMatchLayoutFile() throws {
  let layoutURL = folderAbove(4).appendingPathComponent("layout.json")
  let json =
    try JSONSerialization.jsonObject(with: Data(contentsOf: layoutURL)) as? [String: String]
  let layout = try #require(json)
  #expect(layout.count == 14)
  #expect(layout["version"] == Layout.version)
  #expect(layout["bundle_id"] == Layout.bundleID)
  #expect(layout["launchd_label"] == Layout.launchdLabel)
  #expect(layout["display_name"] == Layout.displayName)
  #expect(layout["app_name"] == Layout.appName)
  #expect(layout["executable"] == Layout.executable)
  #expect(layout["data_dir"] == Layout.dataDir)
  #expect(layout["app_dir"] == Layout.appDir)
  #expect(layout["settings_file"] == Layout.settingsFile)
  #expect(layout["signing_config"] == Layout.signingConfig)
  #expect(layout["launch_agents_dir"] == Layout.launchAgentsDir)
  #expect(layout["alert_label"] == Layout.alertLabel)
  #expect(layout["devicepull_label"] == Layout.devicepullLabel)
  #expect(layout["crashkeep_label"] == Layout.crashkeepLabel)
}

@Test func theVersionIsCrashwardensOwn() throws {
  let pyproject = folderAbove(5).appendingPathComponent("pyproject.toml")
  let version = projectVersion(try String(contentsOf: pyproject, encoding: .utf8))
  #expect(version == Layout.version)
}

@Test func everyPathSitsUnderTheGivenHome() {
  let home = URL(fileURLWithPath: "/home-for-test", isDirectory: true)
  let paths = MenubarPaths(home: home)
  let data = "/home-for-test/Library/Application Support/crashwarden/menubar"
  #expect(paths.dataDir.path == "\(data)")
  #expect(paths.appDir.path == "/home-for-test/Applications")
  #expect(paths.settingsFile.path == "\(data)/settings.json")
  #expect(paths.appBundle.path == "/home-for-test/Applications/Crashwarden.app")
  #expect(paths.signingConfig.path == "/home-for-test/.config/swift_gate/signing.toml")
  #expect(paths.launchAgentsDir.path == "/home-for-test/Library/LaunchAgents")
  #expect(
    paths.launchAgentPlist.path
      == "/home-for-test/Library/LaunchAgents/local.crashwarden.menubar.plist")
}
