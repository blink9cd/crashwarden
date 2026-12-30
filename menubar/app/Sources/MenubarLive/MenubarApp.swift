// The app: a menu-bar extra in the window style, and its label.
//
// Excluded from coverage as a real-host seam: SwiftUI and AppKit only.
import AppKit
import MenubarCore
import MenubarKitViews
import SwiftUI

/// The app delegate: handles incoming `crashwarden://alert` URLs, reopens the menu in a
/// standalone window when launched from Spotlight or Applications, and re-syncs
/// notification permission when the app activates.
@MainActor
public final class MenubarAppDelegate: NSObject, NSApplicationDelegate {
  /// The shared live state for the menu-bar extra and delegate callbacks.
  let state = AppState.live()
  private let menuWindow = StandaloneMenuWindowController()

  /// Show the tray menu in a standalone window on interactive launch, staying quiet when
  /// started by `launchd`.
  public func applicationDidFinishLaunching(_ notification: Notification) {
    menuWindow.showIfInteractiveLaunch { MenuView(state: state) }
  }

  /// Show the tray menu in a standalone window when reopened from Spotlight or Applications.
  public func applicationShouldHandleReopen(
    _ sender: NSApplication, hasVisibleWindows flag: Bool
  ) -> Bool {
    menuWindow.show { MenuView(state: state) }
    return true
  }

  /// Handle incoming custom URL scheme events (`crashwarden://alert`).
  public func application(_ application: NSApplication, open urls: [URL]) {
    if urls.contains(where: AlertURL.isAlert) {
      state.handleAlertURL()
    }
  }

  /// Re-check notification permission when the app becomes active (for example after a
  /// System Settings change).
  public func applicationDidBecomeActive(_ notification: Notification) {
    state.syncNotificationPermission()
  }

  /// Stop any running triage backend action before quitting.
  public func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
    guard state.triage.isRunning else { return .terminateNow }
    state.triage.stopRunning { sender.reply(toApplicationShouldTerminate: true) }
    return .terminateLater
  }
}

/// The crashwarden menu-bar app: one menu-bar extra, and no window.
public struct MenubarApp: App {
  @NSApplicationDelegateAdaptor(MenubarAppDelegate.self) private var delegate

  /// The app, its state made and started on first use.
  public init() {}

  /// One menu-bar extra in the window style, its label the glyph, the dot and the count,
  /// redrawn on each change.
  public var body: some Scene {
    MenuBarExtra {
      MenuView(state: delegate.state)
    } label: {
      MenuBarLabelView(state: delegate.state)
    }
    .menuBarExtraStyle(.window)
  }
}

/// Observes `AppState` so the menu-bar icon redraws on every revision change.
private struct MenuBarLabelView: View {
  @ObservedObject var state: AppState

  var body: some View {
    let bar = state.controller.barState
    // The kit's label sets the spoken words on the SwiftUI image too, which the menu bar
    // reads. The id reads `revision`, tying the label to every change the controller
    // reports.
    BarLabelImage(state: bar, template: BarLabel.template, spoken: BarLabel.spoken(for: bar))
      .id(state.revision)
  }
}
