import Foundation
import MenubarKitCore

/// The agents the Settings section can switch, in its order: the three health rows' agents,
/// then the menu-bar app itself.
public enum AgentSwitch: String, CaseIterable, Sendable {
  /// crashkeep's agent.
  case crashkeep
  /// crashsieve's alert agent.
  case crashsieve
  /// devicepull's agent.
  case devicepull
  /// The menu-bar app's own agent.
  case menubar

  /// The agent switch corresponding to a health-row `tool`.
  init(tool: Tool) {
    switch tool {
    case .crashkeep: self = .crashkeep
    case .crashsieve: self = .crashsieve
    case .devicepull: self = .devicepull
    }
  }
}

/// What one switch turns on and off.
public enum SwitchID: Hashable, Sendable {
  /// An agent, through its tool's `--mode enable` and `--mode disable`.
  case agent(AgentSwitch)
  /// One of devicepull's devices, by its configured `id`, through `--mode set-device`.
  case device(id: String)
}

/// One switch's row: what it switches, its title, and whether its switch shows on.
public struct SwitchRow: Equatable, Sendable {
  /// What the switch turns on and off.
  public let id: SwitchID
  /// The row's title.
  public let title: String
  /// Whether the thing is on, as its tool last said.
  public let isOn: Bool
}

/// The Settings section's groups, read from the tools' latest status answers and launchd's
/// per-user override table, never from a copy the app keeps, so a switch always shows what
/// somebody read.
public struct SettingsSection: Equatable, Sendable {
  /// The health-row agent switches, in `Tool` order.
  public let agents: [SwitchRow]
  /// devicepull's device switches, in the order its answer lists them.
  public let devices: [SwitchRow]
  /// The menu-bar app's own Start at login switch, in the CRASHWARDEN group; nil when a
  /// configured settings file predates the `menubar` key.
  public let login: SwitchRow?

  /// The section of an app without usable settings: only Start at login, drawn disabled.
  public static func unconfigured(loginOn: Bool = true) -> SettingsSection {
    SettingsSection(
      agents: [], devices: [],
      login: SwitchRow(
        id: .agent(.menubar), title: MenuText.switchName(.menubar), isOn: loginOn))
  }

  /// The label prefix of a devicepull row that describes a device.
  static let devicePrefix = "device "
  /// Each device value's prefix, and whether it means the device is on.
  static let deviceStates: [(prefix: String, isOn: Bool)] = [("on ", true), ("off ", false)]
  /// The id characters a device title shows, after an ellipsis when the id is longer.
  static let shownIDLength = 4
  /// The most characters a device's label shows, devicepull's own cap.
  static let labelCap = 40

  /// The section for `board`, `settings`, and `loginOn` (from launchd's overrides). An agent
  /// with an answer is on unless its verdict is "off"; one without an answer is left out
  /// until the next refresh, since a row lights green only with an answer. Start at login
  /// shows whenever the settings name `menubar`, driven by `loginOn`. The devices come from
  /// devicepull's answer, when the settings name devicepull.
  public static func build(
    board: HealthBoard, settings: MenubarSettings, loginOn: Bool = true
  ) -> SettingsSection {
    SettingsSection(
      agents: Tool.allCases.compactMap { agentRow($0, board: board) },
      devices: settings.tools[.devicepull] == nil
        ? [] : (answer(of: .devicepull, on: board)?.rows ?? []).compactMap(deviceRow),
      login: settings.menubar.map { _ in
        SwitchRow(id: .agent(.menubar), title: MenuText.switchName(.menubar), isOn: loginOn)
      })
  }

  /// The switch for `tool`, or nil when there is nothing read to show for it.
  private static func agentRow(_ tool: Tool, board: HealthBoard) -> SwitchRow? {
    let agent = AgentSwitch(tool: tool)
    return answer(of: tool, on: board).map {
      SwitchRow(
        id: .agent(agent), title: MenuText.switchName(agent),
        isOn: $0.verdict != HealthReport.offVerdict)
    }
  }

  /// `tool`'s latest usable answer on `board`. A tool the board does not hold has none,
  /// unlike `HealthBoard.row(for:)`, which reads it as not yet asked.
  private static func answer(of tool: Tool, on board: HealthBoard) -> HealthReport? {
    board.rows.first { $0.tool == tool }?.report
  }

