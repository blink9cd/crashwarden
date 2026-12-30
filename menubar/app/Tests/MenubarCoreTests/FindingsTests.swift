import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

// What waits for triage is acknowledged by its newest report and its count, or by its count alone
// from a file that gives no times: seen until another report comes.

private let first = "000000000001"
private let second = "000000000002"
private let burst = "aaaaaaaaaaaa"

@MainActor
@Test func anAcknowledgedSignatureIsQuietUntilItGrows() {
  let rig = AcknowledgeRig()
  rig.wait([first: 4, second: 1])
  #expect(rig.controller.barState == BarState(count: "2", dot: .finding))
  rig.controller.acknowledge(signature: first)
  #expect(rig.controller.barState == BarState(count: "1", dot: .finding))
  #expect(rig.menu.waitingHeader == MenuText.waitingHeader(count: 1))
  guard case .rows(let shown, let cut) = rig.menu.waiting else {
    Issue.record("no rows")
    return
  }
  #expect(shown.map(\.signature) == [second])
  #expect(cut == 0)
  #expect(rig.menu.acknowledged.lines.map(\.signature) == [first])
  // Another sweep, a stale or missing file, and a restart change nothing.
  rig.wait([first: 4, second: 1])
  rig.write(.missing)
  rig.restart()
  rig.wait([first: 4, second: 1])
  #expect(rig.controller.barState.count == "1")
  rig.wait([first: 5, second: 1])
  #expect(rig.controller.barState.count == "2")
  #expect(rig.menu.acknowledged.count == 0)
}

@MainActor
@Test func aNewSignatureIsNeverHiddenByAnOldOne() {
  let rig = AcknowledgeRig()
  rig.wait([first: 4])
  rig.controller.acknowledgeAllFindings()
  #expect(rig.controller.barState == BarState(count: nil, dot: nil))
  #expect(rig.menu.waiting == .message(MenuText.nothingWaiting))
  rig.wait([first: 4, second: 4])
  #expect(rig.controller.barState.count == "1")
}

@MainActor
@Test func aSignatureLosingReportsStaysQuietAndItsNextOneIsNews() {
  let rig = AcknowledgeRig()
  rig.wait([first: 9])
  rig.controller.acknowledge(signature: first)
  rig.wait([first: 6])
  #expect(rig.controller.barState.count == nil)
  rig.wait([first: 7])
  #expect(rig.controller.barState.count == "1")
}

@MainActor
@Test func aCountThatDropsIsNoNewCrashAndOneThatRisesAgainMayBe() {
  let rig = AcknowledgeRig()
  rig.wait([first: 4], newest: [first: 5])
  rig.controller.acknowledge(signature: first)
  // Reports deleted, the newest among them, then read again: nothing crashed.
  for (count, hour) in [(3, 5), (2, 3), (2, 3)] {
    rig.wait([first: count], newest: [first: hour])
    #expect(rig.controller.barState.count == nil)
  }
  // One more, none newer: a report put back cannot be told from another crash, so it shows.
  rig.wait([first: 3], newest: [first: 3])
  #expect(rig.controller.barState.count == "1")
  rig.controller.acknowledge(signature: first)
  // What was newest is gone, so a report after what is left is news.
  rig.wait([first: 3], newest: [first: 4])
  #expect(rig.controller.barState.count == "1")
}

@MainActor
@Test func anotherCrashNoNewerThanTheNewestSeenShows() {
  // An older report copied in later, one with no readable time, or any beside one dated in
  // the future: the newest time stays as it was, and only the count tells.
  let rig = AcknowledgeRig()
  rig.wait([first: 1, second: 1], newest: [first: 5, second: 5])
  rig.controller.acknowledgeAllFindings()
  rig.restart()
  rig.wait([first: 2, second: 1], newest: [first: 5, second: 5])
  #expect(rig.controller.barState.count == "1")
  #expect(rig.menu.acknowledged.lines.map(\.signature) == [second])
}

