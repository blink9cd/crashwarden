import Foundation
import Testing

@testable import MenubarCore

/// The instant `text`, an ISO 8601 time with its offset.
private func instant(_ text: String) -> Date {
  ISO8601DateFormatter().date(from: text) ?? .distantPast
}

/// `date` as the STATUS section shows it, read at `now` on `calendar` (UTC by default).
private func shown(_ date: String, now: String, calendar: Calendar = Sample.calendar) -> String {
  StatusTime.text(instant(date), now: instant(now), calendar: calendar)
}

// MARK: The time's wording

@Test(arguments: [
  ("2021-11-24T14:15:00Z", "2:15 PM"),
  ("2021-11-24T00:05:00Z", "12:05 AM"),
  ("2021-11-24T12:00:00Z", "12:00 PM"),
  ("2021-11-24T09:07:00Z", "9:07 AM"),
])
func aTimeTheSameDayShowsTheClockAlone(date: String, text: String) {
  #expect(shown(date, now: "2021-11-24T23:59:00Z") == text)
}

@Test func theDayBeforeSaysYesterday() {
  #expect(shown("2021-11-23T14:15:00Z", now: "2021-11-24T00:01:00Z") == "yesterday 2:15 PM")
}

@Test(arguments: [
  ("2021-11-22T14:15:00Z", "Nov 22 2:15 PM"),
  ("2021-01-02T03:04:00Z", "Jan 2 3:04 AM"),
  ("2020-12-31T23:59:00Z", "Dec 31 11:59 PM"),
])
func anOlderDayShowsItsMonthAndDay(date: String, text: String) {
  #expect(shown(date, now: "2021-11-24T08:00:00Z") == text)
}

@Test func aTimeInTheFutureShowsItsClockAsForToday() {
  // A clock that moved: the time alone, never a date that reads as long ago.
  #expect(shown("2021-11-26T14:15:00Z", now: "2021-11-24T08:00:00Z") == "2:15 PM")
}

@Test func theDayIsTheCalendarsOwn() {
  // 03:00 UTC is 22:00 the evening before, five hours west.
  let west = Sample.zonedCalendar(secondsFromGMT: -5 * 3600)
  #expect(
    shown("2021-11-24T03:00:00Z", now: "2021-11-24T08:00:00Z", calendar: west)
      == "yesterday 10:00 PM")
}

/// An `identifier` calendar `seconds` east of UTC: the user's own, which need not be
/// Gregorian.
private func calendar(_ identifier: Calendar.Identifier, secondsFromGMT seconds: Int = 0)
  -> Calendar
{
  var calendar = Calendar(identifier: identifier)
  if let zone = TimeZone(secondsFromGMT: seconds) { calendar.timeZone = zone }
  return calendar
}

@Test func aHebrewThirteenthMonthShowsItsGregorianMonthAndDay() {
  // 2021-08-20 falls in Elul, the Hebrew calendar's month 13: the names have twelve.
  #expect(
    shown("2021-08-20T14:15:00Z", now: "2021-08-24T08:00:00Z", calendar: calendar(.hebrew))
      == "Aug 20 2:15 PM")
}

@Test(arguments: [Calendar.Identifier.islamic, .persian, .chinese, .ethiopicAmeteMihret])
func aNonGregorianCalendarShowsTheGregorianMonthAndDay(identifier: Calendar.Identifier) {
  #expect(
    shown("2021-11-22T14:15:00Z", now: "2021-11-24T08:00:00Z", calendar: calendar(identifier))
      == "Nov 22 2:15 PM")
}

@Test func aNonGregorianCalendarsDaysAreInItsTimeZone() {
  // Five hours west, 03:00 UTC is the evening before and 08:00 UTC is the same day.
  let west = calendar(.hebrew, secondsFromGMT: -5 * 3600)
  #expect(
    shown("2021-11-24T03:00:00Z", now: "2021-11-24T08:00:00Z", calendar: west)
      == "yesterday 10:00 PM")
  #expect(shown("2021-11-24T06:00:00Z", now: "2021-11-24T08:00:00Z", calendar: west) == "1:00 AM")
}

@Test func everyMonthHasItsShortName() {
  #expect(MenuText.monthNames.count == 12)
  #expect(MenuText.monthNames.first == "Jan")
  #expect(MenuText.monthNames.last == "Dec")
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
