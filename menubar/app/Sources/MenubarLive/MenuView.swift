// The menu-bar window: the title, the waiting signatures, the status times, the health
// rows with any device snoozes under them, and the actions, with the Settings section
// under its row while open. It is drawn in the kit's frame (`MenuStack`, `MenuSection`,
// `MenuGroup`), which owns every gap, and the kit's rows, so it matches the other kit
// trays.
//
// Excluded from coverage as a real-host seam: it only draws `MenuModel`, which MenubarCore
// works out and tests. Every word comes from `MenuText` but a status time's, which the
// kit's `StatusTime` writes, and the kit's shared words (`MenuWords`); every string from a
// tool or a report is drawn verbatim, so SwiftUI never reads Markdown in a process name.
import AppKit
import MenubarCore
import MenubarKitViews
import SwiftUI

/// The menu's content, fitted to its own height with its top edge kept.
struct MenuView: View {
  @ObservedObject var state: AppState

  var body: some View {
    MenuContent(model: model, state: state, switches: state.switches)
      // The kit's window fit at every tray's width: the content's own height, the top edge
      // kept, and `closeMenu` set to close this menu's own window.
      .menuBarWindow()
      .onAppear { state.menuOpened() }
      .onDisappear { state.menuClosed() }
  }

  /// What the menu shows now, its Check row disabled while a check runs.
  private var model: MenuModel {
    state.controller.menu(version: bundleVersion, checkRunning: state.check.isRunning)
  }

  /// The bundle's short version string, or nothing when the bundle has none.
  private var bundleVersion: String {
    Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""
  }
}

/// One drawing of the menu from `model`.
private struct MenuContent: View {
  let model: MenuModel
  let state: AppState
  /// Observed, so the Settings row redraws as its section opens and shuts.
  @ObservedObject var switches: SettingsSwitches

  var body: some View {
    MenuStack {
      TitleRow(title: model.title, version: model.version)
      // The waiting rows sit tighter than the others. With none, the kit draws the
      // section's message (`None`, or why the list cannot be read) under the heading.
      MenuSection(
        header: model.waitingHeader, rows: .tight, isEmpty: model.waiting.isEmpty,
        whenEmpty: model.waiting.whenEmpty
      ) {
        WaitingRows(
          section: model.waiting, page: model.page,
          onOpen: { state.openTriage(fallbackPage: model.page) },
          controller: state.controller)
        AcknowledgeAllItem(
          offered: model.offersAcknowledgeAll, count: model.acknowledgeable
        ) {
          state.controller.acknowledgeAllFindings()
        }
      }
      AcknowledgedRows(
        findings: model.acknowledged, page: model.page,
        onOpen: { state.openTriage(fallbackPage: model.page) },
        controller: state.controller)
      MenuSection(
        header: model.statusHeader, isEmpty: model.status.isEmpty,
        whenEmpty: MenuModel.statusWhenEmpty
      ) {
        // The core names a `StatusRow` too, so the kit's view is named by its module.
        ForEach(model.status, id: \.label) {
          MenubarKitViews.StatusRow(label: $0.label, value: $0.value)
        }
      }
      MenuSection(
        header: model.healthHeader, isEmpty: model.health.isEmpty,
        whenEmpty: MenuModel.healthWhenEmpty
      ) {
        CappedRows(
          model.health, id: \.name, light: \.light, quiet: \.isQuiet
        ) { row in
          HealthProblemRow(row: row, controller: state.controller, snoozes: state.snoozes)
        }
        // The device snoozes sit under the health rows, devicepull's last among them.
        SnoozeRows(rows: model.snoozes, snoozes: state.snoozes)
      }
      ForEach(model.actionGroups, id: \.self) { group in
        if group == [.quit] {
          QuitGroup(title: MenuText.quit)
        } else {
          MenuGroup {
            ForEach(group, id: \.self) { actionRow($0) }
          }
        }
      }
    }
  }

  /// One action's row, and what shows under it: the Settings section while open, and the
  /// line a failed check left.
  @ViewBuilder private func actionRow(_ action: MenuAction) -> some View {
    switch action {
    case .openTriage:
      MenuItem(title: action.title, symbol: action.symbol, shortcut: action.shortcut) {
        state.openTriage(fallbackPage: model.page)
      }
    case .openSweepPage:
      // Disabled with "no page yet" while none is configured, never hidden.
      PageAction(
        title: action.title, symbol: action.symbol, path: model.page, shortcut: action.shortcut)
    case .settings:
      // A disclosure, not a submenu: the window-style menu holds none, so the row expands
      // its switches in place and keeps the menu open.
      MenuItem(
        title: action.title, symbol: action.symbol, disclosure: switches.state.sectionOpen,
        closes: false, shortcut: action.shortcut
      ) { switches.state.toggleSection() }
      if switches.state.sectionOpen {
        SettingsView(section: model.settings, switches: switches)
      }
    case .addDevice:
      MenuItem(title: action.title, symbol: action.symbol, shortcut: action.shortcut) {
        state.openAddDevice(fallbackPage: model.page)
      }
    case .check:
      // Kept open while it runs, so "Checking…" and any failure line stay visible.
      MenuItem(
        title: action.title, symbol: action.symbol,
        trailingText: model.trailingText(for: action), closes: false,
        enabled: !model.disabledActions.contains(action), shortcut: action.shortcut
      ) { MenuActions.check(state) }
      if let line = state.checkNotice.line { NoteLine(text: line) }
    case .quit:
      MenuItem(title: action.title, symbol: action.symbol, shortcut: action.shortcut) {
        MenubarKitViews.MenuActions.quit()
      }
    }
  }
}
