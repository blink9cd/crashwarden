import Foundation

/// The dot on the menu-bar glyph.
public enum BarDot: Equatable, Sendable {
  /// An agent needs a look: orange.
  case attention
  /// An agent, or the waiting file, cannot be judged: gray.
  case unknown
}

/// What the menu-bar item shows: the waiting count and the dot, each on its own, so
/// neither hides the other.
public struct BarState: Equatable, Sendable {
  /// The largest count shown as itself; anything above reads as `MenuText.countOverflow`,
  /// so the fixed slot never grows.
  public static let largestCount = 99

  /// The count beside the glyph: nil at 0 or when the file cannot be judged, "1" to "99",
  /// then "99+".
  public let count: String?
  /// The dot: nil when no agent needs attention or cannot be judged (each is healthy,
  /// switched off, or not yet asked) and the file reads, or is only stale while the alerts
  /// are switched off.
  public let dot: BarDot?

  /// A state from its parts, taken as given.
  public init(count: String?, dot: BarDot?) {
    self.count = count
    self.dot = dot
  }

  /// The state for `waiting` and the health rows' `lights`: orange when any agent needs
  /// attention, else gray when any agent or the file cannot be judged. A light not yet
  /// asked draws nothing. With `alertsOff`, crashsieve's alert agent switched off, a file
  /// that is only stale is not unjudged: that agent rewrites it, so it goes stale by design.
  public static func make(
    waiting: WaitingRead, lights: [Light], alertsOff: Bool = false
  ) -> BarState {
    let dot: BarDot?
    if lights.contains(.attention) {
      dot = .attention
    } else if lights.contains(.unknown) || waiting.isUnjudged(alertsOff: alertsOff) {
      dot = .unknown
    } else {
      dot = nil
    }
    return BarState(count: countText(waiting), dot: dot)
  }

  /// The count text for `waiting`.
  private static func countText(_ waiting: WaitingRead) -> String? {
    guard case .ready(let snapshot) = waiting, snapshot.waitingTotal > 0 else { return nil }
    return snapshot.waitingTotal > largestCount
      ? MenuText.countOverflow : String(snapshot.waitingTotal)
  }
}

extension WaitingRead {
  /// Whether the file could not be judged; a stale one is excused while `alertsOff`.
  func isUnjudged(alertsOff: Bool) -> Bool {
    switch self {
    case .ready: false
    case .unjudged, .missing: true
    case .stale: !alertsOff
    }
  }
}
