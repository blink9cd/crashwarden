import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

@Test func aBoardOfSomeToolsHoldsOnlyTheirRows() {
  var board = HealthBoard(tools: [.crashkeep, .crashsieve])
  #expect(board.rows.map(\.tool) == [.crashkeep, .crashsieve])
  // A tool the board does not hold reads as not yet asked, and recording it changes
  // nothing, so it can never light the dot.
  #expect(board.row(for: .devicepull).light == .pending)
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

@Test func aTimedOutCommandCannotJudge() {
  let row = HealthJudge.row(for: .crashkeep, outcome: .timedOut)
  #expect(row.light == .unknown)
  #expect(row.detail == MenuText.cannotJudge)
  #expect(row.problem == "the status command timed out")
  #expect(row.report == nil)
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
  #expect(board.rows.allSatisfy { $0.light == .pending && $0.detail == MenuText.checking })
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
  #expect(board.lights == [.good, .good, .attention])
}

@Test func devicesArePulledFirstOnlyWhenDevicepullAnsweredSwitchedOn() {
  #expect(Sample.board().pullsDevices)
  #expect(!Sample.board(off: [.devicepull]).pullsDevices)
  #expect(!HealthBoard().pullsDevices)
  #expect(!HealthBoard(tools: [.crashkeep, .crashsieve]).pullsDevices)
  var board = Sample.board()
  board.record(HealthJudge.row(for: .devicepull, outcome: .timedOut))
  #expect(!board.pullsDevices)
  let output = Sample.status("devicepull", exit: 1, summary: "no copy for 7 days")
  board.record(HealthJudge.row(for: .devicepull, outcome: .exited(code: 1, output: output)))
  #expect(board.pullsDevices)
}

@Test func eachLightDrawsAsTheKitsSharedLight() {
  // Pending has no kit light of its own: it draws as the shared gray dot, and the row's
  // own detail still says it is checking.
  let lights: [MenubarCore.Light] = [.good, .attention, .unknown, .pending, .off]
  let kit: [MenubarKitCore.Light] = [.good, .attention, .unknown, .unknown, .off]
  #expect(lights.map(\.kitLight) == kit)
}
