import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

// The two tests each kind of health problem owes, on the text its tool writes: acknowledged,
// it never comes back by itself, and it never hides a new one.

/// A kind of problem: the acknowledged reason, the same one worded later, and a new one.
struct Kind: Sendable, CustomTestStringConvertible {
  let name: String
  let tool: Tool
  let seen: [String]
  let same: [String]
  let new: [String]
  var testDescription: String { name }

  /// `pair`, a reason's text and its cause, as the tool says it.
  static func said(_ pair: [String]) -> Said {
    Said(text: pair[0], cause: pair.count > 1 ? pair[1] : nil)
  }
}

/// devicepull's line for device `id`, which no run has tried since the install.
private func neverPulled(_ id: String) -> String {
  "\(id): no copy attempted since the install, 2021-03-01T07:00:00, over 7 days ago; "
    + "the agent's log says why"
}

/// devicepull's line for a copy that failed on this Mac.
private let failedPull = "AAAA1234: the last run failed on this Mac: no tool"

/// The cause it gives that line, when the last copy that worked was at `copied`.
private func pullCause(_ copied: String) -> String {
  "AAAA1234: failed on this Mac since the copy at \(copied): no tool"
}

private let kinds = [
  Kind(
    name: "a report crashkeep could not keep", tool: .crashkeep,
    seen: [
      "failed to keep 1 report(s), first: a.ips: denied",
      "failed to keep 1 report(s): a.ips: denied",
    ],
    same: [
      "failed to keep 1 report(s), first: a.ips: denied",
      "failed to keep 1 report(s): a.ips: denied",
    ],
    new: [
      "failed to keep 1 report(s), first: b.ips: denied",
      "failed to keep 1 report(s): b.ips: denied",
    ]),
  Kind(
    name: "an archive over its size", tool: .crashkeep,
    seen: ["the archive is 510.2 MB, over the 500 MB warning", "the archive passed 500 MB"],
    same: ["the archive is 730.9 MB, over the 500 MB warning", "the archive passed 500 MB"],
    new: ["the archive is 1000.1 MB, over the 500 MB warning", "the archive passed 1000 MB"]),
  Kind(
    name: "crashkeep not running", tool: .crashkeep,
    seen: [
      "no run has recorded since 2021-03-01T07:00:00, over 2 days ago",
      "no run has recorded since 2021-03-01T07:00:00",
    ],
    same: [
      "no run has recorded since 2021-03-01T07:00:00, over 2 days ago: see the log",
      "no run has recorded since 2021-03-01T07:00:00",
    ],
    new: [
      "no run has recorded since 2021-03-04T07:00:00, over 2 days ago",
      "no run has recorded since 2021-03-04T07:00:00",
    ]),
  Kind(
    name: "a failed alert run", tool: .crashsieve,
    seen: ["the last alert run failed: the store is missing", "the store is missing"],
    same: ["the last alert run failed: the store is missing", "the store is missing"],
    new: ["the last alert run failed: no space", "no space"]),
  Kind(
    name: "a pull that failed on this Mac", tool: .devicepull,
    seen: [failedPull, pullCause("2021-03-05T07:00:00")],
    same: [failedPull, pullCause("2021-03-05T07:00:00")],
    new: [failedPull, pullCause("2021-03-06T07:00:00")]),
  Kind(
    name: "a pull never attempted", tool: .devicepull,
    seen: [neverPulled("AAAA1234")],
    same: [neverPulled("AAAA1234")],
    new: [neverPulled("BBBB5678")]),
]

@MainActor
@Test(arguments: kinds)
func anAcknowledgedProblemStaysQuietAndNeverHidesANewOne(kind: Kind) {
  let rig = AcknowledgeRig()
  rig.say(kind.tool, [Kind.said(kind.seen)])
  #expect(rig.line(kind.tool)?.control == .acknowledge)
  #expect(rig.isLit)
  rig.controller.acknowledge(kind.tool)
  #expect(rig.line(kind.tool)?.isQuiet == true)
  #expect(!rig.isLit)
  // Read again, slow to answer, and after a restart, it is still the one acknowledged.
  rig.say(kind.tool, [Kind.said(kind.same)])
  rig.end(kind.tool, .timedOut)
  #expect(!rig.isLit)
  rig.restart()
  #expect(!rig.isLit)
  rig.say(kind.tool, [Kind.said(kind.same)])
  #expect(!rig.isLit)
  #expect(rig.line(kind.tool)?.control == .undo)
  // Its row stays in place, saying what is wrong.
  #expect(rig.line(kind.tool)?.detail == Display.shown(kind.same[0]))
  // A new failure beside it, or in its place, shows, and leads the row.
  rig.say(kind.tool, [Kind.said(kind.same), Kind.said(kind.new)])
  #expect(rig.isLit)
  #expect(rig.line(kind.tool)?.detail == Display.shown(kind.new[0]))
  rig.say(kind.tool, [Kind.said(kind.new)])
  #expect(rig.isLit)
  #expect(rig.line(kind.tool)?.control == .acknowledge)
}