@MainActor
@Test func aLeadThatGrewShows() {
  // The file cannot name everything, so the acknowledgment outlasts the time as a lead.
  let rig = AcknowledgeRig()
  rig.wait([first: 2], newest: [first: 5])
  rig.controller.acknowledge(signature: first)
  rig.wait([:], extra: 1)
  rig.wait([first: 3], newest: [first: 5], extra: 1)
  #expect(rig.controller.barState.count == "2")
  #expect(rig.menu.acknowledged.count == 0)
}

@MainActor
@Test func aNewCrashIsNeverHiddenByReportsDeletedBesideIt() {
  let rig = AcknowledgeRig()
  rig.wait([first: 4], newest: [first: 5])
  rig.controller.acknowledge(signature: first)
  rig.wait([first: 3], newest: [first: 6])
  #expect(rig.controller.barState.count == "1")
}

@MainActor
@Test func anUpdatedFileNeitherReturnsNorHidesWhatItsCountSettles() {
  // Acknowledged from a file that gave no times, then read from one that does.
  let rig = AcknowledgeRig()
  rig.wait([first: 4, second: 4])
  rig.controller.acknowledgeAllFindings()
  rig.wait([first: 4, second: 5], newest: [first: 5, second: 5])
  #expect(rig.controller.barState.count == "1")
  #expect(rig.menu.acknowledged.lines.map(\.signature) == [first])
  rig.wait([first: 5, second: 5], newest: [first: 6, second: 5])
  #expect(rig.controller.barState.count == "2")
}

@MainActor
@Test func aFindingWhoseTimeIsNoLongerGivenShows() {
  // Its count says nothing about the time it was seen at, so it shows rather than hides.
  let rig = AcknowledgeRig()
  rig.wait([first: 4], newest: [first: 5])
  rig.controller.acknowledge(signature: first)
  rig.wait([first: 4])
  #expect(rig.controller.barState.count == "1")
}

@MainActor
@Test(arguments: ["newest 1614920400.0", "newest soon, reports 4"])
func aFindingKeptInAFormNotKnownShows(cause: String) {
  // An app of another version may have kept it: one that cannot be compared hides nothing.
  let rig = AcknowledgeRig()
  rig.wait([first: 4], newest: [first: 5])
  var kept = Acknowledgments()
  kept.acknowledge(Problem(id: "signature/\(first)", cause: cause, light: .finding))
  rig.store.save(kept)
  rig.restart()
  #expect(rig.controller.barState.count == "1")
  #expect(rig.store.kept == kept)
}

@MainActor
@Test func aBurstIsAcknowledgedForGood() {
  let rig = AcknowledgeRig()
  rig.wait([first: 1], bursts: [burst])
  #expect(rig.menu.offersAcknowledgeAll)
  rig.controller.acknowledgeAllFindings()
  rig.wait([first: 1], bursts: [burst])
  #expect(rig.controller.barState.count == nil)
  rig.wait([first: 1], bursts: [burst, "bbbbbbbbbbbb"])
  #expect(rig.controller.barState.count == "1")
}

@MainActor
@Test func aFindingWithNoRowIsNeverLeftWithoutAButton() {
  // One finding with a row has its own button; one without needs Acknowledge all.
  let rig = AcknowledgeRig()
  rig.wait([first: 1])
  #expect(!rig.menu.offersAcknowledgeAll)
  rig.wait([:], bursts: [burst])
  #expect(rig.menu.offersAcknowledgeAll)
  rig.controller.acknowledgeAllFindings()
  #expect(!rig.menu.offersAcknowledgeAll)
}

@MainActor
@Test func undoBringsOneFindingBackAndUndoAllEveryOne() {
  let rig = AcknowledgeRig()
  rig.wait([first: 1, second: 1], bursts: [burst])
  rig.controller.acknowledgeAllFindings()
  #expect(rig.menu.acknowledged.count == 3)
  // The burst has no row of its own: the folded group counts it as on the page.
  #expect(rig.menu.acknowledged.cut == 1)
  rig.controller.undo(signature: first)
  #expect(rig.controller.barState.count == "1")
  rig.controller.undoAllFindings()
  #expect(rig.controller.barState.count == "3")
  #expect(rig.menu.acknowledged.count == 0)
}

