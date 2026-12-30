import Foundation
import Testing

@testable import MenubarCore

/// What `data` reads as at `now`, the sample reading time by default.
private func read(_ data: Data, now: Date = Sample.now) -> WaitingRead {
  WaitingFile.read(.data(data), now: now)
}

/// The instant `text` names, for the expectations.
private func instant(_ text: String) -> Date {
  // Every caller passes a literal this test wrote, so the parse holds.
  try! Date(text, strategy: .iso8601)  // swiftlint:disable:this force_try
}

@Test func theLimitsAreTheWritersOwn() {
  #expect(WaitingFile.maxBytes == 64 * 1024)
  #expect(WaitingFile.staleAfter == 26 * 3600)
}

@Test func aGoodFileReadsAsItsSnapshot() {
  let row = WaitingRow(
    signature: "0123456789ab", process: "SampleApp", reports: 4, grewFrom: 2,
    last: instant("2021-03-05T04:00:00+00:00"))
  let expected = WaitingSnapshot(built: Sample.built, waitingTotal: 18, rows: [row])
  #expect(read(Sample.waiting()) == .ready(expected))
}

@Test func nullGrewFromAndLastReadAsAbsent() {
  let row = Sample.row(process: "sampletool", reports: "2", grewFrom: "null", last: "null")
  guard case .ready(let snapshot) = read(Sample.waiting(total: "2", rows: [row])) else {
    Issue.record("the file was refused")
    return
  }
  let expected = WaitingRow(
    signature: "0123456789ab", process: "sampletool", reports: 2, grewFrom: nil, last: nil)
  #expect(snapshot.rows == [expected])
  #expect(snapshot.waitingTotal == 2)
}

@Test func optionalSizeAndErrorReadAndValidate() {
  let row =
    "{\"signature\": \"0123456789ab\", \"process\": \"fz_target\", \"reports\": 1,"
    + " \"grew_from\": null, \"last\": null, \"size\": \"Large\","
    + " \"severity\": \"Critical\", \"party\": \"first-party-apple\","
    + " \"party_label\": \"1st-party (Apple)\","
    + " \"error\": \"heap-buffer-overflow\"}"
  guard case .ready(let snapshot) = read(Sample.waiting(total: "1", rows: [row])) else {
    Issue.record("the file was refused")
    return
  }
  #expect(snapshot.rows.first?.size == "Large")
  #expect(snapshot.rows.first?.severity == "Critical")
  #expect(snapshot.rows.first?.party == "first-party-apple")
  #expect(snapshot.rows.first?.partyLabel == "1st-party (Apple)")
  #expect(snapshot.rows.first?.error == "heap-buffer-overflow")

  let nullOpt =
    "{\"signature\": \"0123456789ab\", \"process\": \"fz_target\", \"reports\": 1,"
    + " \"grew_from\": null, \"last\": null, \"size\": null, \"severity\": null,"
    + " \"party\": null, \"party_label\": null, \"error\": null}"
  guard case .ready(let nullSnap) = read(Sample.waiting(total: "1", rows: [nullOpt])) else {
    Issue.record("the file with null optionals was refused")
    return
  }
  #expect(nullSnap.rows.first?.size == nil)
  #expect(nullSnap.rows.first?.severity == nil)
  #expect(nullSnap.rows.first?.party == nil)
  #expect(nullSnap.rows.first?.partyLabel == nil)
  #expect(nullSnap.rows.first?.error == nil)

  let badSize =
    "{\"signature\": \"0123456789ab\", \"process\": \"fz_target\", \"reports\": 1,"
    + " \"grew_from\": null, \"last\": null, \"size\": 7}"
  #expect(
    read(Sample.waiting(total: "1", rows: [badSize]))
      == .unjudged("waiting.json has no usable waiting[0].size"))

  let badSeverity =
    "{\"signature\": \"0123456789ab\", \"process\": \"fz_target\", \"reports\": 1,"
    + " \"grew_from\": null, \"last\": null, \"severity\": 7}"
  #expect(
    read(Sample.waiting(total: "1", rows: [badSeverity]))
      == .unjudged("waiting.json has no usable waiting[0].severity"))
}

