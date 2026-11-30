import Foundation

/// Every word the menu and the bar use, in one place, so a change of wording edits this
/// file alone.
public enum MenuText {
  /// Bytes in a KiB, for the size caps' wording.
  private static let bytesPerKiB = 1024
  /// Seconds in an hour, for the stale bound's wording.
  private static let secondsPerHour = 3600

  // MARK: Sections

  /// The waiting section's header, without a count: whenever the waiting list gives none.
  public static let waitingHeader = "NEEDS TRIAGE"
  /// The health section's header.
  public static let healthHeader = "HEALTH"
  /// The status section's header, between NEEDS TRIAGE and HEALTH.
  public static let statusHeader = "STATUS"
  /// The waiting section's one row when nothing waits, under the NEEDS TRIAGE header.
  public static let nothingWaiting = "None"
  /// The mark on a waiting row whose lead has grown.
  public static let grew = "grew"

  /// The bar's count above `BarState.largestCount`.
  public static let countOverflow = "\(BarState.largestCount)+"

  /// The waiting section's header with the waiting group's `count`.
  public static func waitingHeader(count: Int) -> String {
    "\(waitingHeader)  (\(count))"
  }

  /// The row under the listed rows counting the `count` waiting signatures not shown.
  public static func andMore(_ count: Int) -> String {
    "+\(count) more"
  }

  /// A waiting row's report count, each report one crash.
  public static func reports(_ count: Int) -> String {
    count == 1 ? "1 crash" : "\(count) crashes"
  }

  /// The name a health row shows for `tool`: the tool's own lowercase name, as the
  /// Settings switches show it.
  public static func toolName(_ tool: Tool) -> String {
    switch tool {
    case .crashkeep: "crashkeep"
    case .crashsieve: "crashsieve"
    case .devicepull: "devicepull"
    }
  }

  // MARK: Status

