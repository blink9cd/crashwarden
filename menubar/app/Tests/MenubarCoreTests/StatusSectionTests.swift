import Foundation
import Testing

@testable import MenubarCore

/// The instant `text`, an ISO 8601 time with its offset.
private func instant(_ text: String) -> Date {
  ISO8601DateFormatter().date(from: text) ?? .distantPast
}

// MARK: Last checked

@Test func lastCheckedIsTheWaitingFilesBuildTimeEvenWhenStale() {
  let snapshot = WaitingSnapshot(built: Sample.built, waitingTotal: 0, rows: [])
  #expect(StatusSection.lastChecked(.ready(snapshot)) == .time(Sample.built))
  #expect(StatusSection.lastChecked(.stale(built: Sample.built)) == .time(Sample.built))
}

@Test func lastCheckedIsNeverWithoutTheFileAndLeftOutWhenItCannotBeRead() {
  #expect(StatusSection.lastChecked(.missing) == .never)
  #expect(StatusSection.lastChecked(.unjudged("waiting.json is not a JSON object")) == nil)
}

// MARK: Devices pulled

/// A board whose devicepull answer carries a device row and `lastPull` as its last pull,
/// none when nil, switched off when `off`.
private func board(lastPull: String?, off: Bool = false) -> HealthBoard {
  var rows = [["device AAAA", "on devicectl"]]
  if let lastPull { rows.append(["last pull", lastPull]) }
  return Sample.board(off: off ? [.devicepull] : [], devicepullRows: rows)
}

@Test func devicesPulledIsTheLastPullRowsTime() {
  let pulled = StatusSection.lastPull(board(lastPull: "2021-03-06T02:00:00-05:00"))
  #expect(pulled == .time(instant("2021-03-06T07:00:00Z")))
}

@Test func devicesPulledStillShowsWhileDevicepullIsOff() {
  let pulled = StatusSection.lastPull(board(lastPull: "2021-03-06T02:00:00-05:00", off: true))
  #expect(pulled == .time(instant("2021-03-06T07:00:00Z")))
}

@Test func devicesPulledIsNeverWhenNoDeviceWasCopied() {
  #expect(StatusSection.lastPull(board(lastPull: "never")) == .never)
}

@Test(arguments: ["yesterday", "2021-03-06T02:00:00", ""])
func aLastPullValueThatIsNotATimeLeavesTheRowOut(value: String) {
  #expect(StatusSection.lastPull(board(lastPull: value)) == nil)
}

@Test func devicesPulledIsLeftOutWithoutTheRowOrAnAnswer() {
  #expect(StatusSection.lastPull(board(lastPull: nil)) == nil)
  var unanswered = Sample.board()
  unanswered.record(HealthJudge.row(for: .devicepull, outcome: .timedOut))
  #expect(StatusSection.lastPull(unanswered) == nil)
  #expect(StatusSection.lastPull(HealthBoard(tools: [.crashkeep, .crashsieve])) == nil)
}

// MARK: The section in the menu

@Test func theMenuShowsBothStatusRowsUnderTheirHeader() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: .stale(built: Sample.built),
    board: board(lastPull: "2021-03-05T14:15:00+00:00"), settings: Sample.settings(),
    at: WallTime(now: Sample.now, calendar: Sample.calendar))
  #expect(menu.statusHeader == "STATUS")
  #expect(
    menu.status == [
      StatusLine(label: "Last checked", value: "7:08 AM"),
      StatusLine(label: "Devices pulled", value: "yesterday 2:15 PM"),
    ])
}

@Test func theMenuSaysNeverForAMissingFileAndNoCopy() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: .missing, board: board(lastPull: "never"),
    settings: Sample.settings())
  #expect(menu.waiting == .message("waiting.json is missing"))
  #expect(
    menu.status == [
      StatusLine(label: "Last checked", value: "never"),
      StatusLine(label: "Devices pulled", value: "never"),
    ])
}

@Test func theMenuLeavesOutWhatItCannotSay() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: .unjudged("waiting.json is over 64 KiB"),
    board: board(lastPull: nil), settings: Sample.settings())
  #expect(menu.status.isEmpty)
  #expect(MenuModel.unconfigured(.missing, version: "0.1.0").status.isEmpty)
}

@Test func theLastPullRowIsNoDevice() {
  let section = SettingsSection.build(
    board: board(lastPull: "never"), settings: Sample.settings())
  #expect(section.devices.map(\.id) == [.device(id: "AAAA")])
}

/// devicepull writes whole seconds today; a time with a fraction reads all the same, as
/// the waiting file's times do, rather than the row vanishing.
@Test func devicesPulledReadsATimeWithFractionalSeconds() {
  let pulled = StatusSection.lastPull(board(lastPull: "2021-03-06T02:00:00.250-05:00"))
  #expect(pulled == .time(instant("2021-03-06T07:00:00Z").addingTimeInterval(0.25)))
}

// MARK: Saved

@Test func savedRowShownFromCrashkeep() {
  let health = Sample.board(
    devicepullRows: [["last pull", "2021-03-05T14:15:00+00:00"]],
    crashkeepRows: [["status", "healthy"], ["saved", "89 deleted, 14 retired of 142"]])
  let menu = MenuModel.build(
    version: "0.1.0", waiting: .stale(built: Sample.built),
    board: health, settings: Sample.settings(),
    at: WallTime(now: Sample.now, calendar: Sample.calendar))
  #expect(
    menu.status == [
      StatusLine(label: "Last checked", value: "7:08 AM"),
      StatusLine(label: "Devices pulled", value: "yesterday 2:15 PM"),
      StatusLine(label: MenuText.saved, value: "89 deleted, 14 retired of 142"),
    ])
}

@Test func savedRowShownWhenCrashkeepOff() {
  let health = Sample.board(
    off: [.crashkeep], crashkeepRows: [["saved", "89 deleted, 14 retired of 142"]])
  #expect(StatusSection.saved(health) == "89 deleted, 14 retired of 142")
}

@Test func savedRowRetiredOnly() {
  let health = Sample.board(crashkeepRows: [["saved", "14 retired of 142"]])
  #expect(StatusSection.saved(health) == "14 retired of 142")
}

@Test func savedRowOmittedWhenAbsentOrEmpty() {
  #expect(StatusSection.saved(Sample.board()) == nil)
  #expect(StatusSection.saved(Sample.board(crashkeepRows: [["saved", ""]])) == nil)
  #expect(StatusSection.saved(Sample.board(crashkeepRows: [["saved", "   \\t\\n  "]])) == nil)

  var unanswered = Sample.board()
  unanswered.record(HealthJudge.row(for: .crashkeep, outcome: .timedOut))
  #expect(StatusSection.saved(unanswered) == nil)
  #expect(StatusSection.saved(HealthBoard(tools: [.crashsieve])) == nil)
}

@Test func savedRowSanitizesControlCharacters() {
  let health = Sample.board(
    crashkeepRows: [["saved", "89 deleted\\u0007, 14 retired\\nof 142"]])
  #expect(StatusSection.saved(health) == "89 deleted\\u0007, 14 retired\\u000aof 142")
}
