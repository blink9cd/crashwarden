import Foundation
import Testing

import enum MenubarKitCore.BarDot
import struct MenubarKitCore.BarState
import enum MenubarKitCore.Light

@testable import MenubarCore

/// A ready read with `total` crashes waiting and no rows listed.
private func waiting(_ total: Int) -> WaitingRead {
  .ready(WaitingSnapshot(built: Sample.built, waitingTotal: total, rows: []))
}

/// Each waiting count with the count text the bar shows for it.
private let counts: [(Int, String?)] = [(0, nil), (1, "1"), (99, "99"), (100, "99+")]

/// Each set of health lights with the dot it draws when nothing waits.
private let lightSets: [([Light], BarDot?)] = [
  ([], nil),
  ([.good, .good, .good], nil),
  ([.waiting, .waiting, .waiting], nil),
  ([.good, .waiting], nil),
  ([.good, .attention, .good], .attention),
  ([.unknown, .good], .unknown),
  ([.waiting, .unknown], .unknown),
  ([.unknown, .attention], .attention),
  ([.attention, .unknown, .waiting], .attention),
]

/// A waiting signature is a finding, which ranks last on the dot: the agents' lights choose
/// the dot whenever one is worse than healthy, and only with none does a count bring the
/// blue finding dot. The count is the waiting total.
@Test(arguments: counts, lightSets)
func aCountBringsTheBlueDotOnlyWhenNothingIsWorse(
  count: (Int, String?), lights: ([Light], BarDot?)
) {
  let state = BarState.make(waiting: waiting(count.0), lights: lights.0)
  let blue: BarDot? = count.1 == nil ? nil : .finding
  #expect(state == BarState(count: count.1, dot: lights.1 ?? blue))
}

@Test func aCountWithAnAgentThatCannotBeJudgedDrawsTheGrayDot() {
  // Gray ranks above blue, so a finding never hides an agent nobody can judge.
  let state = BarState.make(waiting: waiting(3), lights: [.unknown])
  #expect(state == BarState(count: "3", dot: .unknown))
}

@Test func aCountWithEveryAgentQuietDrawsTheBlueDot() {
  let state = BarState.make(waiting: waiting(2), lights: [.good, .off, .waiting])
  #expect(state == BarState(count: "2", dot: .finding))
}

@Test func aLargeCountStillReadsNinetyNinePlus() {
  #expect(BarState.make(waiting: waiting(12_345), lights: []).count == "99+")
}

@Test func aStaleFileDrawsTheGrayDotWhileTheAlertsAreOn() {
  let state = BarState.make(waiting: .stale(built: Sample.built), lights: [.good])
  #expect(state == BarState(count: nil, dot: .unknown))
}

@Test func aStaleFileDrawsNoDotWhileTheAlertsAreSwitchedOff() {
  // The alert agent rewrites the file; switched off, it goes stale by design.
  let state = BarState.make(
    waiting: .stale(built: Sample.built), lights: [.good, .off], alertsOff: true)
  #expect(state == BarState(count: nil, dot: nil))
}

@Test func anyOtherUnjudgedFileStillDrawsTheGrayDotWhileTheAlertsAreOff() {
  let state = BarState.make(
    waiting: .unjudged("waiting.json is missing"), lights: [.off], alertsOff: true)
  #expect(state.dot == .unknown)
}

@Test func aMissingFileDrawsTheGrayDotEvenWhileTheAlertsAreOff() {
  #expect(BarState.make(waiting: .missing, lights: [.off], alertsOff: true).dot == .unknown)
}

@Test(arguments: lightSets)
func aWaitingFileThatCannotBeJudgedDrawsTheGrayDotUnlessOrangeWins(lights: ([Light], BarDot?)) {
  let state = BarState.make(waiting: .unjudged("waiting.json is missing"), lights: lights.0)
  #expect(state.count == nil)
  #expect(state.dot == (lights.1 == .attention ? .attention : .unknown))
}

/// Every waiting read crashwarden can hold, for the red dot's test.
private let everyRead: [WaitingRead] = [
  waiting(0), waiting(4), .stale(built: Sample.built), .missing,
  .unjudged("waiting.json is missing"),
]

/// The kit draws its failed dot red, where crashwarden's own drawing once drew it orange, so
/// crashwarden must never make it: what needs a look is orange, what cannot be judged gray.
@Test(arguments: everyRead, [false, true])
func theBarNeverDrawsTheRedFailedDot(read: WaitingRead, alertsOff: Bool) {
  let lights: [Light] = [.good, .attention, .unknown, .waiting, .off]
  for light in lights {
    #expect(BarState.make(waiting: read, lights: [light], alertsOff: alertsOff).dot != .failed)
  }
}
