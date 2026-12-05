// What the menu's items do. Opening the crash report page, from its action or a waiting
// row, and quitting are the kit's (`PageAction`, `OpensPage`, `QuitGroup`, `MenuActions.quit`).
//
// Excluded from coverage as a real-host seam: it only hands a check to the app's state.
// The check's launchctl chain and its failure line are MenubarCore's `CheckNow` and
// `CheckCommands`, tested there.
import Foundation
import MenubarCore

/// Crashwarden-specific menu actions.
@MainActor
enum MenuActions {
  /// Check for new crashes: pull the devices through devicepull's agent, then start
  /// crashsieve's alert agent, each through launchd under this user's session, keeping a
  /// failure line in the menu until it has been seen. The chain is MenubarCore's
  /// `CheckNow`.
  static func check(_ state: AppState) {
    state.checkNow()
  }
}