@Test func instantsWithFractionsAndOtherOffsetsRead() throws {
  let data = Sample.waiting(
    rows: [Sample.row(last: "\"2021-03-05T04:00:00.250-05:00\"")],
    built: "\"2021-03-06T07:08:00.123456+00:00\"")
  guard case .ready(let snapshot) = read(data) else {
    Issue.record("the file was refused")
    return
  }
  #expect(abs(snapshot.built.timeIntervalSince(Sample.built) - 0.123456) < 0.001)
  let last = try #require(snapshot.rows.first?.last)
  #expect(abs(last.timeIntervalSince(instant("2021-03-05T09:00:00Z")) - 0.25) < 0.001)
}

@Test func aMissingFileCannotBeJudged() {
  #expect(WaitingFile.read(.missing, now: Sample.now) == .missing)
  #expect(WaitingRead.missing.reason == "waiting.json is missing")
}

@Test func aFileOverTheCapCannotBeJudged() {
  #expect(WaitingFile.read(.tooLarge, now: Sample.now) == .unjudged("waiting.json is over 64 KiB"))
  // A reader that handed over more than the cap is held to it all the same.
  var data = Sample.waiting()
  data.append(Data(repeating: 0x20, count: WaitingFile.maxBytes))
  #expect(read(data) == .unjudged("waiting.json is over 64 KiB"))
}

@Test func anUnreadableFileCannotBeJudged() {
  #expect(
    WaitingFile.read(.failed("permission denied"), now: Sample.now)
      == .unjudged("waiting.json could not be read: permission denied"))
}

@Test(arguments: ["", "not json", "[1, 2]", "\"text\"", "{\"format\": 1"])
func anythingButAJSONObjectCannotBeJudged(text: String) {
  #expect(read(Data(text.utf8)) == .unjudged("waiting.json is not a JSON object"))
}

@Test(arguments: ["0", "2", "-1"])
func anotherFormatCannotBeJudged(format: String) {
  #expect(
    read(Sample.waiting(format: format)) == .unjudged("waiting.json has format \(format), not 1"))
}

/// The sample document listing `rows`, as text.
private func rowsText(_ rows: [String]) -> String {
  Sample.waitingText(rows: rows)
}

/// Each damaged document, with the key its refusal names.
private let mistyped: [(String, String)] = [
  ("{\"built\": \"2021-03-06T07:08:00+00:00\", \"groups\": {}, \"waiting\": []}", "format"),
  (Sample.waitingText(format: "\"1\""), "format"),
  (Sample.waitingText(format: "true"), "format"),
  (Sample.waitingText(format: "1.5"), "format"),
  (Sample.waitingText(built: "7"), "built"),
  (Sample.waitingText(built: "\"yesterday\""), "built"),
  (Sample.waitingText(built: "\"2021-03-06T07:08:00\""), "built"),
  ("{\"format\": 1, \"built\": \"2021-03-06T07:08:00+00:00\", \"waiting\": []}", "groups"),
  (
    "{\"format\": 1, \"built\": \"2021-03-06T07:08:00+00:00\", \"groups\": [],"
      + " \"waiting\": []}", "groups"
  ),
  (
    "{\"format\": 1, \"built\": \"2021-03-06T07:08:00+00:00\", \"groups\": {},"
      + " \"waiting\": []}", "groups.waiting"
  ),
  (Sample.waitingText(total: "-1"), "groups.waiting"),
  (Sample.waitingText(total: "false"), "groups.waiting"),
  // None waiting beside a listed row: the file contradicts itself.
  (Sample.waitingText(total: "0"), "groups.waiting"),
  (
    "{\"format\": 1, \"built\": \"2021-03-06T07:08:00+00:00\", \"groups\": {\"waiting\": 0}}",
    "waiting"
  ),
  (rowsText(["3"]), "waiting[0]"),
  (rowsText([Sample.row(), "{}"]), "waiting[1].signature"),
  (
    rowsText([Sample.row().replacingOccurrences(of: "\"SampleApp\"", with: "null")]),
    "waiting[0].process"
  ),
  (rowsText([Sample.row(reports: "\"4\"")]), "waiting[0].reports"),
  (rowsText([Sample.row(reports: "true")]), "waiting[0].reports"),
  (rowsText([Sample.row(grewFrom: "\"2\"")]), "waiting[0].grew_from"),
  (rowsText([Sample.row(last: "5")]), "waiting[0].last"),
  (rowsText([Sample.row(last: "\"soon\"")]), "waiting[0].last"),
  (
    rowsText([Sample.row().replacingOccurrences(of: ", \"grew_from\": 2", with: "")]),
    "waiting[0].grew_from"
  ),
  (
    rowsText([
      Sample.row().replacingOccurrences(of: ", \"last\": \"2021-03-05T04:00:00+00:00\"", with: "")
    ]), "waiting[0].last"
  ),
]