  /// The switch a devicepull row describes, or nil when it describes no device, or does
  /// so in a shape other than `["device <id>", "on <route>"]` or `"off <route>"`, each
  /// optionally followed by ` <label>`: a malformed row is dropped rather than guessed at.
  /// The route is one word, so everything after its space is the label.
  private static func deviceRow(_ row: StatusRow) -> SwitchRow? {
    guard row.label.hasPrefix(devicePrefix) else { return nil }
    let id = String(row.label.dropFirst(devicePrefix.count))
    guard !id.isEmpty,
      let state = deviceStates.first(where: { row.value.hasPrefix($0.prefix) })
    else { return nil }
    let rest = row.value.dropFirst(state.prefix.count)
    let route = String(rest.prefix { $0 != " " })
    guard !route.isEmpty else { return nil }
    let label = rest.dropFirst(route.count).dropFirst()
    let title =
      label.isEmpty
      ? deviceTitle(id: id, route: route) : Display.shown(String(label.prefix(labelCap)))
    return SwitchRow(id: .device(id: id), title: title, isOn: state.isOn)
  }

  /// A device's title: the end of its id and its route, through the display step, since
  /// devicepull's config, another process's file, supplied both.
  static func deviceTitle(id: String, route: String) -> String {
    let shownID =
      id.count > shownIDLength ? Display.truncated + String(id.suffix(shownIDLength)) : id
    return Display.shown("\(shownID) (\(route))")
  }
}

/// The commands the switches run, as the status commands run: an argument list with no
/// shell, the interpreter and script taken from the settings.
public enum SettingsCommands {
  /// How long one switch may run, past the slowest switch's worst case. In launchd_agent,
  /// each launchctl call is bounded at 10 s and each wait polls to a 30 s deadline, then
  /// makes one last bounded read, so a wait takes at most 40 s. `--mode disable` makes
  /// `disable` (10), `bootout` (10), the wait for absent (40) and the wait for the switch
  /// (40): 100 s. `--mode enable` of an unloaded agent makes `enable` (10), `print` (10),
  /// `bootstrap` (10), the wait for loaded (40) and the wait for the switch (40): 110 s,
  /// and menubar's own adds a first `print` (10): 120 s. Its kickstart path, for a loaded
  /// agent, totals 110 s: the first `print`, `enable`, `print`, the wait for the switch,
  /// one more `print`, `kickstart`, and a 10 s running poll ending in one read (20). 30 s
  /// more covers the interpreter's start and each poll's last sleep.
  public static let timeoutSeconds: Double = 150

  /// The command switching `id` on when `isOn`, else off: `LoginToggle.command` for Start at
  /// login, `<script> --mode enable|disable` for an agent, and devicepull's
  /// `--mode set-device --id <id> --enabled true|false` for a device. Nil when the settings
  /// name no script for it.
  public static func toggle(_ id: SwitchID, to isOn: Bool, settings: MenubarSettings) -> Command? {
    switch id {
    case .agent(let agent):
      guard let tool = Tool(rawValue: agent.rawValue) else {
        return settings.menubar.map {
          LoginToggle.command(
            python: settings.python, menubar: $0, turnOn: isOn, timeoutSeconds: timeoutSeconds)
        }
      }
      return settings.tools[tool].map {
        Command(
          executable: settings.python, arguments: [$0, "--mode", isOn ? "enable" : "disable"],
          timeoutSeconds: timeoutSeconds)
      }
    case .device(let device):
      return settings.tools[.devicepull].map {
        Command(
          executable: settings.python,
          arguments: [
            $0, "--mode", "set-device", "--id", device, "--enabled", isOn ? "true" : "false",
          ],
          timeoutSeconds: timeoutSeconds)
      }
    }
  }

  /// The menu's line for a switch command that ended as `outcome`, or nil when it worked. A
  /// non-zero exit says the tool's own first line of output when it printed one, else its
  /// exit code.
  public static func failure(for outcome: CommandOutcome) -> String? {
    switch outcome {
    case .exited(code: 0, _, _):
      return nil
    case .exited(let code, let output, _):
      return MenuText.switchFailed(firstLine(of: output) ?? MenuText.commandExited(code))
    case .timedOut:
      return MenuText.switchFailed(MenuText.commandTimedOut)
    case .couldNotStart(let reason):
      return MenuText.switchFailed(MenuText.commandCouldNotStart(reason))
    }
  }

  /// The first line of `output` holding more than white space, trimmed and through the
  /// display step, since the tool, another process, wrote it; nil when there is none, or
  /// when the output is not UTF-8 text at all.
  static func firstLine(of output: Data) -> String? {
    guard let text = String(bytes: output, encoding: .utf8) else { return nil }
    return text.split(whereSeparator: \.isNewline)
      .map { $0.trimmingCharacters(in: .whitespaces) }
      .first { !$0.isEmpty }
      .map(Display.shown)
  }
}
