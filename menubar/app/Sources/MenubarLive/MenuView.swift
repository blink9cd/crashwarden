// The menu-bar window: the title, the waiting signatures, the status times, the health
// rows, and the actions, with the Settings section under its row while open. It is drawn
// in the kit's frame (`MenuStack`, `MenuSection`, `MenuGroup`), which owns every gap, and
// the kit's rows, so it matches the other kit trays.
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
        WaitingRows(section: model.waiting, page: model.page)
      }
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
        ForEach(model.health, id: \.name) { row in
          // The kit's tooltip is the problem when there is one, else the detail; the core
          // names a `HealthRow` too, so the kit's view is named by its module.
          MenubarKitViews.HealthRow(
            light: row.light.kitLight, name: row.name, detail: row.detail,
            detailAlignment: .trailing, help: row.problem)
        }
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

/// The FINDINGS section's rows: the newest waiting rows and the note counting the rest only
/// the page shows. A message in their place is the section's empty line, which the kit's
/// `MenuSection` draws, so this draws nothing for it.
private struct WaitingRows: View {
  let section: WaitingSection
  /// The crash report page a row and the note open, when configured.
  let page: String?

  var body: some View {
    if case .rows(let lines, let cut) = section {
      ForEach(lines, id: \.signature) { line in
        OpensPage(path: page) { WaitingRow(line: line) }
      }
      if cut > 0 { MoreOnPage(count: cut, path: page) }
    }
  }
}

/// A waiting signature, drawn as the other trays draw a finding: the kit's health row lit
/// blue, the process in the name column and the report count as its detail, then the grown
/// mark in orange at the row's end.
private struct WaitingRow: View {
  let line: WaitingLine

  /// A waiting signature is a finding, so its dot is the finding light.
  var body: some View {
    HStack(spacing: 0) {
      MenubarKitViews.HealthRow(
        light: WaitingLine.light, name: line.process, detail: line.reports,
        detailAlignment: .trailing, help: nil)
      if line.grew {
        Text(verbatim: MenuText.grew).font(.caption).foregroundStyle(.orange)
          .padding(.trailing, 10)
      }
    }
  }
}