@MainActor
@Test func undoBringsARowBack() {
  let rig = AcknowledgeRig()
  rig.say(.crashkeep, [Said(text: "one"), Said(text: "two")])
  rig.controller.acknowledge(.crashkeep)
  #expect(!rig.isLit)
  #expect(rig.line(.crashkeep)?.detail == "one; two")
  rig.controller.undo(.crashkeep)
  #expect(rig.isLit)
  #expect(rig.line(.crashkeep)?.control == .acknowledge)
}

@MainActor
@Test func undoBringsBackEveryProblemOfARow() {
  let rig = AcknowledgeRig()
  let causes = ["one", "two", "three"]
  rig.say(.crashkeep, [Said(text: "one"), Said(text: "both", causes: ["two", "three"])])
  rig.controller.acknowledge(.crashkeep)
  #expect(rig.store.kept.stored.count == 3)
  rig.controller.undo(.crashkeep)
  #expect(rig.store.kept.stored.isEmpty)
  // Each lights the row by itself, not only the first.
  for cause in causes {
    rig.say(.crashkeep, [Said(text: cause)])
    #expect(rig.isLit)
  }
}

// MARK: A reason that stands for several things

/// crashkeep's line for `failures`, each a cause of its own.
private func unkept(_ failures: [String]) -> Said {
  Said(
    text: "failed to keep \(failures.count) report(s), first: \(failures[0])",
    cause: "failed to keep \(failures.count) report(s): \(failures.joined(separator: "; "))",
    causes: failures.map { "failed to keep a report: \($0)" })
}

@MainActor
@Test func oneOfSeveralFailuresClearingBringsNoneBack() {
  let rig = AcknowledgeRig()
  rig.say(.crashkeep, [unkept(["a.ips: denied", "b.ips: denied", "c.ips: denied"])])
  rig.controller.acknowledge(.crashkeep)
  rig.say(.crashkeep, [unkept(["b.ips: denied", "c.ips: denied"])])
  #expect(!rig.isLit)
  #expect(rig.line(.crashkeep)?.detail == "failed to keep 2 report(s), first: b.ips: denied")
  // The one that cleared is new if it fails again, and the row names it, not an old one.
  rig.say(.crashkeep, [unkept(["a.ips: denied", "b.ips: denied", "c.ips: denied"])])
  #expect(rig.isLit)
  #expect(rig.line(.crashkeep)?.detail == "failed to keep a report: a.ips: denied")
  rig.say(.crashkeep, [unkept(["b.ips: denied", "d.ips: denied", "e.ips: denied"])])
  #expect(rig.line(.crashkeep)?.detail == "failed to keep a report: d.ips: denied, and 1 more")
}

// MARK: Slow tools

@MainActor
@Test func aSlowToolsRowShowsTheNewFaultNotTheAcknowledgedOne() {
  let rig = AcknowledgeRig()
  let (old, new) = (Said(text: "old fault"), Said(text: "new fault"))
  rig.say(.crashkeep, [old])
  rig.controller.acknowledge(.crashkeep)
  rig.say(.crashkeep, [old, new])
  rig.end(.crashkeep, .timedOut)
  #expect(rig.line(.crashkeep)?.detail.hasPrefix("new fault, as of ") == true)
  #expect(rig.line(.crashkeep)?.help?.hasPrefix("new fault, as of ") == true)
  rig.clock.advance(by: defaultPatienceSeconds)
  rig.end(.crashkeep, .timedOut)
  #expect(rig.line(.crashkeep)?.detail == "new fault, no answer for 1 h")
  #expect(rig.line(.crashkeep)?.help?.hasSuffix(": new fault") == true)
}

