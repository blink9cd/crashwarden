import Foundation
import MenubarKitCore

/// What waits for triage, as problems: each signature by its newest report and its report count,
/// so one that was acknowledged is seen until another comes, and each burst by its own id. A
/// file that gives no time for a signature, as an older one does, leaves its count alone.
///
/// Acknowledging is quiet only: the triage window and the page still list everything.
public struct Findings: Equatable, Sendable {
  /// What a signature's problem starts its name with.
  static let signaturePrefix = "signature/"
  /// What a burst's problem starts its name with.
  static let burstPrefix = "burst/"
  /// A burst's one cause: its id already names the crashes of one build at one time, and
  /// each new signature in it waits on its own.
  private static let burstCause = "burst"

  /// What a signature's cause says of its reports: how many there are, and when the newest came.
  /// Neither is enough alone. A crash may come with no newer time (a report copied in late, one
  /// with no time to read, any beside one dated in the future), and one may come with no higher
  /// count (another was deleted).
  private struct Reports {
    /// How many there are.
    let count: Int
    /// When the newest came, in seconds since 1970; nil when the file gives no time.
    let newest: Double?

    /// What a cause that gives a time starts with, and what stands before its count.
    private static let (prefix, separator) = ("newest ", ", reports ")

    /// `signature`'s reports in `snapshot`, nil when it does not name it.
    init?(of signature: String, in snapshot: WaitingSnapshot) {
      guard let count = snapshot.reports[signature] else { return nil }
      self.count = count
      newest = snapshot.newest[signature]?.timeIntervalSince1970
    }

    /// The reports `cause` was made of, nil when it is not one `cause` gives.
    init?(cause: String) {
      let parts = cause.components(separatedBy: Self.separator)
      guard let last = parts.last, let count = Int(last) else { return nil }
      self.count = count
      if parts.count == 1 {
        newest = nil
        return
      }
      guard let time = Double(parts[0].dropFirst(Self.prefix.count)) else { return nil }
      newest = time
    }

    /// The signature's cause: the count alone when there is no time.
    var cause: String {
      newest.map { "\(Self.prefix)\($0)\(Self.separator)\(count)" } ?? String(count)
    }

    /// Whether these hold no report that `seen` did not cover: no more of them, and none after
    /// its newest. A time that is no longer given cannot be compared, so it may hide one.
    func hasNothingNew(since seen: Reports) -> Bool {
      guard count <= seen.count else { return false }
      guard let before = seen.newest else { return true }
      return newest.map { $0 <= before } ?? false
    }
  }

  /// Everything the file names, split by what is acknowledged.
  public let split: ProblemSplit<Problem>
  /// How many wait that the file only counts: they can be neither named nor acknowledged.
  let unnamed: Int
  /// The listed rows still to look at, newest first.
  let activeRows: [WaitingRow]
  /// The listed rows acknowledged, newest first.
  let acknowledgedRows: [WaitingRow]

  /// What `waiting` holds, split by `acknowledgments`; nothing when it cannot be judged.
  init(_ waiting: WaitingRead, acknowledgments: Acknowledgments) {
    guard case .ready(let snapshot) = waiting else {
      split = ProblemSplit([], acknowledgments: acknowledgments)
      (unnamed, activeRows, acknowledgedRows) = (0, [], [])
      return
    }
    let problems = Self.problems(snapshot)
    split = ProblemSplit(problems, acknowledgments: acknowledgments)
    unnamed = max(0, snapshot.waitingTotal - problems.count)
    let quiet = Set(split.acknowledged.map(\.id))
    activeRows = snapshot.rows.filter { !quiet.contains(Self.signaturePrefix + $0.signature) }
    acknowledgedRows = snapshot.rows.filter {
      quiet.contains(Self.signaturePrefix + $0.signature)
    }
  }

  /// How many still need a look: the section's count and the bar's.
  public var count: Int { split.count + unnamed }

  /// Whether to offer Acknowledge all beside the rows, each with a button of its own: for
  /// more than one finding, or for one with no row, such as a burst.
  var offersAcknowledgeAll: Bool {
    split.offersAcknowledgeAll || split.count > activeRows.count
  }

  /// Each signature and burst `snapshot` names, as a problem.
  static func problems(_ snapshot: WaitingSnapshot) -> [Problem] {
    let signatures = snapshot.reports.keys.sorted().compactMap { signature in
      Reports(of: signature, in: snapshot).map {
        Problem(id: signaturePrefix + signature, cause: $0.cause, light: .finding)
      }
    }
    return signatures
      + snapshot.bursts.map {
        Problem(id: burstPrefix + $0, cause: burstCause, light: .finding)
      }
  }

  /// Bring `acknowledgments` up to date with `waiting`, which changes nothing unless it was
  /// read. What no longer waits is dropped, but only when the file names everything that
  /// does. A signature that lost reports since it was acknowledged is acknowledged as it now
  /// stands, so its next report is still news, even one that only puts back what was lost: that
  /// cannot be told from a crash.
  static func reconcile(_ acknowledgments: inout Acknowledgments, with waiting: WaitingRead) {
    guard case .ready(let snapshot) = waiting else { return }
    let problems = problems(snapshot)
    for problem in problems
    where acknowledgments.causes(of: problem.id).contains(where: {
      hasNothingNew(problem, in: snapshot, since: $0)
    }) {
      acknowledgments.acknowledge(problem)
    }
    guard problems.count >= snapshot.waitingTotal else { return }
    let mine = acknowledgments.stored.keys.filter {
      $0.hasPrefix(signaturePrefix) || $0.hasPrefix(burstPrefix)
    }
    acknowledgments.reconcile(
      shown: [], healthy: Set(mine).subtracting(problems.map(\.id)), readable: true,
      absent: .unknown)
  }

  /// Whether `problem`, one of `snapshot`'s, is a signature with no report that `seen`, the cause
  /// it was acknowledged for, did not cover.
  private static func hasNothingNew(
    _ problem: Problem, in snapshot: WaitingSnapshot, since seen: String
  ) -> Bool {
    let signature = String(problem.id.dropFirst(signaturePrefix.count))
    guard let now = Reports(of: signature, in: snapshot), let before = Reports(cause: seen)
    else { return false }
    return now.hasNothingNew(since: before)
  }
}

/// The folded group of acknowledged findings.
public struct AcknowledgedFindings: Equatable, Sendable {
  /// How many are acknowledged.
  public let count: Int
  /// The newest of them the file lists, each with its own Undo.
  public let lines: [WaitingLine]
  /// How many more are acknowledged, which only the page shows.
  public var cut: Int { count - lines.count }
}
