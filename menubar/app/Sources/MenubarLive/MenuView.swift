// The menu-bar window: the title, the waiting signatures, the status times, the health
// rows, and the actions, with the Settings section under its row while open.
//
// Excluded from coverage as a real-host seam: it only draws `MenuModel`, which MenubarCore
// works out and tests. Every word comes from `MenuText`, and every string from a tool or a
// report is drawn verbatim, so SwiftUI never reads Markdown in a process name.
import AppKit
import MenubarCore
import SwiftUI

/// The menu's content, fitted to its own height with its top edge kept.
struct MenuView: View {
  /// The menu's width, in points.
  static let width: CGFloat = 320

  @ObservedObject var state: AppState
  /// The menu's own window, which every item closes before it acts.
  @State private var window = MenuWindowRef()

  var body: some View {
    MenuContent(model: model, state: state, switches: state.switches)
      // Its own height whatever the window offers, so the measure below is the content's.
      .fixedSize(horizontal: false, vertical: true)
      .onGeometryChange(for: CGFloat.self) { proxy in
        proxy.size.height
      } action: { [window] height in
        window.fit(contentHeight: height)
      }
      .frame(width: Self.width, alignment: .top)
      .background(MenuWindowReader(ref: window))
      .environment(\.closeMenu, { [window] in window.close() })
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
    VStack(alignment: .leading, spacing: 6) {
      TitleRow(title: model.title, version: model.version)
      Divider()
      WaitingSectionView(
        header: model.waitingHeader, section: model.waiting, pageFile: state.controller.pageFile)
      if !model.status.isEmpty {
        Divider()
        StatusSectionView(header: model.statusHeader, lines: model.status)
      }
      if !model.health.isEmpty {
        Divider()
        HealthSection(header: model.healthHeader, rows: model.health)
      }
      Divider()
      ForEach(model.actions, id: \.self) { action in
        if action.dividerAbove { Divider() }
        if action == .settings {
          // A disclosure, not a submenu: the window-style menu holds none, so the row
          // expands its switches in place and keeps the menu open.
          MenuItem(
            title: action.title, symbol: action.symbol, disclosure: switches.state.sectionOpen,
            closes: false
          ) {
            perform(action)
          }
          if switches.state.sectionOpen {
            SettingsView(section: model.settings, switches: switches)
          }
        } else {
          MenuItem(title: action.title, symbol: action.symbol) { perform(action) }
            .disabled(model.disabledActions.contains(action))
        }
        if action == .check, let line = state.checkNotice.line {
          Text(verbatim: line).font(.callout).foregroundStyle(.orange)
            .padding(.horizontal, 10).padding(.vertical, 2)
        }
      }
    }
    // The window brings its own inset; this keeps no empty half row above the title or
    // below Quit.
    .padding(.horizontal, 6).padding(.vertical, 4)
  }

  /// Do what `action` names.
  private func perform(_ action: MenuAction) {
    switch action {
    case .openSweepPage:
      if let page = state.controller.pageFile { MenuActions.openSweepPage(page) }
    case .check:
      MenuActions.check(state)
    case .settings:
      switches.state.toggleSection()
    case .quit:
      MenuActions.quit()
    }
  }
}

/// The menu's first row: the app's name, and its version from the bundle in the secondary
/// color, so the menu says whose it is and which build is running.
private struct TitleRow: View {
  let title: String
  let version: String

  var body: some View {
    HStack {
      Text(verbatim: title).fontWeight(.semibold)
      Spacer()
      Text(verbatim: version).foregroundStyle(.secondary)
    }
    .padding(.horizontal, 10).padding(.vertical, 4)
  }
}

/// A section's heading, here and in the Settings section's groups.
struct SectionHeader: View {
  let text: String

  var body: some View {
    Text(verbatim: text).font(.caption2.bold()).foregroundStyle(.secondary)
      .padding(.horizontal, 10)
  }
}

/// The waiting heading, then the newest waiting rows and the count of the rest, or one line.
private struct WaitingSectionView: View {
  let header: String
  let section: WaitingSection
  /// The sweep page a row opens, when configured.
  let pageFile: String?

  var body: some View {
    VStack(alignment: .leading, spacing: 2) {
      SectionHeader(text: header)
      switch section {
      case .message(let text):
        Text(verbatim: text).foregroundStyle(.secondary)
          .padding(.horizontal, 10).padding(.vertical, 4)
      case .rows(let lines, let more):
        ForEach(lines, id: \.signature) { line in
          MenuItem(title: line.process, detail: line.reports, grew: line.grew) {
            if let pageFile { MenuActions.openSweepPage(pageFile) }
          }
        }
        if let more {
          Text(verbatim: more).foregroundStyle(.secondary).padding(.horizontal, 10)
        }
      }
    }
  }
}

/// The column a health row's dot and an action's icon share, each centered in it, so the
/// dots sit under the icons and the health names start where the action titles do.
private enum LeadingColumn {
  /// The column's width, in points: wide enough for the widest action symbol.
  static let width: CGFloat = 16
  /// The gap between the column and the row's text, in points.
  static let spacing: CGFloat = 8
}