@MainActor
@Test func whatTheFileOnlyCountsStaysCounted() {
  let rig = AcknowledgeRig()
  rig.wait([first: 1], extra: 2)
  rig.controller.acknowledgeAllFindings()
  #expect(rig.controller.barState.count == "2")
  guard case .rows(let shown, let cut) = rig.menu.waiting else {
    Issue.record("no rows")
    return
  }
  #expect(shown.isEmpty)
  #expect(cut == 2)
}

@MainActor
@Test func onlyAFileNamingEverythingForgetsWhatIsGone() {
  let rig = AcknowledgeRig()
  rig.wait([first: 1, second: 1], bursts: [burst])
  rig.controller.acknowledgeAllFindings()
  // One more waits than is named: the missing ones may be it.
  rig.wait([first: 1], extra: 1)
  #expect(rig.store.kept.stored.count == 3)
  rig.wait([first: 1])
  #expect(Array(rig.store.kept.stored.keys) == ["signature/\(first)"])
}

@MainActor
@Test func theHealthAndFindingsNeverForgetEachOther() {
  let rig = AcknowledgeRig()
  rig.wait([first: 1])
  rig.controller.acknowledgeAllFindings()
  rig.say(.crashkeep, [Said(text: "no space")])
  rig.controller.acknowledge(.crashkeep)
  rig.wait([first: 1])
  rig.say(.crashsieve, exit: 0)
  #expect(rig.controller.barState == BarState(count: nil, dot: nil))
}

@MainActor
@Test func aFileThatCannotBeReadHasNothingToAcknowledge() {
  let rig = AcknowledgeRig()
  rig.write(.missing)
  rig.controller.acknowledgeAllFindings()
  rig.controller.acknowledge(signature: first)
  #expect(rig.store.kept.stored.isEmpty)
  #expect(!rig.menu.offersAcknowledgeAll)
}

@MainActor
@Test func moreThanTheMenuListsIsAcknowledgedToo() {
  let rig = AcknowledgeRig()
  let many = Dictionary(uniqueKeysWithValues: (100..<130).map { ("000000000\($0)", 1) })
  rig.wait(many, listed: 10)
  #expect(rig.controller.barState.count == "30")
  // The button says how many it takes, the ones with no row too.
  #expect(rig.menu.offersAcknowledgeAll && rig.menu.acknowledgeable == 30)
  rig.controller.acknowledgeAllFindings()
  #expect(rig.controller.barState.count == nil)
  #expect(rig.menu.acknowledged.lines.count == 10)
  #expect(rig.menu.acknowledged.cut == 20)
}

// MARK: The file

/// The snapshot in `text`, or an error when it is refused.
private func snapshot(_ text: String) throws -> WaitingSnapshot {
  let read = WaitingFile.read(.data(Data(text.utf8)), now: Sample.now)
  guard case .ready(let snapshot) = read else {
    throw CocoaError(.fileReadCorruptFile)
  }
  return snapshot
}

@Test func anOlderFileNamesOnlyTheRowsItLists() throws {
  let text = Sample.waitingText(total: "3", rows: [Sample.row(signature: first)])
  let read = try snapshot(text)
  #expect(read.reports == [first: 4])
  #expect(read.bursts.isEmpty)
}

@Test(arguments: ["3", "[1]", "{\"x\": \"y\"}", "null"])
func malformedNamesAreIgnored(value: String) throws {
  var text = Sample.waitingText(total: "3", rows: [Sample.row(signature: first)])
  text.removeLast()
  text += ", \"signatures\": \(value), \"bursts\": \(value), \"newest\": \(value)}"
  let read = try snapshot(text)
  #expect(read.reports == [first: 4])
  #expect(read.newest.isEmpty)
  #expect(read.bursts.isEmpty)
  #expect(read.waitingTotal == 3)
}

@Test func aNameThatIsNoSignatureIsDropped() throws {
  var text = Sample.waitingText(total: "3", rows: [])
  text.removeLast()
  text += ", \"signatures\": {\"../x\": 2, \"\(first)\": 0, \"\(second)\": 2,"
  text += " \"aaaaaaaaaaaa\": true},"
  text += " \"bursts\": [\"nope\", \"\(burst)\", \"\(burst)\"]}"
  let read = try snapshot(text)
  #expect(read.reports == [second: 2])
  #expect(read.bursts == [burst])
}
