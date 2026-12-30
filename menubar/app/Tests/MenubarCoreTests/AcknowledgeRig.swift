import Foundation
import MenubarKitCore

@testable import MenubarCore

/// One reason in a status answer, as the tools write it.
struct Said {
  var kind = "needs attention"
  let text: String
  /// The tool's own cause; nil as an older tool, which sends none.
  var cause: String?
  /// Each thing the reason stands for; nil for a reason that is one thing.
  var causes: [String]?
  /// The device whose snooze clears it.
  var snooze: String?
  var late = false

  /// The reason's JSON object.
  var object: [String: Any] {
    var made: [String: Any] = ["kind": kind, "text": text]
    if let cause { made["cause"] = cause }
    if let causes { made["causes"] = causes }
    if let snooze { made["snooze"] = snooze }
    if late { made["late"] = true }
    return made
  }
}

/// A configured app over fakes, and the clicks and answers that move its problems.
@MainActor
final class AcknowledgeRig {
  let runner = FakeRunner()
  let clock = FakeClock()
  let files = FakeFileReader()
  let store = FakeAcknowledgmentStore()
  private(set) var controller: MenubarController

  /// The app, started, with nothing waiting.
  init() {
    files.files[Sample.settings().waitingFile] = .data(Sample.waiting(total: "0", rows: []))
    controller = Self.controller(runner, clock, files, store)
    controller.start()
  }

  private static func controller(
    _ runner: FakeRunner, _ clock: FakeClock, _ files: FakeFileReader,
    _ store: FakeAcknowledgmentStore
  ) -> MenubarController {
    MenubarController(
      settings: .loaded(Sample.settings()), runner: runner, clock: clock, files: files,
      uid: 501, wallClock: { Sample.now.addingTimeInterval(clock.now) },
      calendar: Sample.calendar, store: store)
  }

  /// Quit and open the app again: only what the store kept is left.
  func restart() {
    runner.answerAll { _ in .timedOut }
    controller = Self.controller(runner, clock, files, store)
    controller.start()
  }

  /// The menu now, and one tool's line in it.
  var menu: MenuModel { controller.menu(version: "0.1.0") }
  func line(_ tool: Tool) -> HealthLine? { menu.health.first { $0.tool == tool } }
  /// Whether the bar shows a dot.
  var isLit: Bool { controller.barState.dot != nil }

  /// `tool` answers, at `exit`, with `reasons`, its last try at each of `unreachable` not
  /// having reached the device.
  func say(
    _ tool: Tool, _ reasons: [Said] = [], exit: Int32 = 1, partial: Bool = false,
    rows: [[String]] = [], unreachable: [String] = []
  ) {
    var answer: [String: Any] = [
      "format": 1, "tool": tool.rawValue, "exit_code": Int(exit),
      "verdict": exit == 0 ? "healthy" : "needs attention",
      "summary": reasons.first?.text ?? "healthy", "rows": rows,
      "reasons": reasons.map(\.object),
    ]
    if partial { answer["partial"] = true }
    if !unreachable.isEmpty { answer["unreachable"] = unreachable }
    let output = (try? JSONSerialization.data(withJSONObject: answer)) ?? Data()
    end(tool, .exited(code: exit, output: output, errorTail: ""))
  }

  /// `tool`'s status command ends as `outcome`, twice, since the first answer that would
  /// light the dot is held until a second one agrees.
  func end(_ tool: Tool, _ outcome: CommandOutcome) {
    for _ in 1...2 {
      controller.refresh(tool) {}
      runner.answer(containing: "\(tool.rawValue).py", with: outcome)
    }
  }

  /// The waiting file is written with `reports` by signature, listing the first `listed`
  /// by name, naming every one and `bursts`, and counting `extra` more it does not name.
  /// `newest` gives a signature's newest report as an hour of one day; without it, the file is
  /// an older one, which gives none.
  func wait(
    _ reports: [String: Int], newest: [String: Int]? = nil, bursts: [String] = [],
    listed: Int = 100, extra: Int = 0
  ) {
    let rows = reports.sorted { $0.key < $1.key }.prefix(listed).map {
      Sample.row(signature: $0.key, reports: String($0.value), grewFrom: "null")
    }
    let total = reports.count + bursts.count + extra
    var text = Sample.waitingText(total: String(total), rows: rows, built: built)
    let names = reports.map { "\"\($0.key)\": \($0.value)" }.joined(separator: ", ")
    let ids = bursts.map { "\"\($0)\"" }.joined(separator: ", ")
    text.removeLast()
    text += ", \"signatures\": {\(names)}, \"bursts\": [\(ids)]"
    if let newest {
      let times = newest.map { "\"\($0.key)\": \"2021-03-05T0\($0.value):00:00+00:00\"" }
      text += ", \"newest\": {\(times.joined(separator: ", "))}"
    }
    write(.data(Data("\(text)}".utf8)))
  }

  /// The waiting file reads as `file`.
  func write(_ file: FileRead) {
    files.files[Sample.settings().waitingFile] = file
    controller.waitingFileChanged()
  }

  private var built: String { "\"2021-03-06T07:08:00+00:00\"" }
}
