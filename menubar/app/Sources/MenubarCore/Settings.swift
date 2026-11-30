import Foundation

/// Why a settings file was refused.
public enum SettingsError: Error, Equatable, CustomStringConvertible {
  /// The file is over `MenubarSettings.maxBytes`, so it was not parsed.
  case tooLarge
  /// The file is not the settings JSON at all: not JSON, or a key missing or mistyped.
  case malformed
  /// The file names a format this app does not read.
  case unsupportedFormat(Int)
  /// The path under this key is empty or not absolute.
  case relativePath(String)
  /// An object in the file names one key twice, so JSON readers disagree on its value.
  case duplicateKey
  /// The value under this key holds a NUL, at which a C string would stop.
  case nulCharacter(String)
  /// The optional text under this key is empty.
  case emptyText(String)

  /// One line saying what is wrong, for the menu's explaining row.
  public var description: String {
    switch self {
    case .tooLarge: MenuText.settingsTooLarge
    case .malformed: MenuText.settingsMalformed
    case .unsupportedFormat(let format): MenuText.settingsFormat(format)
    case .relativePath(let key): MenuText.settingsRelativePath(key)
    case .duplicateKey: MenuText.settingsDuplicateKey
    case .nulCharacter(let key): MenuText.settingsNul(key)
    case .emptyText(let key): MenuText.settingsEmptyText(key)
    }
  }
}

/// What install wrote: the interpreter, each agent's script, and the two files crashsieve
/// writes for the app.
public struct MenubarSettings: Equatable, Sendable {
  /// The one settings format this app reads.
  public static let supportedFormat = 1
  /// The largest settings file read; install writes a few hundred bytes.
  public static let maxBytes = 64 * 1024

  /// The interpreter install ran under, which runs every status command.
  public let python: String
  /// Each agent's script, by tool. devicepull is absent on a Mac without it, and then it
  /// has no row.
  public let tools: [Tool: String]
  /// crashsieve's `waiting.json`, which the bar's count and the waiting rows come from.
  public let waitingFile: String
  /// crashsieve's sweep page, which "Open crash report page" and a waiting row open.
  public let pageFile: String
  /// The app's own `menubar.py`, which switches the app's agent off and on. When absent,
  /// the Settings section has no row for the app.
  public let menubar: String?
  /// The app's designated requirement as install read it from the signed bundle, which
  /// `menubar.py --mode status` verifies the installed app against. The app uses it for
  /// nothing else; it is read here so both readers refuse the same files. Absent from an
  /// install older than the key.
  public let requirement: String?

  /// Settings from their parts, taken as given.
  public init(
    python: String, tools: [Tool: String], waitingFile: String, pageFile: String,
    menubar: String? = nil, requirement: String? = nil
  ) {
    self.python = python
    self.tools = tools
    self.waitingFile = waitingFile
    self.pageFile = pageFile
    self.menubar = menubar
    self.requirement = requirement
  }

  /// The settings in `data`, checked: at most `maxBytes`, one plain JSON object with no
  /// key given twice, the supported format written as the integer token, and every path
  /// absolute and free of NUL (devicepull's and menubar's only when present, a null reading
  /// as absent), and the requirement, when present, nonempty text with no NUL. Python's
  /// `mb_layout.parse_settings` checks the same, and `tests/settings_vectors.json` in the
  /// menu-bar folder holds both to it.
  public static func parse(_ data: Data) -> Result<MenubarSettings, SettingsError> {
    guard data.count <= maxBytes else { return .failure(.tooLarge) }
    guard let raw = try? JSONDecoder().decode(RawSettings.self, from: data) else {
      return .failure(.malformed)
    }
    if let problem = scanProblem(data, format: raw.format) { return .failure(problem) }
    guard raw.format == supportedFormat else { return .failure(.unsupportedFormat(raw.format)) }
    if let problem = textProblem(raw) ?? pathProblem(raw) { return .failure(problem) }
    var tools: [Tool: String] = [.crashkeep: raw.crashkeep, .crashsieve: raw.crashsieve]
    tools[.devicepull] = raw.devicepull
    return .success(
      MenubarSettings(
        python: raw.python, tools: tools, waitingFile: raw.waitingFile, pageFile: raw.pageFile,
        menubar: raw.menubar, requirement: raw.requirement))
  }

