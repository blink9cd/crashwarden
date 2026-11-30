import Foundation
import Testing

@testable import MenubarCore

// The hand-check samples in the menu-bar folder's `samples/`, read by the app's own
// parsers, so a sample the app would refuse cannot ship as one that shows a state.

/// The menu-bar folder's `samples/`, four folders above this test file.
private let samples: URL = {
  var url = URL(fileURLWithPath: #filePath)
  for _ in 0..<4 { url = url.deletingLastPathComponent() }
  return url.appendingPathComponent("samples")
}()

/// The bytes of the sample `name`.
private func sample(_ name: String) throws -> Data {
  try Data(contentsOf: samples.appendingPathComponent(name))
}

/// When every waiting sample was built.
private let built = ISO8601DateFormatter().date(from: "2026-11-23T09:00:00Z")!

@Test func theSettingsSampleIsWhatTheAppAccepts() throws {
  let settings = try MenubarSettings.parse(sample("settings.json")).get()
  // Every key install writes on a Mac with devicepull set up is shown.
  #expect(settings.tools[.devicepull] != nil)
  #expect(settings.menubar != nil)
}

/// Each format-1 sample reads, within a day of its build time, as the state its row in
/// the samples README names, and goes stale past `staleAfter`, failing for nothing else.
@Test(arguments: [
  ("waiting-none.json", 0), ("waiting-some.json", 2), ("waiting-overflow.json", 120),
])
func eachWaitingSampleShowsItsCount(name: String, count: Int) throws {
  let data = try sample(name)
  guard case .ready(let snapshot) = WaitingFile.read(.data(data), now: built + 3600) else {
    Issue.record("\(name) does not read")
    return
  }
  #expect(snapshot.waitingTotal == count)
  let later = built + WaitingFile.staleAfter + 3600
  #expect(WaitingFile.read(.data(data), now: later) == .stale(built: built))
}

@Test func theUnjudgedSampleIsAFormatTheAppDoesNotRead() throws {
  let read = WaitingFile.read(.data(try sample("waiting-unjudged.json")), now: built + 3600)
  guard case .unjudged = read else {
    Issue.record("waiting-unjudged.json reads as \(read)")
    return
  }
}
