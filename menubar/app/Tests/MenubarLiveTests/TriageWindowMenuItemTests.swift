import AppKit
import Foundation
import PageAppCore
import Testing
import WebKit

@testable import MenubarLive

// What the triage window tells its page when the menu opens it: a real web view over a page
// of the test's own, in a temporary folder. The window is never put on screen, the Dock is
// never touched, and the bundled app is never read.

/// The test page: its script is a file of its own, since the policy every response carries
/// admits no inline script.
private let pageText = """
  <!doctype html><html><head><meta charset="utf-8"><title>loading</title></head><body>
  <script type="module" src="page.js"></script></body></html>
  """

/// Keeps every event the host sends, in order, in the title, where the test reads it.
private let pageScript = """
  const got = [];
  window.pageApp = { receive(text) {
    got.push(JSON.parse(text)); document.title = JSON.stringify(got); } };
  """

/// The least settings a triage app loads with.
private let settingsText = #"""
  {"name": "example-triage", "display_name": "Example Triage", "python": "/bin/sh",
   "actions": {"echo": {"command": ["{python}", "{request}"],
                        "timeout_seconds": 30, "cancelable": true}}}
  """#

/// A folder holding the test page, removed when the test ends, and a controller over it.
@MainActor
private final class Rig {
  let folder: URL
  /// How often the controller asked to show its window.
  private(set) var shown = 0
  private(set) var controller: TriageWindowController!

  init() throws {
    folder = FileManager.default.temporaryDirectory
      .appendingPathComponent("menubar-triage-\(UUID().uuidString)", isDirectory: true)
    let web = folder.appendingPathComponent("web", isDirectory: true)
    try FileManager.default.createDirectory(at: web, withIntermediateDirectories: true)
    try Data(pageText.utf8).write(to: web.appendingPathComponent("index.html"))
    try Data(pageScript.utf8).write(to: web.appendingPathComponent("page.js"))
    let app = BundledApp(
      settings: try JSONDecoder().decode(AppSettings.self, from: Data(settingsText.utf8)),
      webRoot: web, requestFolder: folder.appendingPathComponent("requests", isDirectory: true))
    controller = TriageWindowController(
      setDockPolicy: { _ in }, loadApp: { app }, present: { [weak self] _ in self?.shown += 1 })
  }

  /// Close the window and remove the folder.
  func discard() {
    controller.page?.window.close()
    try? FileManager.default.removeItem(at: folder)
  }

  /// The events the page has received, read from its title; none while it has none.
  private var events: [[String: String]] {
    let title = (controller.page?.window.contentView as? WKWebView)?.title ?? ""
    return (try? JSONDecoder().decode([[String: String]].self, from: Data(title.utf8))) ?? []
  }

  /// The items of the menu events received once the last of them is `last`, or whatever has
  /// arrived when that takes over 30 seconds. Events arrive in the order they were sent.
  func menuItems(endingWith last: String) async throws -> [String?] {
    let deadline = ContinuousClock.now + .seconds(30)
    while events.last?["item"] != last, ContinuousClock.now < deadline {
      try await Task.sleep(for: .milliseconds(20))
    }
    #expect(events.allSatisfy { $0["event"] == "menu" && $0.count == 2 })
    return events.map { $0["item"] }
  }
}

@MainActor
@Test(.timeLimit(.minutes(2)))
func addDeviceReachesAPageStillLoadingAndIsSentOnce() async throws {
  let rig = try Rig()
  defer { rig.discard() }
  // The first opening: the page has not begun to load when the event is sent.
  rig.controller.open(fallbackPage: nil, menuItem: TriageWindowController.addDeviceItem)
  #expect(try await rig.menuItems(endingWith: "add-device") == ["add-device"])
  // Opened again from the triage action, after a close: nothing is sent, so the marker sent
  // next arrives straight after the first event.
  rig.controller.page?.window.close()
  rig.controller.open(fallbackPage: nil)
  rig.controller.open(fallbackPage: nil, menuItem: "marker")
  #expect(try await rig.menuItems(endingWith: "marker") == ["add-device", "marker"])
  // Chosen again with the page loaded, it is sent again.
  rig.controller.open(fallbackPage: nil, menuItem: TriageWindowController.addDeviceItem)
  #expect(
    try await rig.menuItems(endingWith: "add-device") == ["add-device", "marker", "add-device"])
  #expect(rig.shown == 4)
}
