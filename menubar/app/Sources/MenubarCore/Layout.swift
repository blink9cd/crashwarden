import Foundation

/// The app's names, version, and home-relative paths.
///
/// Each constant restates one key of `layout.json`, the file the Python installer reads;
/// `LayoutTests` fails when the two disagree, so the file stays the one source.
public enum Layout {
  /// The app's version, the `version` key, which is crashwarden's own.
  public static let version = "0.5.1"
  /// The app's bundle identifier and log subsystem, the `bundle_id` key.
  public static let bundleID = "local.crashwarden.menubar"
  /// The launch agent's label, the `launchd_label` key.
  public static let launchdLabel = "local.crashwarden.menubar"
  /// The name the app shows, the `display_name` key.
  public static let displayName = "Crashwarden"
  /// The app bundle's folder name, the `app_name` key.
  public static let appName = "Crashwarden.app"
  /// The executable's file name, the `executable` key.
  public static let executable = "crashwarden-menubar"
  /// The data folder, relative to the home folder, the `data_dir` key.
  public static let dataDir = "Library/Application Support/crashwarden/menubar"
  /// The Applications folder, relative to the home folder, the `app_dir` key.
  public static let appDir = "Applications"
  /// The settings install writes, relative to the home folder, the `settings_file` key.
  public static let settingsFile = "Library/Application Support/crashwarden/menubar/settings.json"
  /// The signing setting, relative to the home folder, the `signing_config` key.
  public static let signingConfig = ".config/swift_gate/signing.toml"
  /// The LaunchAgents folder, relative to the home folder, the `launch_agents_dir` key.
  public static let launchAgentsDir = "Library/LaunchAgents"
  /// The crashsieve alert agent's label, which the Check action starts, the `alert_label` key.
  public static let alertLabel = "local.crashsieve.alert"
  /// devicepull's agent label, which the Check action starts before crashsieve's alert
  /// agent, the `devicepull_label` key.
  public static let devicepullLabel = "local.devicepull"
  /// crashkeep's agent label, which the Check action starts after the pull, the
  /// `crashkeep_label` key.
  public static let crashkeepLabel = "local.crashkeep"
}

/// Every file and folder the app reads, derived under one home folder.
///
/// The home is always given, never looked up here, so a test passes a folder of its own
/// and nothing reaches the real one.
public struct MenubarPaths: Equatable, Sendable {
  /// The data folder: the settings and logs.
  public let dataDir: URL
  /// The folder holding the installed app bundle.
  public let appDir: URL
  /// The settings file the app reads at start.
  public let settingsFile: URL
  /// The installed app bundle.
  public let appBundle: URL
  /// The signing setting, outside every checkout.
  public let signingConfig: URL
  /// The LaunchAgents folder.
  public let launchAgentsDir: URL
  /// The launch agent's property list.
  public let launchAgentPlist: URL

  /// Every path, each under `home`.
  public init(home: URL) {
    dataDir = home.appendingPathComponent(Layout.dataDir, isDirectory: true)
    appDir = home.appendingPathComponent(Layout.appDir, isDirectory: true)
    settingsFile = home.appendingPathComponent(Layout.settingsFile)
    appBundle = appDir.appendingPathComponent(Layout.appName, isDirectory: true)
    signingConfig = home.appendingPathComponent(Layout.signingConfig)
    launchAgentsDir = home.appendingPathComponent(Layout.launchAgentsDir, isDirectory: true)
    launchAgentPlist = launchAgentsDir.appendingPathComponent("\(Layout.launchdLabel).plist")
  }
}