@Test(arguments: mistyped)
func aMissingOrMistypedKeyCannotBeJudged(text: String, key: String) {
  #expect(read(Data(text.utf8)) == .unjudged("waiting.json has no usable \(key)"))
}

@Test func aFileTwentySixHoursOldIsStillRead() {
  let now = Sample.built.addingTimeInterval(WaitingFile.staleAfter)
  guard case .ready = read(Sample.waiting(), now: now) else {
    Issue.record("a file at the bound was refused")
    return
  }
}

@Test func aFileOlderThanThatIsStale() {
  let now = Sample.built.addingTimeInterval(WaitingFile.staleAfter + 1)
  #expect(read(Sample.waiting(), now: now) == .stale(built: Sample.built))
  #expect(WaitingRead.stale(built: Sample.built).reason == "waiting.json is more than 26 hours old")
}

@Test func aStaleFileWithAnotherProblemIsRefusedForThatProblem() {
  // Stale is told apart only for a file that fails for nothing else, since that is the
  // only kind of file a switched-off alert agent excuses.
  let now = Sample.built.addingTimeInterval(WaitingFile.staleAfter + 1)
  #expect(
    read(Data(Sample.waitingText(total: "-1").utf8), now: now)
      == .unjudged("waiting.json has no usable groups.waiting"))
}

@Test func onlyAnUnjudgedReadHasAReason() {
  #expect(WaitingRead.unjudged("invented").reason == "invented")
  #expect(read(Sample.waiting()).reason == nil)
}

@Test func aFileBuiltUpToFiveMinutesAheadIsRead() {
  let now = Sample.built.addingTimeInterval(-WaitingFile.futureSlack)
  #expect(WaitingFile.futureSlack == 300)
  guard case .ready = read(Sample.waiting(), now: now) else {
    Issue.record("a file at the bound was refused")
    return
  }
}

@Test func aFileBuiltFurtherAheadCannotBeJudged() {
  let now = Sample.built.addingTimeInterval(-WaitingFile.futureSlack - 1)
  #expect(read(Sample.waiting(), now: now) == .unjudged("waiting.json was built in the future"))
}

@Test func rowsWithABadSignatureOrNoReportsAreDropped() {
  let rows = [
    Sample.row(signature: "0123456789AB"),
    Sample.row(signature: "0123456789a"),
    Sample.row(signature: "0123456789abc"),
    Sample.row(signature: "0123456789ag"),
    Sample.row(signature: "0123456789a\\n"),
    Sample.row(signature: "fedcba987654", reports: "0"),
    Sample.row(signature: "fedcba987654", reports: "-3"),
    Sample.row(signature: "fedcba987654", process: "sampletool", reports: "1"),
  ]
  guard case .ready(let snapshot) = read(Sample.waiting(rows: rows)) else {
    Issue.record("the file was refused")
    return
  }
  #expect(snapshot.rows.map(\.signature) == ["fedcba987654"])
  #expect(snapshot.rows.map(\.process) == ["sampletool"])
  // The group's own count stands: dropping a row never changes what crashsieve counted.
  #expect(snapshot.waitingTotal == 18)
}

