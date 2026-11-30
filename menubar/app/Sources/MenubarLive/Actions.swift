// What the menu's items do.
//
// Excluded from coverage as a real-host seam: it only hands a file to NSWorkspace, a
// check to the app's state, or the app to termination. The check's launchctl chain and its
// failure line are MenubarCore's `CheckNow` and `CheckCommands`, tested there.
import AppKit
import Foundation
import MenubarCore

/// The menu's actions. Each item closes the menu before calling one of these.
@MainActor
enum MenuActions {
  /// Open the sweep page at `pageFile` in the default browser. A waiting row opens the
  /// same page, which lists every waiting signature.
  static func openSweepPage(_ pageFile: String) {
    NSWorkspace.shared.open(URL(fileURLWithPath: pageFile))
  }

  /// Check for new crashes: pull the devices through devicepull's agent, then start
  /// crashsieve's alert agent, each through launchd under this user's session, keeping a
  /// failure line in the menu until it has been seen. The chain is MenubarCore's
  /// `CheckNow`.
  static func check(_ state: AppState) {
    state.checkNow()
  }

  /// Quit; the launch agent leaves it quit until the next login.
  static func quit() {
    NSApp.terminate(nil)
  }
}
