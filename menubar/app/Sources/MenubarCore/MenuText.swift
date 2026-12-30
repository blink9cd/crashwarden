import Foundation
import MenubarKitCore

/// Every word the menu and the bar use, in one place, so a change of wording edits this
/// file alone; the one exception is a status time's words (`yesterday`, the month names),
/// which the kit's `StatusTime` holds.
public enum MenuText {
  /// Bytes in a KiB, for the size caps' wording.
  private static let bytesPerKiB = 1024
  /// Seconds in an hour, for the stale bound's wording.
  private static let secondsPerHour = 3600

  // MARK: Sections

  /// The waiting section's header, without a count: whenever the waiting list gives none.
  /// A waiting signature is a finding, so the section is FINDINGS.
  public static let waitingHeader = "FINDINGS"
  /// The health section's header.
  public static let healthHeader = "HEALTH"
  /// The status section's header, between FINDINGS and HEALTH.
  public static let statusHeader = "STATUS"
  /// The waiting section's one line when nothing waits, under the FINDINGS header.
  public static let nothingWaiting = "None"
  /// The mark on a waiting row whose lead has grown.
  public static let grew = "grew"

  /// The waiting section's header with the waiting group's `count`.
  public static func waitingHeader(count: Int) -> String {
    "\(waitingHeader)  (\(count))"
  }

  /// A waiting row's report count, each report one crash.
  public static func reports(_ count: Int) -> String {
    count == 1 ? "1 crash" : "\(count) crashes"
  }

  /// A waiting row's severity or legacy tier label, capitalized for display, or nil when
  /// absent or unknown.
  public static func sizeLabel(_ size: String?) -> String? {
    switch size?.lowercased() {
    case "critical": "Critical"
    case "high": "High"
    case "medium": "Medium"
    case "low": "Low"
    case "large": "Large"
    case "small": "Small"
    default: nil
    }
  }