@Test func aRepeatedSignatureKeepsItsFirstRow() {
  let rows = [
    Sample.row(process: "first"), Sample.row(signature: "fedcba987654"),
    Sample.row(process: "second"),
  ]
  guard case .ready(let snapshot) = read(Sample.waiting(total: "3", rows: rows)) else {
    Issue.record("the file was refused")
    return
  }
  #expect(snapshot.rows.map(\.signature) == ["0123456789ab", "fedcba987654"])
  #expect(snapshot.rows.map(\.process) == ["first", "SampleApp"])
}

@Test func aTotalBelowTheListedRowsCannotBeJudged() {
  let rows = [Sample.row(), Sample.row(signature: "fedcba987654")]
  #expect(
    read(Sample.waiting(total: "1", rows: rows))
      == .unjudged("waiting.json has no usable groups.waiting"))
  // A total equal to the rows is consistent: every waiting signature is listed.
  guard case .ready(let snapshot) = read(Sample.waiting(total: "2", rows: rows)) else {
    Issue.record("the file was refused")
    return
  }
  #expect(snapshot.rows.count == 2)
}

@Test func aProcessIsShownSpelledAndCapped() {
  let long = String(repeating: "p", count: 300)
  let rows = [
    Sample.row(process: #"sample\u0007\u202eexe"#),
    Sample.row(signature: "fedcba987654", process: long),
  ]
  guard case .ready(let snapshot) = read(Sample.waiting(rows: rows)) else {
    Issue.record("the file was refused")
    return
  }
  #expect(snapshot.rows.first?.process == #"sample\u0007\u202eexe"#)
  #expect(
    snapshot.rows.last?.process == String(long.prefix(Display.cap - 1)) + Display.truncated)
}

/// Any bytes, noise or a damaged file, give a snapshot or a refusal, never a crash, and
/// every process in a snapshot is as the display step leaves it.
@Test func anyBytesGiveASnapshotOrARefusal() {
  var generator = SeededGenerator(seed: 0x0123_4567_89AB)
  let hostile = Sample.row(
    signature: "fedcba987654", process: #"\u0007\u202e"# + String(repeating: "x", count: 300))
  let valid = Sample.waiting(rows: [
    Sample.row(), Sample.row(signature: "abcdef012345", grewFrom: "null", last: "null"),
    hostile,
  ])
  var ready = 0
  for round in 0..<2000 {
    let input =
      round.isMultiple(of: 2)
      ? generator.bytes(Int.random(in: 0...256, using: &generator))
      : generator.mutate(valid, flips: Int.random(in: 1...4, using: &generator))
    if case .ready(let snapshot) = read(input) {
      ready += 1
      #expect(snapshot.rows.allSatisfy { isDisplaySafe($0.process) })
    }
  }
  #expect(ready > 0)
  #expect(ready < 2000)
}

/// crashsieve's own golden `waiting.json`, read as the app reads it: the cross-language
/// contract between the writer and this reader, pinned on both sides.
@Test func crashsievesGoldenWaitingListReads() throws {
  var url = URL(fileURLWithPath: #filePath)
  // Five folders up is crashwarden's: past this file, MenubarCoreTests, Tests, app, and
  // menubar.
  for _ in 0..<5 { url = url.deletingLastPathComponent() }
  let golden = url.appendingPathComponent("crashsieve/samples/page/expected/waiting.json")
  let data = try Data(contentsOf: golden)
  let built = instant("2021-03-06T07:08:00+00:00")
  guard case .ready(let snapshot) = read(data, now: built.addingTimeInterval(60)) else {
    Issue.record("crashsieve's golden waiting list was refused")
    return
  }
  #expect(snapshot.built == built)
  #expect(snapshot.waitingTotal == 7)
  #expect(snapshot.rows.count == 6)
  // The writer already showed each process, so the reader's step leaves it as it is.
  let top = try JSONSerialization.jsonObject(with: data) as? [String: Any]
  let listed = top?["waiting"] as? [[String: Any]] ?? []
  #expect(snapshot.rows.map(\.process) == listed.compactMap { $0["process"] as? String })
}
