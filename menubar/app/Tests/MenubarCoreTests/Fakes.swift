import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

// Hand-written fakes for every seam. None of them runs a process, reads a real file, or
// waits on a real clock: each records what it was asked and answers what the test says.

/// A handle that records whether it was canceled.
@MainActor
final class FakeHandle: Cancellable {
  /// Whether `cancel` was called.
  private(set) var canceled = false

  func cancel() {
    canceled = true
  }
}

/// A clock whose time and timers move only when the test advances it.
@MainActor
final class FakeClock: MenubarClock {
  /// One scheduled body: its period (nil for a one-shot), next due time, and handle.
  private struct Timer {
    let period: Double?
    var due: Double
    let handle: FakeHandle
    let body: @MainActor () -> Void
  }

  /// Seconds since the fake's start.
  private(set) var now: Double = 0
  /// Every timer scheduled, in order, fired or not.
  private var timers: [Timer] = []

  /// The periods of the repeating timers still live.
  var repeatingPeriods: [Double] {
    timers.filter { !$0.handle.canceled }.compactMap(\.period)
  }

  /// The delay of every one-shot timer ever scheduled, in order, fired, canceled, or waiting.
  private(set) var onceDelays: [Double] = []

  func repeating(every seconds: Double, _ body: @escaping @MainActor () -> Void)
    -> any Cancellable
  {
    let handle = FakeHandle()
    timers.append(Timer(period: seconds, due: now + seconds, handle: handle, body: body))
    return handle
  }

  func once(after seconds: Double, _ body: @escaping @MainActor () -> Void) -> any Cancellable {
    let handle = FakeHandle()
    onceDelays.append(seconds)
    timers.append(Timer(period: nil, due: now + seconds, handle: handle, body: body))
    return handle
  }

  /// Move time on by `seconds`, firing every live timer that falls due on the way, in order.
  func advance(by seconds: Double) {
    let end = now + seconds
    while let index = nextDue(before: end) {
      now = timers[index].due
      let timer = timers[index]
      if let period = timer.period {
        timers[index].due += period
      } else {
        timers[index].handle.cancel()
      }
      timer.body()
    }
    now = end
  }

  /// The index of the earliest live timer due at or before `end`.
  private func nextDue(before end: Double) -> Int? {
    timers.indices.filter { !timers[$0].handle.canceled && timers[$0].due <= end }
      .min { timers[$0].due < timers[$1].due }
  }
}

/// A command runner that holds each command until the test answers it.
@MainActor
final class FakeRunner: CommandRunner {
  /// The commands run, in order.
  private(set) var commands: [Command] = []
  /// The completions waiting, oldest first.
  private var waiting: [(Command, @MainActor @Sendable (CommandOutcome) -> Void)] = []

  func run(_ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void) {
    commands.append(command)
    waiting.append((command, done))
  }

  /// Whether a command whose argument line contains `marker` waits for an answer.
  func isWaiting(containing marker: String) -> Bool {
    waiting.contains { $0.0.arguments.joined(separator: " ").contains(marker) }
  }

  /// How many commands still wait for an answer.
  var pendingCount: Int { waiting.count }

  /// Answer the oldest waiting command whose argument line contains `marker` with `outcome`.
  func answer(containing marker: String, with outcome: CommandOutcome) {
    let match = { (command: Command) in
      command.arguments.joined(separator: " ").contains(marker)
    }
    guard let index = waiting.firstIndex(where: { match($0.0) }) else {
      Issue.record("no waiting command names \(marker)")
      return
    }
    let done = waiting.remove(at: index).1
    done(outcome)
  }

  /// Answer every waiting command, oldest first, with `outcome`.
  func answerAll(with outcome: (Command) -> CommandOutcome) {
    let all = waiting
    waiting = []
    for (command, done) in all { done(outcome(command)) }
  }
}

/// A file reader answering what the test sets per path, recording every read.
@MainActor
final class FakeFileReader: FileReader {
  /// One read: the path and the byte limit asked for.
  struct Read: Equatable {
    let path: String
    let limit: Int
  }

  /// What each path reads as; a path not set reads as missing.
  var files: [String: FileRead] = [:]
  /// Every read, in order.
  private(set) var reads: [Read] = []
  /// The paths that exist without being read, such as the crash report page.
  var present: Set<String> = []

  func read(_ path: String, limit: Int) -> FileRead {
    reads.append(Read(path: path, limit: limit))
    return files[path] ?? .missing
  }

