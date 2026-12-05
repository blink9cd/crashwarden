import Foundation
import MenubarKitCore

/// Keeps the health board fresh: every tool is asked at start, every interval after, and
/// whenever the menu opens. An answer that would light the dot on a row not already lit is
/// held, and the tool asked again `recheckSeconds` later: its next answer is the one shown,
/// so a moment's busy agent never blinks the dot.
@MainActor
public final class HealthMonitor {
  /// Seconds between refreshes.
  public static let intervalSeconds: Double = 60
  /// Seconds before a tool whose answer would light the dot is asked again.
  public static let recheckSeconds: Double = 5

  /// The rows as last answered, one per tool the settings can ask.
  public private(set) var board: HealthBoard
  /// Called after each answer changes the board.
  public var onChange: (@MainActor () -> Void)?
  /// Called with the new row whenever a recorded answer changes a row's light, so the live
  /// layer can log it.
  public var onLightChange: (@MainActor (HealthRow) -> Void)?

  /// Each tool the settings can ask, with its status command, in the menu's order.
  private let commands: [(tool: Tool, command: Command)]
  private let runner: any CommandRunner
  private let clock: any MenubarClock
  /// The repeating refresh, while started.
  private var timer: (any Cancellable)?
  /// The tools whose command is still running, so a slow one is never asked twice.
  private var asking: Set<Tool> = []
  /// The tools a refresh found still answering, asked once more when they answer.
  private var askAgain: Set<Tool> = []
  /// Callbacks waiting for an ask of their tool that has not begun yet.
  private var awaitingAsk: [Tool: [@MainActor () -> Void]] = [:]
  /// Callbacks waiting for the shown answer to their tool's running ask, or the recheck's.
  private var awaitingAnswer: [Tool: [@MainActor () -> Void]] = [:]
  /// The tools whose answer is held until their next one, with the recheck's timer.
  private var held: [Tool: any Cancellable] = [:]
  /// Whether `stop` was called since the last `start`: an answer arriving then is shown
  /// at once, since a recheck it armed would outlive the stop.
  private var stopped = false

  /// A monitor running `settings`' status commands through `runner`, timed by `clock`. A
  /// tool the settings cannot ask (devicepull, when they name no script for it) has no row.
  public init(settings: MenubarSettings, runner: any CommandRunner, clock: any MenubarClock) {
    commands = settings.statusCommands
    board = HealthBoard(tools: commands.map(\.tool))
    self.runner = runner
    self.clock = clock
  }

  /// Ask every tool now, then every `intervalSeconds`. Starting again keeps one timer.
  public func start() {
    stopped = false
    refresh()
    guard timer == nil else { return }
    timer = clock.repeating(every: Self.intervalSeconds) { [weak self] in self?.refresh() }
  }

  /// Stop the repeating refresh and any recheck. Commands already running still report,
  /// each answer shown as it comes, with no recheck armed.
  public func stop() {
    stopped = true
    timer?.cancel()
    timer = nil
    for recheck in held.values { recheck.cancel() }
    held.removeAll()
  }

  /// Ask every tool now; one already being asked is asked once more when it answers.
  public func refresh() {
    for (tool, command) in commands { ask(tool, command) }
  }

  /// Ask `tool` now, as `refresh` does, and call `answered` once the board shows an answer
  /// to an ask that began after this call: an answer already on its way when it was made
  /// predates whatever prompted it. A tool the settings cannot ask is answered at once.
  public func refresh(_ tool: Tool, then answered: @escaping @MainActor () -> Void) {
    guard let command = commands.first(where: { $0.tool == tool })?.command else {
      answered()
      return
    }
    awaitingAsk[tool, default: []].append(answered)
    ask(tool, command)
  }

  /// Run `tool`'s status `command`. When it is already running, a refresh's ask (`again`)
  /// is kept for when it answers, so what prompted it gets an answer begun after it; any
  /// number of those make one more ask. A recheck's ask is not kept: the running answer
  /// settles its hold.
  private func ask(_ tool: Tool, _ command: Command, again: Bool = true) {
    guard !asking.contains(tool) else {
      if again { askAgain.insert(tool) }
      return
    }
    asking.insert(tool)
    // Callers waiting for an ask to begin now wait for this one's answer.
    if let waiting = awaitingAsk.removeValue(forKey: tool) {
      awaitingAnswer[tool, default: []] += waiting
    }
    runner.run(command) { [weak self] outcome in
      self?.record(tool, command, outcome)
    }
  }

  /// Put `tool`'s answer on the board and say so, or hold a first answer that would light
  /// the dot and ask `command` again. Any later answer, the recheck's or another ask's,
  /// settles it. A held answer leaves a kept ask to the recheck, which is that ask.
  private func record(_ tool: Tool, _ command: Command, _ outcome: CommandOutcome) {
    asking.remove(tool)
    let row = HealthJudge.row(for: tool, outcome: outcome)
    let before = board.row(for: tool)
    if !stopped, row.lightsDot, !before.lightsDot, held[tool] == nil {
      askAgain.remove(tool)
      held[tool] = clock.once(after: Self.recheckSeconds) { [weak self] in
        self?.ask(tool, command, again: false)
      }
      return
    }
    held.removeValue(forKey: tool)?.cancel()
    board.record(row)
    if row.light != before.light { onLightChange?(row) }
    for answered in awaitingAnswer.removeValue(forKey: tool) ?? [] { answered() }
    onChange?()
    if askAgain.remove(tool) != nil { ask(tool, command) }
  }
}
