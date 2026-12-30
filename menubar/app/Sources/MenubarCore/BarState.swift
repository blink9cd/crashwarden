import Foundation
import MenubarKitCore

// The bar's state is the kit's `BarState`; crashwarden builds it from the waiting file and
// the health rows' lights, and never makes the kit's `.failed` dot.

extension BarState {
  /// The state for `waiting`, with `acknowledged` of its findings, and the `lights` of the
  /// health problems still to look at. The dot is the worst problem by
  /// the kit's `Light.rank`: orange when any agent needs attention, else gray when any agent
  /// or the file cannot be judged, else blue while anything waits, since a waiting signature
  /// is a finding, which ranks last. The count is the findings not acknowledged. A light not yet asked,
  /// or switched off, draws nothing. With
  /// `alertsOff`, crashsieve's alert agent switched off, a file that is only stale is not
  /// unjudged: that agent rewrites it, so it goes stale by design. The count is nil at 0 or
  /// when the file cannot be judged, "1" to "99", then "99+".
  public static func make(
    waiting: WaitingRead, acknowledged: Int = 0, lights: [Light], alertsOff: Bool = false
  ) -> BarState {
    var findings = 0
    if case .ready(let snapshot) = waiting {
      findings = max(0, snapshot.waitingTotal - acknowledged)
    }
    var problems = lights.filter(\.isProblem)
    if waiting.isUnjudged(alertsOff: alertsOff) { problems.append(.unknown) }
    if findings > 0 { problems.append(.finding) }
    return BarState(problems: findings, worst: Light.worst(problems))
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