/// The status heading and its rows: each label, and its value in the secondary color.
private struct StatusSectionView: View {
  let header: String
  let lines: [StatusLine]

  var body: some View {
    VStack(alignment: .leading, spacing: 4) {
      SectionHeader(text: header)
      ForEach(lines, id: \.label) { line in
        HStack {
          Text(verbatim: line.label)
          Spacer()
          Text(verbatim: line.value).foregroundStyle(.secondary).lineLimit(1)
        }
        .padding(.horizontal, 10)
      }
    }
    .padding(.vertical, 2)
  }
}

/// The health heading and one row per agent. A switched-off agent's row has a hollow gray
/// ring where the dot goes, and its name only; the ring alone says off, so the row is not
/// dimmed.
private struct HealthSection: View {
  let header: String
  let rows: [HealthLine]

  var body: some View {
    VStack(alignment: .leading, spacing: 4) {
      SectionHeader(text: header)
      ForEach(rows, id: \.name) { row in
        HStack(spacing: LeadingColumn.spacing) {
          LightDot(light: row.light).frame(width: LeadingColumn.width)
          Text(verbatim: row.name)
          Spacer()
          Text(verbatim: row.detail).foregroundStyle(.secondary).lineLimit(1)
        }
        .help(Text(verbatim: row.problem ?? row.detail))
        .padding(.horizontal, 10)
      }
    }
    .padding(.vertical, 2)
  }
}

/// A health row's dot, read aloud by its light's name: a filled dot, or for a switched-off
/// agent a hollow gray ring of the same size, so the names stay in line.
private struct LightDot: View {
  /// The dot's diameter, in points.
  static let diameter: CGFloat = 7
  /// The ring's stroke, in points.
  static let ringWidth: CGFloat = 1

  let light: Light

  var body: some View {
    shape.frame(width: Self.diameter, height: Self.diameter)
      .accessibilityElement()
      .accessibilityLabel(Text(verbatim: MenuText.lightName(light)))
  }

  /// The filled dot, or the ring for `.off`.
  @ViewBuilder private var shape: some View {
    if light == .off {
      Circle().strokeBorder(Color.gray, lineWidth: Self.ringWidth)
    } else {
      Circle().fill(color)
    }
  }

  /// Green, orange, or gray; the ring is drawn gray on its own.
  private var color: Color {
    switch light {
    case .good: .green
    case .attention: .orange
    case .unknown, .pending, .off: .gray
    }
  }
}

/// A clickable menu row, highlighted under the pointer like a menu item. It closes the
/// menu before it acts, as a menu does, unless it is a disclosure, which keeps it open.
private struct MenuItem: View {
  /// The share of its opacity a disabled row's icon keeps, dimmer than its title.
  static let disabledIconOpacity = 0.5

  let title: String
  /// The SF Symbol in the leading column, for an action row; nil for any other row.
  var symbol: String?
  var detail: String?
  var grew = false
  /// For a disclosure row, whether it is expanded; nil for any other row.
  var disclosure: Bool?
  /// Whether the row closes the menu before it acts.
  var closes = true
  let action: () -> Void

  @State private var pointerOver = false
  @Environment(\.closeMenu) private var closeMenu
  /// False under `.disabled`: a disabled row neither highlights nor reads as live.
  @Environment(\.isEnabled) private var isEnabled

  /// Whether to draw the highlight: only an enabled row answers the pointer.
  private var hovering: Bool { pointerOver && isEnabled }

  var body: some View {
    Button {
      if closes { closeMenu() }
      action()
    } label: {
      HStack(spacing: LeadingColumn.spacing) {
        if let symbol {
          // Decorative: VoiceOver reads the title alone.
          Image(systemName: symbol)
            .foregroundStyle(hovering ? Color.white : Color.secondary)
            .opacity(isEnabled ? 1 : Self.disabledIconOpacity)
            .frame(width: LeadingColumn.width)
            .accessibilityHidden(true)
        }
        HStack(spacing: 6) {
          Text(verbatim: title).lineLimit(1)
          Spacer()
          if let disclosure {
            Image(systemName: disclosure ? "chevron.down" : "chevron.right")
              .font(.caption)
              .foregroundStyle(hovering ? Color.white : Color.secondary)
          }
          if grew {
            Text(verbatim: MenuText.grew).font(.caption)
              .foregroundStyle(hovering ? Color.white : Color.orange)
          }
          if let detail {
            Text(verbatim: detail).foregroundStyle(hovering ? Color.white : Color.secondary)
          }
        }
      }
      .padding(.horizontal, 10).padding(.vertical, 4)
      .contentShape(Rectangle())
      .foregroundStyle(hovering ? Color.white : isEnabled ? Color.primary : Color.secondary)
      .background(
        RoundedRectangle(cornerRadius: 4).fill(hovering ? Color.accentColor : Color.clear))
    }
    .buttonStyle(.plain)
    .onHover { pointerOver = $0 }
  }
}
