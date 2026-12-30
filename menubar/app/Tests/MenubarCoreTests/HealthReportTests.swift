import Foundation
import Testing

@testable import MenubarCore

/// A status answer in the shape the three tools print, verbatim.
private let example = Data(
  """
  {
    "format": 1,
    "tool": "crashsieve",
    "exit_code": 1,
    "verdict": "needs attention",
    "summary": "3 signatures waiting",
    "rows": [["waiting", "3"], ["last sweep", "2021-03-06 07:08"]],
    "reasons": [{"kind": "needs attention", "text": "3 signatures waiting"}]
  }
  """.utf8)

@Test func theExampleDecodes() throws {
  let report = try HealthReport.decode(example)
  #expect(report.tool == "crashsieve")
  #expect(report.exitCode == 1)
  #expect(report.verdict == "needs attention")
  #expect(report.summary == "3 signatures waiting")
  #expect(
    report.rows == [
      StatusRow(label: "waiting", value: "3"),
      StatusRow(label: "last sweep", value: "2021-03-06 07:08"),
    ])
  #expect(report.reasons.map(\.kind) == ["needs attention"])
  #expect(report.reasons.map(\.text) == ["3 signatures waiting"])
  // An older tool names no cause: its text is one, and nothing says the answer is partial.
  #expect(report.reasons.map(\.causes) == [["3 signatures waiting"]])
  #expect(!report.reasons.contains { $0.isLate || $0.isSnoozable })
  #expect(!report.isPartial)
}

@Test(arguments: [("crashkeep", 0), ("crashsieve", 1), ("devicepull", 2)])
func eachToolAndExitDecodes(tool: String, exit: Int) throws {
  let report = try HealthReport.decode(Sample.status(tool, exit: exit))
  #expect(report.tool == tool)
  #expect(report.exitCode == exit)
}

@Test func aHealthyAnswerHasNoReasons() throws {
  let report = try HealthReport.decode(Sample.status("crashkeep", exit: 0))
  #expect(report.summary == "healthy")
  #expect(report.reasons.isEmpty)
}

@Test(arguments: [
  "{\"format\": 2, \"tool\": \"crashkeep\", \"exit_code\": 0, \"verdict\": \"healthy\","
    + " \"summary\": \"healthy\", \"rows\": [], \"reasons\": []}",
  "{\"format\": 1, \"tool\": \"crashkeep\", \"exit_code\": 3, \"verdict\": \"healthy\","
    + " \"summary\": \"healthy\", \"rows\": [], \"reasons\": []}",
  "{\"format\": 1, \"tool\": \"crashkeep\", \"exit_code\": 0, \"verdict\": \"healthy\","
    + " \"summary\": \"healthy\", \"rows\": [[\"one\"]], \"reasons\": []}",
  "{\"format\": 1, \"tool\": \"crashkeep\", \"exit_code\": 0, \"verdict\": \"healthy\","
    + " \"summary\": \"healthy\", \"rows\": [[\"a\", \"b\", \"c\"]], \"reasons\": []}",
  "{\"format\": 1, \"tool\": \"crashkeep\"}",
  "Traceback (most recent call last):",
  "",
])
func anythingElseIsRefused(text: String) {
  #expect(throws: (any Error).self) {
    try HealthReport.decode(Data(text.utf8))
  }
}

/// An answer whose every shown string holds a control, a format character, or too much.
private let hostile = Data(
  #"""
  {
    "format": 1,
    "tool": "crash\u0007keep",
    "exit_code": 1,
    "verdict": "needs attention",
    "summary": "first\u202e line\nsecond line \#(String(repeating: "s", count: 300))",
    "rows": [],
    "reasons": [{"kind": "needs\u200b attention", "text": "\u0007\#(String(repeating: "r", count: 300))"}]
  }
  """#.utf8)

@Test func everyShownStringIsSpelledAndCapped() throws {
  let report = try HealthReport.decode(hostile)
  #expect(report.tool == #"crash\u0007keep"#)
  #expect(report.headline == #"first\u202e line"#)
  #expect(report.summary.hasPrefix(#"first\u202e line\u000asecond line s"#))
  #expect(report.summary.unicodeScalars.count == Display.cap)
  #expect(report.reasons.first?.kind == #"needs\u200b attention"#)
  #expect(report.reasons.first?.text.hasPrefix(#"\u0007rrr"#) == true)
  #expect(report.reasons.first?.text.hasSuffix(Display.truncated) == true)
}

/// Whether every string the menu or the log may show from `report` is display-safe.
private func shownSafely(_ report: HealthReport) -> Bool {
  let shown =
    [report.tool, report.summary, report.headline]
    + report.reasons.flatMap { [$0.kind, $0.text] }
  return shown.allSatisfy(isDisplaySafe)
}

/// Any bytes, noise or a damaged answer, give a report or a refusal, never a crash: the
/// answer comes from another process, so the app cannot trust its shape. Every shown
/// string of a report is as the display step leaves it.
@Test func anyBytesGiveAReportOrARefusal() {
  var generator = SeededGenerator(seed: 0x00C0_FFEE)
  var decoded = 0
  for round in 0..<2000 {
    let base = round.isMultiple(of: 3) ? hostile : example
    let input =
      round.isMultiple(of: 2)
      ? generator.bytes(Int.random(in: 0...256, using: &generator))
      : generator.mutate(base, flips: Int.random(in: 1...4, using: &generator))
    if let report = try? HealthReport.decode(input) {
      decoded += 1
      #expect(shownSafely(report))
    }
  }
  // Some damaged answers still decode (a flipped byte inside a string), so both outcomes ran.
  #expect(decoded > 0)
  #expect(decoded < 2000)
}