@MainActor
@Test func aSilenceOverAnAcknowledgedFaultIsWhatTheRowSays() {
  let rig = AcknowledgeRig()
  rig.say(.crashkeep, [Said(text: "old fault")])
  rig.controller.acknowledge(.crashkeep)
  rig.clock.advance(by: defaultPatienceSeconds)
  rig.end(.crashkeep, .timedOut)
  #expect(rig.line(.crashkeep)?.detail == "no answer for 1 h")
  rig.controller.acknowledge(.crashkeep)
  #expect(rig.line(.crashkeep)?.detail == "old fault, no answer for 1 h")
}

@MainActor
@Test func aSlowToolKeepsEveryProblemItLastHad() {
  let rig = AcknowledgeRig()
  rig.say(.crashkeep, [Said(text: "one"), Said(text: "two")])
  rig.end(.crashkeep, .timedOut)
  #expect(rig.controller.problems(of: .crashkeep).map(\.cause) == ["one", "two"])
  #expect(rig.isLit)
  rig.clock.advance(by: defaultPatienceSeconds)
  rig.end(.crashkeep, .timedOut)
  #expect(rig.controller.problems(of: .crashkeep).map(\.cause) == ["one", "two", "no answer"])
}

@MainActor
@Test func aMendedProblemThatComesBackIsNew() {
  let rig = AcknowledgeRig()
  rig.say(.crashsieve, [Said(text: "no space")])
  rig.controller.acknowledge(.crashsieve)
  rig.say(.crashsieve, exit: 0)
  #expect(rig.line(.crashsieve)?.control == HealthControl.none)
  #expect(rig.store.kept.stored.isEmpty)
  rig.say(.crashsieve, [Said(text: "no space")])
  #expect(rig.isLit)
}

@MainActor
@Test func anAnswerThatLookedAtLessForgetsNothing() {
  // A partial answer, one with a read that ran out of time, and one that could not judge
  // each leave out a problem that may still be there.
  let rig = AcknowledgeRig()
  let known = Said(text: "no space")
  rig.say(.crashkeep, [known])
  rig.controller.acknowledge(.crashkeep)
  let late = Said(kind: "cannot judge", text: "the size took too long", late: true)
  rig.say(.crashkeep, [Said(text: "other")], partial: true)
  rig.say(.crashkeep, [Said(text: "other"), late])
  rig.say(.crashkeep, [Said(kind: "cannot judge", text: "no record")], exit: 2)
  rig.end(.crashkeep, .exited(code: 1, output: Data(), errorTail: "Traceback\nValueError: x"))
  rig.say(.crashkeep, [known])
  #expect(!rig.isLit)
}

@MainActor
@Test func aSwitchedOffAgentForgetsNothing() {
  let rig = AcknowledgeRig()
  rig.say(.crashkeep, [Said(text: "no space")])
  rig.controller.acknowledge(.crashkeep)
  let off = Sample.status("crashkeep", exit: 0, verdict: "off")
  rig.end(.crashkeep, .exited(code: 0, output: off))
  #expect(!rig.isLit)
  #expect(rig.store.kept.stored.count == 1)
}

@MainActor
@Test func aLateReadIsNoProblemAndHidesNone() {
  let rig = AcknowledgeRig()
  let late = Said(kind: "cannot judge", text: "the size took too long", late: true)
  rig.say(.crashkeep, [late, Said(text: "no space")])
  #expect(rig.controller.problems(of: .crashkeep).map(\.cause) == ["no space"])
  #expect(rig.isLit)
}

@MainActor
@Test func aProblemThatWorsensIsNew() {
  let rig = AcknowledgeRig()
  rig.say(.crashkeep, [Said(kind: "cannot judge", text: "no space")], exit: 2)
  #expect(rig.controller.barState.dot == .unknown)
  rig.controller.acknowledge(.crashkeep)
  #expect(!rig.isLit)
  rig.say(.crashkeep, [Said(text: "no space")])
  #expect(rig.isLit)
}

@MainActor
@Test func aCommandThatFailsAnotherWayIsNew() {
  let rig = AcknowledgeRig()
  let failed = { (tail: String) in
    CommandOutcome.exited(code: 1, output: Data(), errorTail: "Traceback\n\(tail)\n")
  }
  rig.end(.crashkeep, failed("ValueError: bad key"))
  #expect(rig.line(.crashkeep)?.detail == "the answer was not status JSON (exit 1)")
  rig.controller.acknowledge(.crashkeep)
  rig.end(.crashkeep, failed("ValueError: bad key"))
  #expect(!rig.isLit)
  rig.end(.crashkeep, failed("ImportError: no module"))
  #expect(rig.isLit)
}

