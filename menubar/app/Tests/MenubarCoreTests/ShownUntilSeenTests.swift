import Foundation
import Testing

@testable import MenubarCore

// The one "shown until seen" rule, which the Check action's failure line and each failed
// switch's line share: a line arriving while the menu is closed shows at the next opening,
// and is cleared at the opening after the menu has been on screen with it.

/// Every action closes the menu first, so a failure usually arrives while it is closed: it
/// shows at the next opening and is gone at the one after.
@Test func aFailureArrivingWhileClosedShowsAtTheNextOpeningAndClearsAtTheOneAfter() {
  var notice = ShownUntilSeen()
  #expect(notice.line == nil)
  notice.record(CheckCommands.failure(for: .exited(code: 5, output: Data()), step: .alertAgent))
  #expect(notice.line == "Check for new crashes failed: the alert agent: launchctl exited 5")
  notice.menuOpened()
  #expect(notice.line != nil)
  notice.menuClosed(drawn: true)
  #expect(notice.line != nil)
  notice.menuOpened()
  #expect(notice.line == nil)
}

@Test func aFailureArrivingWhileOpenClearsAtTheNextOpening() {
  var notice = ShownUntilSeen()
  notice.menuOpened()
  notice.record(CheckCommands.failure(for: .exited(code: 5, output: Data()), step: .alertAgent))
  #expect(notice.line != nil)
  notice.menuClosed(drawn: true)
  notice.menuOpened()
  #expect(notice.line == nil)
}

@Test func aSuccessClearsAnEarlierFailure() {
  var notice = ShownUntilSeen()
  notice.record(CheckCommands.failure(for: .exited(code: 5, output: Data()), step: .alertAgent))
  notice.record(CheckCommands.failure(for: .exited(code: 0, output: Data()), step: .alertAgent))
  #expect(notice.line == nil)
  notice.menuClosed(drawn: true)
  notice.menuOpened()
  #expect(notice.line == nil)
}

@Test func aNewFailureAfterOneWasSeenShowsAgain() {
  var notice = ShownUntilSeen()
  notice.record(CheckCommands.failure(for: .exited(code: 5, output: Data()), step: .alertAgent))
  notice.menuOpened()
  notice.menuClosed(drawn: true)
  notice.record(CheckCommands.failure(for: .exited(code: 3, output: Data()), step: .alertAgent))
  notice.menuOpened()
  #expect(notice.line == "Check for new crashes failed: the alert agent: launchctl exited 3")
}

/// A line whose place was not on screen, its section collapsed, waits for an opening
/// that draws it.
@Test func aLineNotDrawnIsNotSeen() {
  var notice = ShownUntilSeen()
  notice.record("Check for new crashes failed: the alert agent: launchctl exited 5")
  notice.menuOpened()
  notice.menuClosed(drawn: false)
  notice.menuOpened()
  #expect(notice.line != nil)
  notice.menuClosed(drawn: true)
  notice.menuOpened()
  #expect(notice.line == nil)
}
