import Foundation
import MenubarKitCore

/// The three agents whose health the menu shows, in the menu's order. devicepull's row
/// shows only when the settings name its script. A row's name is `MenuText.toolName`.
public enum Tool: String, CaseIterable, Sendable {
  /// The keeper copying crash reports into the archive.
  case crashkeep
  /// The sorter whose alert agent sweeps the archive and writes `waiting.json`.
  case crashsieve
  /// The puller copying a paired device's crash logs to the Mac.
  case devicepull
}

/// The status commands' shared settings.
public enum StatusCommands {
  /// How long one status command may run; a hung one is killed and shows as "cannot
  /// judge". A status reads its own state and makes two launchctl calls, `print-disabled`
  /// then `print`, each bounded at launchd_agent's 10 s: 20 s at worst, with 10 s more for
  /// the interpreter to start and the script to read its state.
  public static let timeoutSeconds: Double = 30
}

extension MenubarSettings {
  /// The command printing `tool`'s status answer, `<python> <script> --mode status
  /// --format json`, with no shell. Nil when the settings name no script for it: there is
  /// nothing to ask.
  public func statusCommand(for tool: Tool) -> Command? {
    guard let script = tools[tool] else { return nil }
    return Command(
      executable: python, arguments: [script, "--mode", "status", "--format", "json"],
      timeoutSeconds: StatusCommands.timeoutSeconds)
  }

  /// Each tool these settings can ask, with its status command, in the menu's order: a
  /// tool they name no script for has no row and never lights the dot.
  public var statusCommands: [(tool: Tool, command: Command)] {
    Tool.allCases.compactMap { tool in statusCommand(for: tool).map { (tool, $0) } }
  }
}