  /// What the strict scan refuses in a document the decoder took: a key given twice, or
  /// anything but one plain JSON value, or a `format` written as other than its integer
  /// token (JSONDecoder reads `1.0` and `1e0` as 1).
  private static func scanProblem(_ data: Data, format: Int) -> SettingsError? {
    switch SettingsScan.read(data) {
    case .notPlain: .malformed
    case .repeatedKey: .duplicateKey
    case .plain(let token): token == String(format) ? nil : .malformed
    }
  }

  /// The first path that is not absolute or holds a NUL, as its refusal. A relative path
  /// would be resolved against the app's own working folder, which is not where install
  /// found the file, and `posix_spawn` would stop at a NUL and run the path's prefix.
  private static func pathProblem(_ raw: RawSettings) -> SettingsError? {
    var named = [
      ("python", raw.python), ("crashkeep", raw.crashkeep), ("crashsieve", raw.crashsieve),
      ("waiting_file", raw.waitingFile), ("page_file", raw.pageFile),
    ]
    if let devicepull = raw.devicepull { named.append(("devicepull", devicepull)) }
    if let menubar = raw.menubar { named.append(("menubar", menubar)) }
    if let (key, _) = named.first(where: { !$0.1.hasPrefix("/") }) {
      return .relativePath(key)
    }
    if let (key, _) = named.first(where: { $0.1.contains("\u{0}") }) {
      return .nulCharacter(key)
    }
    return nil
  }

  /// The requirement's problem, if it is present and empty or holds a NUL.
  private static func textProblem(_ raw: RawSettings) -> SettingsError? {
    guard let requirement = raw.requirement else { return nil }
    if requirement.isEmpty { return .emptyText("requirement") }
    return requirement.contains("\u{0}") ? .nulCharacter("requirement") : nil
  }
}

/// The settings file's shape, before it is checked.
private struct RawSettings: Decodable {
  let format: Int
  let python: String
  let crashkeep: String
  let crashsieve: String
  let devicepull: String?
  let menubar: String?
  let requirement: String?
  let waitingFile: String
  let pageFile: String

  enum CodingKeys: String, CodingKey {
    case format, python, crashkeep, crashsieve, devicepull, menubar, requirement
    case waitingFile = "waiting_file"
    case pageFile = "page_file"
  }
}

/// Why the settings could not be used.
public enum SettingsProblem: Equatable, Sendable {
  /// There is no settings file: the app was not installed by its installer.
  case missing
  /// The file is there but could not be read or was refused, for the reason given.
  case invalid(String)
}

/// The settings as read at start: usable, or the reason they are not.
public enum SettingsLoad: Equatable, Sendable {
  /// The settings, read and checked.
  case loaded(MenubarSettings)
  /// No usable settings.
  case failed(SettingsProblem)

  /// The settings at `path`, read once through `files` under the size cap.
  @MainActor
  public static func read(path: String, files: any FileReader) -> SettingsLoad {
    switch files.read(path, limit: MenubarSettings.maxBytes) {
    case .missing:
      return .failed(.missing)
    case .tooLarge:
      return .failed(.invalid(SettingsError.tooLarge.description))
    case .failed(let reason):
      // The menu's line already says the settings could not be read: the reason alone.
      return .failed(.invalid(reason))
    case .data(let data):
      switch MenubarSettings.parse(data) {
      case .success(let settings): return .loaded(settings)
      case .failure(let error): return .failed(.invalid(error.description))
      }
    }
  }
}
