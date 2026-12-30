import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

@Test func aBoardOfSomeToolsHoldsOnlyTheirRows() {
  var board = HealthBoard(tools: [.crashkeep, .crashsieve])
  #expect(board.rows.map(\.tool) == [.crashkeep, .crashsieve])
  // A tool the board does not hold reads as not yet asked, and recording it changes
  // nothing, so it can never light the dot.
  #expect(board.row(for: .devicepull).light == .waiting)
  board.record(HealthJudge.row(for: .devicepull, outcome: .timedOut))
  #expect(board.rows.map(\.tool) == [.crashkeep, .crashsieve])
  #expect(!board.needsAttention)
}

@Test func aHealthyAnswerIsGreenWithItsSummary() {
  let row = HealthJudge.row(
    for: .crashkeep, outcome: .exited(code: 0, output: Sample.status("crashkeep", exit: 0)))
  #expect(row.light == .good)
  #expect(row.detail == "healthy")
  #expect(row.report?.tool == "crashkeep")
  #expect(row.problem == nil)
}

@Test func anExitOfOneIsOrangeWithItsSummary() {
  let output = Sample.status("crashsieve", exit: 1, summary: "3 signatures waiting")
  let row = HealthJudge.row(for: .crashsieve, outcome: .exited(code: 1, output: output))
  #expect(row.light == .attention)
  #expect(row.detail == "3 signatures waiting")
}

@Test func onlyTheSummarysFirstLineIsTheDetail() {
  let output = Sample.status("crashsieve", exit: 1, summary: "first line\\nsecond line")
  let row = HealthJudge.row(for: .crashsieve, outcome: .exited(code: 1, output: output))
  #expect(row.detail == "first line")
  // The whole summary is kept, its newline spelled so it can never grow a row.
  #expect(row.report?.summary == #"first line\u000asecond line"#)
}

