import Foundation
import MenubarKitCore

/// Keeps the health board fresh: every tool is asked at start, every interval after, and
/// whenever the menu opens. An answer that would light the dot on a row not already lit is
/// held, and the tool asked again `recheckSeconds` later: its next answer is the one shown,
/// so a moment's busy agent never blinks the dot.
///
/// A command that only ran out of time says nothing about its tool, so its row keeps the last
/// answer, good or bad, until the kit's `Patience` calls it overdue. It never asks for a
/// recheck, and a recheck that is itself slow shows the answer it was to settle.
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
  /// The wall clock and the calendar a held answer's time is worded by.
  private let wallClock: @MainActor () -> Date
  private let calendar: Calendar
  /// Each tool's last answer, and how long it has been slow.
  private var patience: [Tool: Patience<HealthAnswer>] = [:]
  /// The repeating refresh, while started.
  private var timer: (any Cancellable)?
  /// The tools whose command is still running, so a slow one is never asked twice.
  private var asking: Set<Tool> = []
  /// The tools a refresh found still answering, asked once more when they answer.
  private var askAgain: Set<Tool> = []
  /// Callers waiting for an ask of their tool that has not begun yet.
  private var awaitingAsk: [Tool: [Caller]] = [:]
  /// Callers waiting for the shown answer to their tool's running ask, or the recheck's.
  private var awaitingAnswer: [Tool: [Caller]] = [:]
  /// The tools whose answer is held until their next one, with the recheck's timer.
  private var held: [Tool: any Cancellable] = [:]
  /// Whether `stop` was called since the last `start`: an answer arriving then is shown
  /// at once, since a recheck it armed would outlive the stop.
  private var stopped = false

  /// One `refresh(_:then:)` still waiting: when it was made, by the clock, and what to call.
  private struct Caller {
    let since: Double
    let answered: @MainActor () -> Void
  }

  /// A monitor running `settings`' status commands through `runner`, timed by `clock`. A
  /// tool the settings cannot ask (devicepull, when they name no script for it) has no row.
  /// `wallClock` and `calendar` word when a held answer came.
  public init(
    settings: MenubarSettings, runner: any CommandRunner, clock: any MenubarClock,
    wallClock: @escaping @MainActor () -> Date, calendar: Calendar
  ) {
    commands = settings.statusCommands
    board = HealthBoard(tools: commands.map(\.tool))
    self.runner = runner
    self.clock = clock
    self.wallClock = wallClock
    self.calendar = calendar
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
  /// predates whatever prompted it, and so does an old answer shown because the tool is slow
  /// or overdue. A tool that never answers cannot hold the caller for good: the first slow
  /// result once the caller has itself waited `defaultPatienceSeconds` awake lets it go. One
  /// comes within a refresh interval and the command's own limit. A tool the settings cannot
  /// ask is answered at once.
  public func refresh(_ tool: Tool, then answered: @escaping @MainActor () -> Void) {
    guard let command = commands.first(where: { $0.tool == tool })?.command else {
      answered()
      return
    }
    awaitingAsk[tool, default: []].append(Caller(since: clock.now, answered: answered))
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
  /// the dot and ask `command` again. Any later result, the recheck's or another ask's,
  /// settles it. A held answer leaves a kept ask to the recheck, which is that ask.
  private func record(_ tool: Tool, _ command: Command, _ outcome: CommandOutcome) {
    asking.remove(tool)
    let answer = HealthJudge.answer(for: tool, outcome: outcome)
    let row = row(for: tool, answer: answer)
    let before = board.row(for: tool)
    if answer != nil, !stopped, row.lightsDot, !before.lightsDot, held[tool] == nil {
      askAgain.remove(tool)
      held[tool] = clock.once(after: Self.recheckSeconds) { [weak self] in
        self?.ask(tool, command, again: false)
      }
      return
    }
    held.removeValue(forKey: tool)?.cancel()
    board.record(row)
    if row.light != before.light { onLightChange?(row) }
    release(tool, all: answer != nil)
    onChange?()
    if askAgain.remove(tool) != nil { ask(tool, command) }
  }

  /// Call the callers waiting on `tool`'s answer: `all` of them for a real one, else only
  /// those that have waited out their own hour.
  private func release(_ tool: Tool, all: Bool) {
    let waiting = awaitingAnswer.removeValue(forKey: tool) ?? []
    let oldest = all ? .infinity : clock.now - defaultPatienceSeconds
    awaitingAnswer[tool] = waiting.filter { $0.since > oldest }
    for caller in waiting where caller.since <= oldest { caller.answered() }
  }

  /// The row to show for `tool` now that it gave `answer`, or nil when it was only slow. A
  /// held first answer is kept here too, so it stands if its recheck is slow.
  private func row(for tool: Tool, answer: HealthRow?) -> HealthRow {
    let now = wallClock()
    var kept = patience[tool] ?? Patience()
    let standing =
      answer.map { kept.answered(HealthAnswer(row: $0, date: now), at: clock.now) }
      ?? kept.slow(at: clock.now)
    patience[tool] = kept
    return HealthJudge.row(for: tool, standing: standing) {
      StatusTime.text($0, now: now, calendar: calendar)
    }
  }
}