  /// A waiting row's detail line: tier, short error, and report count, joined by ` · `.
  public static func waitingDetail(size: String?, error: String?, reports count: Int) -> String {
    var parts: [String] = []
    if let tier = sizeLabel(size) { parts.append(tier) }
    if let error, !error.isEmpty { parts.append(error) }
    parts.append(reports(count))
    return parts.joined(separator: " \u{00B7} ")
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

  /// The item bringing every acknowledged finding back.
  public static let undoAll = "Undo all"

  // MARK: Status

  /// The status row giving when crashsieve last built the waiting list.
  public static let lastChecked = "Last checked"
  /// The status row giving devicepull's newest copy from a device.
  public static let devicesPulled = "Devices pulled"
  /// The status row giving crashkeep's archived-report pruning summary.
  public static let saved = "Saved"
  /// A status row's value when the thing has never happened.
  public static let never = "never"

  // MARK: Actions

  /// The primary action opening the interactive triage window.
  public static let openCrashTriage = "Open triage…"
  /// The secondary action opening the static HTML status page.
  public static let openFullHTMLReport = "Open status page"
  /// The action checking for new crashes: the device pull and crashkeep, each when it answers
  /// switched on, then the alert agent, which sweeps and rewrites the waiting list.
  public static let checkForCrashes = "Check for new crashes now"
  /// The action quitting the app.
  public static let quit = "Quit"
  /// The Check row's trailing word while a check runs.
  public static let checkingTrailing = "Checking…"

  // MARK: Settings section

  /// The action opening the Settings section, which switches agents and devices.
  public static let settings = "Settings"
  /// The Settings section's group of agent switches.
  public static let agentsHeader = "AGENTS"
  /// The Settings section's group of device switches.
  public static let devicesHeader = "DEVICES"
  /// The action under Settings, which opens the triage window's Devices panel.
  public static let addDevice = "Add device…"
  /// The Settings section's group for the menu-bar app itself.
  public static let crashwardenHeader = "CRASHWARDEN"
  /// Why a switch failed: its command timed out.
  public static let commandTimedOut = "the command timed out"

  /// The name an agent switch shows for `agent`.
  public static func switchName(_ agent: AgentSwitch) -> String {
    switch agent {
    case .crashkeep: "crashkeep"
    case .crashsieve: "crashsieve alerts"
    case .devicepull: "devicepull"
    case .menubar: "Start at login"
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

  // MARK: Device snoozes

  /// A stale device's trailing words: it needs attention, unsnoozed.
  public static let snoozeStale = "not copied"
  /// A lapsed snooze's trailing words.
  public static let snoozeLapsed = "snooze ended"
  /// A snoozed device's trailing words when its end is not a time this app reads.
  public static let snoozedNoDate = "snoozed"

  /// A snoozed device's trailing words, its end as a short `day`.
  public static func snoozedUntil(_ day: String) -> String {
    "snoozed until \(day)"
  }

  /// A snooze item's title.
  public static func snoozeTitle(_ action: SnoozeAction) -> String {
    switch action {
    case .snooze(.week): "Snooze 1 week"
    case .snooze(.twoWeeks): "Snooze 2 weeks"
    case .snooze(.month): "Snooze 1 month"
    case .unsnooze: "Unsnooze"
    case .reset: "Reset snoozes"
    }
  }

  /// What the Reset snoozes button does, for its tooltip.
  public static let resetSnoozesHelp =
    "Move the snooze file nobody can read aside, so devices can be snoozed again. It is kept, "
    + "not deleted, and every device is unsnoozed."

  /// The line a failed snooze command (`action`) leaves, for `reason`.
  public static func snoozeFailed(_ reason: String, action: SnoozeAction) -> String {
    let what =
      switch action {
      case .snooze: "Snooze"
      case .unsnooze, .reset: snoozeTitle(action)
      }
    return "\(what) failed: \(reason)"
  }

  // MARK: The bar, spoken

  /// The words after the bar's count when VoiceOver reads it: the kit's `BarSpeech` reads
  /// `Crashwarden: 3 need triage`, and with no count the dot's own words. The count speaks
  /// for the waiting findings whatever the dot, blue or worse. A file that cannot be judged
  /// has no count and the gray dot, so the label never claims all clear then.
  public static let triagePhrase = CountPhrase(singular: "needs triage", plural: "need triage")

  // MARK: Health

  /// A health row whose command has not answered yet.
  public static let checking = "checking"
  /// A health row whose command gave no usable answer.
  public static let cannotJudge = "cannot judge"
  /// A health row whose command is slow and has never answered.
  public static let waitingToAnswer = "waiting to answer"
  /// Why a waiting row has nothing to show.
  public static let waitingNote = "slow to answer, and it has not answered yet"
  /// Why a held row shows an old answer.
  public static let heldNote = "slow to answer, so this is its last answer"

  /// `first` of several things still to look at, with how many `more` there are.
  public static func andMore(_ first: String, more: Int) -> String {
    more == 0 ? first : "\(first), and \(more) more"
  }

  /// What a slow tool last said (`detail`), with the time it said it.
  public static func held(_ detail: String, time: String) -> String {
    "\(detail), as of \(time)"
  }

  /// That a tool is overdue, in whole hours awake without an answer.
  public static func overdue(ageSeconds: Double) -> String {
    "no answer for \(Int(ageSeconds) / secondsPerHour) h"
  }

  /// When an overdue tool last answered, or that it never did.
  public static func lastAnswer(time: String?) -> String {
    time.map { "it last answered at \($0)" } ?? "it has not answered since the app started"
  }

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
  public static let alertsSwitchedOff = "\(switchName(.crashsieve)): \(Light.off.spokenName)"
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

  /// The one row when there is no settings file.
  public static let noSettings = "Crashwarden is not set up yet. Open triage… to run Setup."
  /// The settings file is over its cap.
  public static let settingsTooLarge =
    "the settings file is over \(MenubarSettings.maxBytes / bytesPerKiB) KiB"
  /// The settings file is not the settings JSON.
  public static let settingsMalformed = "not the settings JSON"

  /// The one row when the settings file was refused, for `reason`.
  public static func badSettings(_ reason: String) -> String {
    "The settings could not be read: \(reason). Open triage… to run Setup or reinstall Crashwarden."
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
