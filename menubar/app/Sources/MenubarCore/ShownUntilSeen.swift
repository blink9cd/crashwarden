/// A failure line kept in the menu until the menu has shown it: the Check action's, and
/// each failed switch's, under one rule so the two cannot drift.
///
/// Every action closes the menu before it acts, and a switch's command can outlast the menu,
/// so a failure usually arrives while the menu is closed. The line shows at the next
/// opening, the first redraw that can show it, and is cleared at the opening after the menu
/// has been on screen with it drawn.
public struct ShownUntilSeen: Equatable, Sendable {
  /// The failure line, while there is one to show.
  public private(set) var line: String?
  /// Whether the menu has been on screen, and closed, since the line arrived.
  private var seen = false

  /// No line.
  public init() {}

  /// An action ended with `failure`, its line or nil: show it, or clear an earlier one.
  public mutating func record(_ failure: String?) {
    line = failure
    seen = false
  }

  /// The menu opened: a line it has already shown is cleared.
  public mutating func menuOpened() {
    if seen {
      line = nil
      seen = false
    }
  }

  /// The menu closed: a line it drew has now been seen. `drawn` is false when the line's
  /// place was not on screen, as under a collapsed section, so the line waits for an
  /// opening that draws it.
  public mutating func menuClosed(drawn: Bool) {
    if drawn, line != nil { seen = true }
  }
}