  func exists(_ path: String) -> Bool {
    present.contains(path)
  }
}

/// A store that keeps what it is given in memory, and counts the saves.
@MainActor
final class FakeAcknowledgmentStore: AcknowledgmentStore {
  /// What is kept now, as a restarted app would find it.
  private(set) var kept = Acknowledgments()
  /// How many times something was kept.
  private(set) var saves = 0

  func load() -> Acknowledgments { kept }

  func save(_ acknowledgments: Acknowledgments) {
    kept = acknowledgments
    saves += 1
  }
}

/// A seeded generator, so a random-bytes test replays the same inputs on every run.
/// SplitMix64: small, and good enough to scatter bytes.
struct SeededGenerator: RandomNumberGenerator {
  /// The generator's state, advanced on each draw.
  private var state: UInt64

  /// A generator starting from `seed`.
  init(seed: UInt64) {
    state = seed
  }

  mutating func next() -> UInt64 {
    state &+= 0x9E37_79B9_7F4A_7C15
    var mixed = state
    mixed = (mixed ^ (mixed >> 30)) &* 0xBF58_476D_1CE4_E5B9
    mixed = (mixed ^ (mixed >> 27)) &* 0x94D0_49BB_1331_11EB
    return mixed ^ (mixed >> 31)
  }

  /// `count` random bytes.
  mutating func bytes(_ count: Int) -> Data {
    Data((0..<count).map { _ in UInt8.random(in: 0...255, using: &self) })
  }

  /// `data` with `flips` of its bytes replaced at random places, so a parser sees input
  /// near the valid shape as well as noise.
  mutating func mutate(_ data: Data, flips: Int) -> Data {
    var bytes = [UInt8](data)
    for _ in 0..<flips where !bytes.isEmpty {
      bytes[Int.random(in: 0..<bytes.count, using: &self)] = UInt8.random(
        in: 0...255, using: &self)
    }
    return Data(bytes)
  }

  /// One random scalar from anywhere in Unicode's range, a surrogate drawn again.
  mutating func scalar() -> Unicode.Scalar {
    while true {
      if let scalar = Unicode.Scalar(UInt32.random(in: 0...0x10_FFFF, using: &self)) {
        return scalar
      }
    }
  }
}

/// Whether `text` is as `Display.shown` leaves a value: within its cap, and holding no
/// control or format scalar to hide or reorder what the menu shows around it.
func isDisplaySafe(_ text: String) -> Bool {
  text.unicodeScalars.count <= Display.cap
    && !text.unicodeScalars.contains {
      [.control, .format].contains($0.properties.generalCategory)
    }
}

/// Invented sample data, shared by the suites. No real process, signature, or path.
enum Sample {
  /// The instant every sample `waiting.json` was built at.
  static let built = Date(timeIntervalSince1970: 1_615_014_480)  // 2021-03-06T07:08:00Z
  /// An hour after `built`: a fresh file's reading time.
  static let now = built.addingTimeInterval(3600)
  /// A Gregorian calendar in UTC, so a test's times read the same in every time zone.
  static let calendar = zonedCalendar(secondsFromGMT: 0)

  /// A Gregorian calendar `seconds` east of UTC.
  static func zonedCalendar(secondsFromGMT seconds: Int) -> Calendar {
    var calendar = Calendar(identifier: .gregorian)
    if let zone = TimeZone(secondsFromGMT: seconds) { calendar.timeZone = zone }
    return calendar
  }

  /// The settings install would write, with invented paths and every tool; the menu-bar
  /// app's own script named too when `menubar`.
  static func settings(menubar: Bool = false) -> MenubarSettings {
    MenubarSettings(
      python: "/opt/sample/bin/python3",
      tools: [
        .crashkeep: "/opt/sample/crashkeep.py", .crashsieve: "/opt/sample/crashsieve.py",
        .devicepull: "/opt/sample/devicepull.py",
      ],
      waitingFile: "/opt/sample/state/waiting.json", pageFile: "/opt/sample/state/sweep.html",
      menubar: menubar ? "/opt/sample/menubar.py" : nil)
  }

  /// The same settings without devicepull, as on a Mac that does not pull from a device.
  static let settingsWithoutDevicepull = MenubarSettings(
    python: "/opt/sample/bin/python3",
    tools: [.crashkeep: "/opt/sample/crashkeep.py", .crashsieve: "/opt/sample/crashsieve.py"],
    waitingFile: "/opt/sample/state/waiting.json", pageFile: "/opt/sample/state/sweep.html")