  /// The status row giving when crashsieve last built the waiting list.
  public static let lastChecked = "Last checked"
  /// The status row giving devicepull's newest copy from a device.
  public static let devicesPulled = "Devices pulled"
  /// A status row's value when the thing has never happened.
  public static let never = "never"
  /// The day before today, ahead of a status time's clock.
  public static let yesterday = "yesterday"
  /// The clock's mark before noon.
  public static let beforeNoon = "AM"
  /// The clock's mark from noon on.
  public static let afterNoon = "PM"
  /// Each month's short name, January first, so a time's wording needs no locale.
  public static let monthNames = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
  ]

  // MARK: Actions

  /// The action opening the sweep page, which lists every crash in the archive.
  public static let openCrashReportPage = "Open crash report page"
  /// The action checking for new crashes: the device pull, when devicepull answers switched
  /// on, then the alert agent once, which sweeps and rewrites the waiting list.
  public static let checkForCrashes = "Check for new crashes now"
  /// The action quitting the app.
  public static let quit = "Quit"
  /// Why a kickstart failed: launchctl timed out.
  public static let launchctlTimedOut = "launchctl timed out"
  /// Why a check's device pull failed: it was still running when the wait ran out.
  public static let pullTookTooLong =
    "the device pull took over \(Int(CheckNow.maxWaitSeconds) / secondsPerMinute) minutes"
  /// Seconds in a minute, for the pull's wait in its wording.
  private static let secondsPerMinute = 60

  /// The line a failed check (the Check action) leaves, for `reason`, in its words.
  public static func checkFailed(_ reason: String) -> String {
    "Check for new crashes failed: \(reason)"
  }

  /// The line a failed check leaves when its `step` failed for `reason`, naming the step.
  public static func checkFailed(_ step: CheckStep, _ reason: String) -> String {
    checkFailed("\(checkStepName(step)): \(reason)")
  }

  /// The name a check's failure line gives `step`.
  public static func checkStepName(_ step: CheckStep) -> String {
    switch step {
    case .devicePull: "the device pull"
    case .alertAgent: "the alert agent"
    }
  }

  /// Why a kickstart failed: launchctl exited `code`.
  public static func launchctlExited(_ code: Int32) -> String {
    "launchctl exited \(code)"
  }

  /// Why a kickstart failed: launchctl never started, for `reason`.
  public static func launchctlCouldNotStart(_ reason: String) -> String {
    "launchctl could not start: \(reason)"
  }

  // MARK: Settings section

  /// The action opening the Settings section, which switches agents and devices.
  public static let settings = "Settings"
  /// The Settings section's group of agent switches.
  public static let agentsHeader = "Agents"
  /// The Settings section's group of device switches.
  public static let devicesHeader = "Devices"
  /// Why a switch failed: its command timed out.
  public static let commandTimedOut = "the command timed out"

  /// The name an agent switch shows for `agent`.
  public static func switchName(_ agent: AgentSwitch) -> String {
    switch agent {
    case .crashkeep: "crashkeep"
    case .crashsieve: "crashsieve alerts"
    case .devicepull: "devicepull"
    case .menubar: "menu bar app"
    }
  }

  /// The line a failed switch leaves, for `reason`.
  public static func switchFailed(_ reason: String) -> String {
    "Switch failed: \(reason)"
  }

  /// Why a switch failed: its command exited `code`.
  public static func commandExited(_ code: Int32) -> String {
    "the command exited \(code)"
  }

  /// Why a switch failed: its command never started, for `reason`.
  public static func commandCouldNotStart(_ reason: String) -> String {
    "the command could not start: \(reason)"
  }

  // MARK: The bar, spoken

  /// The bar's spoken waiting part when nothing waits. Its own words, not the menu row's:
  /// spoken without the NEEDS TRIAGE header, a bare "none" would not say what there is none of.
  public static let barNothingWaiting = "all clear"
  /// The bar's spoken health when no agent lights the dot.
  public static let barHealthy = "no agent needs a look"
  /// The bar's spoken health under the orange dot.
  public static let barAttention = "an agent needs a look"
  /// The bar's spoken health under the gray dot.
  public static let barUnknown = "something cannot be judged"

  /// What VoiceOver reads for the bar in `state`: the app, the count, and the health. A
  /// file that cannot be judged has no count, so under the gray dot the label never claims
  /// none waiting.
  public static func barLabel(_ state: BarState) -> String {
    let health: String
    switch state.dot {
    case nil: health = barHealthy
    case .attention: health = barAttention
    case .unknown: health = barUnknown
    }
    // The count is text (`99+` past the cap), so only a bare 1 takes the singular verb.
    let count = state.count.map { "\($0) \($0 == "1" ? "needs" : "need") triage" }
    let parts = [count ?? (state.dot == .unknown ? nil : barNothingWaiting), health]
    return "\(Layout.displayName): \(parts.compactMap { $0 }.joined(separator: ", "))"
  }

  /// What VoiceOver reads for a health row's dot.
  public static func lightName(_ light: Light) -> String {
    switch light {
    case .good: "healthy"
    case .attention: "needs a look"
    case .unknown: cannotJudge
    case .pending: checking
    case .off: "switched off"
    }
  }

  // MARK: Health

  /// A health row whose command has not answered yet.
  public static let checking = "checking"
  /// A health row whose command gave no usable answer.
  public static let cannotJudge = "cannot judge"
  /// Why: the status command ran past its timeout.
  public static let statusTimedOut = "the status command timed out"

  /// Why: the status command never started, for `reason`.
  public static func statusCouldNotStart(_ reason: String) -> String {
    "the status command could not start: \(reason)"
  }

  /// Why: the command's output was not a status answer.
  public static func notStatusJSON(exit code: Int) -> String {
    "the answer was not status JSON (exit \(code))"
  }

  /// Why: the answer names another tool than the one asked.
  public static func answerForAnotherTool(_ named: String, asked: String) -> String {
    "the answer was for \(named), not \(asked)"
  }

  /// Why: the answer's exit code is not the command's.
  public static func exitDisagrees(said: Int, exited: Int) -> String {
    "the answer says exit \(said) but the command exited \(exited)"
  }

  /// Why: the answer's verdict is "off", which comes only with exit 0.
  public static func offDisagrees(exited: Int) -> String {
    "the answer says off but the command exited \(exited)"
  }

  // MARK: The waiting file

  /// There is no `waiting.json`.
  public static let waitingMissing = "waiting.json is missing"
  /// `waiting.json` is over its cap.
  public static let waitingTooLarge =
    "waiting.json is over \(WaitingFile.maxBytes / bytesPerKiB) KiB"
  /// `waiting.json` is not a JSON object.
  public static let waitingNotJSON = "waiting.json is not a JSON object"
  /// `waiting.json` is older than the stale bound.
  public static let waitingStale =
    "waiting.json is more than \(Int(WaitingFile.staleAfter) / secondsPerHour) hours old"
  /// A stale `waiting.json` while the alerts are switched off, which is stale by design:
  /// in the Settings switch's and the health row's own words.
  public static let alertsSwitchedOff = "\(switchName(.crashsieve)): \(lightName(.off))"
  /// `waiting.json` was built further ahead than the clock allows.
  public static let waitingFuture = "waiting.json was built in the future"
  /// Why a file could not be read: the path names a folder, a pipe, or a device.
  public static let notRegularFile = "not a regular file"
  /// Why the settings file was refused: a link stands in its place.
  public static let isLink = "the settings file is a link"
  /// Why the settings file was refused: another user owns it.
  public static let notOwnedByYou = "not owned by you"
  /// Why the settings file was refused: the group or others may write it.
  public static let writableByOthers = "writable by group or others"

  /// `waiting.json` could not be read, for `reason`.
  public static func waitingUnreadable(_ reason: String) -> String {
    "waiting.json could not be read: \(reason)"
  }

  /// `waiting.json` names another format.
  public static func waitingFormat(_ format: Int) -> String {
    "waiting.json has format \(format), not \(WaitingFile.supportedFormat)"
  }

  /// `waiting.json` lacks `key`, or holds it with the wrong type.
  public static func waitingBadKey(_ key: String) -> String {
    "waiting.json has no usable \(key)"
  }

  // MARK: Settings

  /// The install command, as run from crashwarden's folder.
  private static let installCommand = "python menubar/menubar.py --mode install"
  /// The one row when there is no settings file.
  public static let noSettings = "Not set up yet: from crashwarden's folder, run \(installCommand)"
  /// The settings file is over its cap.
  public static let settingsTooLarge =
    "the settings file is over \(MenubarSettings.maxBytes / bytesPerKiB) KiB"
  /// The settings file is not the settings JSON.
  public static let settingsMalformed = "not the settings JSON"

  /// The one row when the settings file was refused, for `reason`.
  public static func badSettings(_ reason: String) -> String {
    "The settings could not be read: \(reason). From crashwarden's folder, run "
      + "\(installCommand) again."
  }

  /// The settings file names another format.
  public static func settingsFormat(_ format: Int) -> String {
    "format \(format) is not supported"
  }

  /// The settings path under `key` is not absolute.
  public static func settingsRelativePath(_ key: String) -> String {
    "\(key) is not an absolute path"
  }

  /// The settings name one key twice.
  public static let settingsDuplicateKey = "the settings name a key twice"

  /// The settings value under `key` holds a NUL.
  public static func settingsNul(_ key: String) -> String {
    "\(key) holds a NUL character"
  }

  /// The optional settings text under `key` is empty.
  public static func settingsEmptyText(_ key: String) -> String {
    "\(key) is not text"
  }
}