@Test func theDetailIsTheFirstLineShown() {
  let output = Sample.status("crashsieve", exit: 1, summary: #"sample\u202eexe\u0007\nmore"#)
  let row = HealthJudge.row(for: .crashsieve, outcome: .exited(code: 1, output: output))
  #expect(row.detail == #"sample\u202eexe\u0007"#)
}

@Test func anExitOfTwoIsGrayWithItsSummaryAsTheReason() {
  // A tool that is not installed answers exit 2 and says so in its summary; the row is
  // gray, keeps the answer, and lights the dot.
  let output = Sample.status("devicepull", exit: 2, summary: "not installed: no launch agent")
  let row = HealthJudge.row(for: .devicepull, outcome: .exited(code: 2, output: output))
  #expect(row.light == .unknown)
  #expect(row.detail == "not installed: no launch agent")
  #expect(row.report?.exitCode == 2)
  #expect(row.problem == nil)
  var board = HealthBoard()
  board.record(row)
  #expect(board.needsAttention)
}

@Test func aCommandThatCouldNotStartCannotJudge() {
  let row = HealthJudge.row(for: .crashkeep, outcome: .couldNotStart("no such file"))
  #expect(row.light == .unknown)
  #expect(row.problem == "the status command could not start: no such file")
}

@Test func anUndecodableAnswerCannotJudge() {
  let row = HealthJudge.row(
    for: .crashsieve, outcome: .exited(code: 1, output: Data("oops".utf8)))
  #expect(row.light == .unknown)
  #expect(row.detail == MenuText.cannotJudge)
  #expect(row.problem == "the answer was not status JSON (exit 1)")
}

@Test func anAnswerForAnotherToolCannotJudge() {
  let row = HealthJudge.row(
    for: .crashsieve, outcome: .exited(code: 0, output: Sample.status("crashkeep", exit: 0)))
  #expect(row.light == .unknown)
  #expect(row.problem == "the answer was for crashkeep, not crashsieve")
}

@Test func anAnswerDisagreeingWithItsExitCannotJudge() {
  let row = HealthJudge.row(
    for: .crashsieve, outcome: .exited(code: 0, output: Sample.status("crashsieve", exit: 1)))
  #expect(row.light == .unknown)
  #expect(row.problem == "the answer says exit 1 but the command exited 0")
}

@Test func aNewBoardIsCheckingEveryTool() {
  let board = HealthBoard()
  #expect(board.rows.map(\.tool) == Tool.allCases)
  #expect(board.rows.allSatisfy { $0.light == .waiting && $0.detail == MenuText.checking })
  // Not yet asked is not a problem: the dot stays off until an answer says otherwise.
  #expect(!board.needsAttention)
}

@Test func theDotShowsWhenAnyRowNeedsAttention() {
  var board = HealthBoard()
  for tool in Tool.allCases {
    let output = Sample.status(tool.rawValue, exit: 0)
    board.record(HealthJudge.row(for: tool, outcome: .exited(code: 0, output: output)))
  }
  #expect(!board.needsAttention)
  let output = Sample.status("devicepull", exit: 1, summary: "no copy for 7 days")
  board.record(HealthJudge.row(for: .devicepull, outcome: .exited(code: 1, output: output)))
  #expect(board.needsAttention)
  #expect(board.rows.filter(\.isSetUp).map(\.light) == [.good, .good, .attention])
}

@Test func devicesArePulledFirstOnlyWhenDevicepullAnsweredSwitchedOn() {
  #expect(Sample.board().checkSteps.contains(.devicePull))
  #expect(!Sample.board(off: [.devicepull]).checkSteps.contains(.devicePull))
  #expect(!HealthBoard().checkSteps.contains(.devicePull))
  #expect(!HealthBoard(tools: [.crashkeep, .crashsieve]).checkSteps.contains(.devicePull))
  var board = Sample.board()
  board.record(HealthJudge.row(for: .devicepull, outcome: .timedOut))
  #expect(!board.checkSteps.contains(.devicePull))
  let output = Sample.status("devicepull", exit: 1, summary: "no copy for 7 days")
  board.record(HealthJudge.row(for: .devicepull, outcome: .exited(code: 1, output: output)))
  #expect(board.checkSteps.contains(.devicePull))
}

// MARK: Nothing set up

@Test(arguments: [Int32(0), 2])
func aToolWithNothingSetUpIsQuiet(code: Int32) {
  // devicepull with no config answers exit 2, and with a config naming no device exit 0.
  let answer = Sample.status(
    "devicepull", exit: Int(code), summary: "no devices are set up", rows: [["setup", "none"]])
  let row = HealthJudge.row(for: .devicepull, outcome: .exited(code: code, output: answer))
  #expect(!row.isSetUp)
  #expect(!row.lightsDot)
  var board = Sample.board()
  board.record(row)
  #expect(!board.needsAttention)
  #expect(!board.checkSteps.contains(.devicePull))
  #expect(board.rows.filter(\.isSetUp).map(\.light) == [.good, .good])
}

@Test func aDevicepullFailingForAnyOtherReasonStillShows() {
  // Only the exact row means nothing is set up: any other answer, and no answer, is a
  // tool with work to do, whose failure lights the dot.
  let otherRows: [[[String]]] = [[], [["setup", "done"]], [["device none", "on usb"]]]
  let answers = otherRows.map { rows in
    CommandOutcome.exited(
      code: 2,
      output: Sample.status("devicepull", exit: 2, summary: "not installed", rows: rows))
  }
  for outcome in answers + [.couldNotStart("no such file")] {
    let row = HealthJudge.row(for: .devicepull, outcome: outcome)
    #expect(row.isSetUp)
    #expect(row.lightsDot)
    var board = Sample.board()
    board.record(row)
    #expect(board.needsAttention)
    #expect(board.rows.filter(\.isSetUp).map(\.light) == [.good, .good, .unknown])
  }
}

@Test func aToolNotYetAskedCountsAsSetUp() {
  #expect(HealthJudge.checking(.devicepull).isSetUp)
}