@MainActor
@Test func anAnswerNamingNoReasonIsKnownByItsSummary() {
  let rig = AcknowledgeRig()
  rig.say(.crashkeep)
  #expect(rig.controller.problems(of: .crashkeep).map(\.cause) == ["healthy"])
  #expect(rig.line(.crashkeep)?.control == .acknowledge)
}

@MainActor
@Test func aLongSilenceIsAcknowledgedUntilTheToolAnswers() {
  let rig = AcknowledgeRig()
  rig.say(.crashkeep, [Said(text: "no space")])
  rig.controller.acknowledge(.crashkeep)
  let hour = { rig.clock.advance(by: defaultPatienceSeconds) }
  hour()
  rig.end(.crashkeep, .timedOut)
  // The silence is news of its own; the acknowledged failure under it is not.
  #expect(rig.isLit)
  rig.controller.acknowledge(.crashkeep)
  #expect(!rig.isLit)
  hour()
  rig.end(.crashkeep, .timedOut)
  #expect(!rig.isLit)
  // An answer, even one that could not judge, ends it, so the next silence is news.
  rig.say(.crashkeep, [Said(kind: "cannot judge", text: "no record")], exit: 2)
  rig.controller.acknowledge(.crashkeep)
  #expect(!rig.store.kept.stored.keys.contains("crashkeep/no answer"))
  hour()
  rig.end(.crashkeep, .timedOut)
  #expect(rig.isLit)
}

@MainActor
@Test func anAcknowledgedSilenceOutlastsARestart() {
  let rig = AcknowledgeRig()
  let silence = {
    rig.end(.crashkeep, .timedOut)
    rig.clock.advance(by: defaultPatienceSeconds)
    rig.end(.crashkeep, .timedOut)
  }
  silence()
  #expect(rig.isLit)
  rig.controller.acknowledge(.crashkeep)
  rig.restart()
  silence()
  #expect(rig.line(.crashkeep)?.control == .undo)
  #expect(!rig.isLit)
}

// MARK: Devices

private let stale = Said(
  text: "AAAA1234: no successful copy since 2021-02-01T07:00:00, over 7 days ago: not reachable",
  cause: "AAAA1234: not copied since the last copy, 2021-02-01T07:00:00", snooze: "AAAA1234")

@MainActor
@Test func aStaleDeviceAloneHasOnlyItsSnooze() {
  let rig = AcknowledgeRig()
  rig.say(.devicepull, [stale])
  #expect(rig.line(.devicepull)?.control == HealthControl.none)
  #expect(rig.isLit)
}

@MainActor
@Test func aStaleDeviceBesideAnotherProblemGoesQuietWithIt() {
  let rig = AcknowledgeRig()
  let failed = Said(text: "BBBB5678: the last run failed on this Mac: no tool")
  rig.say(.devicepull, [stale, failed])
  #expect(rig.line(.devicepull)?.control == .acknowledge)
  rig.controller.acknowledge(.devicepull)
  #expect(!rig.isLit)
  #expect(rig.line(.devicepull)?.control == .undo)
}

@MainActor
@Test func onlyAnUnusableSnoozeFileOffersReset() {
  let rig = AcknowledgeRig()
  rig.say(.devicepull, exit: 0, rows: [["snoozes", "2 set"]])
  #expect(rig.line(.devicepull)?.resetsSnoozes == false)
  let unusable = Said(text: "the snoozes cannot be read: not JSON; reset the snoozes")
  rig.say(.devicepull, [unusable], rows: [["snoozes", "unusable"]])
  #expect(rig.line(.devicepull)?.resetsSnoozes == true)
  #expect(rig.line(.devicepull)?.control == .acknowledge)
}

// MARK: Older and odd answers

@Test func anAddedKeyOfTheWrongKindReadsAsAnOlderAnswer() throws {
  let odd = """
    {"kind": "needs attention", "text": "no space", "cause": 3, "causes": [4], "late": "yes",
     "snooze": 4}
    """
  let reason = try JSONDecoder().decode(StatusReason.self, from: Data(odd.utf8))
  #expect(reason.causes == ["no space"])
  #expect(!reason.isLate)
  #expect(!reason.isSnoozable)
}

@Test func twoLongReasonsDifferingPastTheCutAreTwoProblems() throws {
  let long = String(repeating: "a", count: Display.cap + 10)
  let causes = try ["b", "c"].map { end in
    let data = Data("{\"kind\": \"needs attention\", \"text\": \"\(long)\(end)\"}".utf8)
    return try JSONDecoder().decode(StatusReason.self, from: data).causes
  }
  #expect(causes[0] != causes[1])
}