  /// A status answer for `tool` at `exit`, with `summary` as its first reason, `verdict`
  /// in place of the one `exit` implies when given, and `rows` as its rows.
  static func status(
    _ tool: String, exit: Int, summary: String = "healthy", verdict: String? = nil,
    rows: [[String]] = [["archived", "12"]]
  ) -> Data {
    let reasons = exit == 0 ? "[]" : "[{\"kind\": \"needs attention\", \"text\": \"\(summary)\"}]"
    let verdict = verdict ?? (exit == 0 ? "healthy" : "needs attention")
    let rowsJSON = rows.map { "[" + $0.map { "\"\($0)\"" }.joined(separator: ", ") + "]" }
      .joined(separator: ", ")
    return Data(
      """
      {"format": 1, "tool": "\(tool)", "exit_code": \(exit), "verdict": "\(verdict)",
       "summary": "\(summary)", "rows": [\(rowsJSON)], "reasons": \(reasons)}
      """.utf8)
  }

  /// A board where every tool answered at exit 0, healthy but for each tool in `off`, which
  /// answered verdict "off", devicepull's answer carrying `devicepullRows`, and crashkeep's
  /// answer carrying `crashkeepRows` when non-empty.
  static func board(
    off: Set<Tool> = [], devicepullRows: [[String]] = [], crashkeepRows: [[String]] = []
  ) -> HealthBoard {
    var board = HealthBoard()
    for tool in Tool.allCases {
      let rows: [[String]] =
        switch tool {
        case .devicepull: devicepullRows
        case .crashkeep: crashkeepRows.isEmpty ? [["archived", "12"]] : crashkeepRows
        case .crashsieve: [["archived", "12"]]
        }
      let answer = status(
        tool.rawValue, exit: 0, verdict: off.contains(tool) ? "off" : nil, rows: rows)
      board.record(HealthJudge.row(for: tool, outcome: .exited(code: 0, output: answer)))
    }
    return board
  }

  /// One waiting row's JSON, invented.
  static func row(
    signature: String = "0123456789ab", process: String = "SampleApp", reports: String = "4",
    grewFrom: String = "2", last: String = "\"2021-03-05T04:00:00+00:00\""
  ) -> String {
    "{\"signature\": \"\(signature)\", \"process\": \"\(process)\", \"reports\": \(reports),"
      + " \"grew_from\": \(grewFrom), \"last\": \(last)}"
  }

  /// A `waiting.json` document with `waiting` as the waiting group's count and `rows` as
  /// its listed rows' JSON, built at `built`.
  static func waiting(
    total: String = "18", rows: [String] = [row()],
    built: String = "\"2021-03-06T07:08:00+00:00\"", format: String = "1"
  ) -> Data {
    Data(waitingText(total: total, rows: rows, built: built, format: format).utf8)
  }

  /// The same document as `waiting`, as text.
  static func waitingText(
    total: String = "18", rows: [String] = [row()],
    built: String = "\"2021-03-06T07:08:00+00:00\"", format: String = "1"
  ) -> String {
    """
    {"format": \(format), "built": \(built),
     "groups": {"waiting": \(total), "investigating": 1, "worth": 1, "reported": 1,
                "fixed": 1, "ours": 1, "ignored": 1, "unreadable": 1},
     "waiting": [\(rows.joined(separator: ", "))]}
    """
  }
}

extension MenuModel {
  /// The menu as `build` makes it, its times read at `Sample.now` on `Sample.calendar`, so
  /// a suite that checks no time need not pass them.
  static func build(
    version: String, waiting: WaitingRead, board: HealthBoard, settings: MenubarSettings,
    loginOn: Bool = true
  ) -> MenuModel {
    build(
      version: version, waiting: waiting, board: board, settings: settings, loginOn: loginOn,
      at: WallTime(now: Sample.now, calendar: Sample.calendar))
  }
}

extension HealthJudge {
  /// The row `outcome` makes on its own, a slow one (which only `HealthMonitor` can date)
  /// reading as waiting.
  static func row(for tool: Tool, outcome: CommandOutcome) -> HealthRow {
    answer(for: tool, outcome: outcome) ?? row(for: tool, standing: .waiting) { _ in "" }
  }
}

extension CommandOutcome {
  /// An exit with no stderr tail, the shape every test before the kit was written in.
  static func exited(code: Int32, output: Data) -> CommandOutcome {
    .exited(code: code, output: output, errorTail: "")
  }
}
