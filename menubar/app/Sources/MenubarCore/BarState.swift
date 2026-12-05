import Foundation
import MenubarKitCore

// The bar's state is the kit's `BarState`; crashwarden builds it from the waiting file and
// the health rows' lights, and never makes the kit's `.failed` dot.

extension BarState {
  /// The state for `waiting` and the health rows' `lights`. The dot is the worst problem by
  /// the kit's `Light.rank`: orange when any agent needs attention, else gray when any agent
  /// or the file cannot be judged, else blue while anything waits, since a waiting signature
  /// is a finding, which ranks last. The count is the waiting total. A light not yet asked,
  /// or switched off, draws nothing. With
  /// `alertsOff`, crashsieve's alert agent switched off, a file that is only stale is not
  /// unjudged: that agent rewrites it, so it goes stale by design. The count is nil at 0 or
  /// when the file cannot be judged, "1" to "99", then "99+".
  public static func make(
    waiting: WaitingRead, lights: [Light], alertsOff: Bool = false
  ) -> BarState {
    let count = countText(waiting)
    var problems = lights.filter { $0 == .attention || $0 == .unknown }.map(\.kitLight)
    if waiting.isUnjudged(alertsOff: alertsOff) { problems.append(.unknown) }
    if count != nil { problems.append(.finding) }
    let worst = problems.min { $0.rank < $1.rank }
    // The kit's own light-to-dot mapping, so the dot of each light is the kit's.
    return BarState(count: count, dot: BarState(problems: 0, worst: worst).dot)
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
