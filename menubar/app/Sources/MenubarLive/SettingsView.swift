// The Settings section, drawn under its row while open: the agent switches, then the device
// switches, each a standard macOS sliding switch.
//
// Excluded from coverage as a real-host seam: it only draws MenubarCore's `SettingsSection`
// and hands each click to MenubarCore's `SettingsSwitchState`, tested there. A switch row
// keeps the menu open, so its pending state shows where it was clicked, and a failed
// command's line shows in orange under its switch, as the Check action's does under its row.
import MenubarCore
import SwiftUI

/// The two headed groups of switches; the device group only when there is a device.
struct SettingsView: View {
  let section: SettingsSection
  /// Observed, so a row's pending state and failure line redraw as they change, even when
  /// the section itself has not.
  @ObservedObject var switches: SettingsSwitches

  var body: some View {
    VStack(alignment: .leading, spacing: 2) {
      group(header: MenuText.agentsHeader, rows: section.agents)
      if !section.devices.isEmpty {
        group(header: MenuText.devicesHeader, rows: section.devices)
      }
    }
    .padding(.leading, 10).padding(.vertical, 2)
  }

  /// One group: its heading, then a switch per row.
  @ViewBuilder
  private func group(header: String, rows: [SwitchRow]) -> some View {
    SectionHeader(text: header)
    ForEach(rows, id: \.id) { row in
      SwitchItem(
        row: row, pending: switches.state.isPending(row.id),
        failure: switches.state.failure(row.id)
      ) { switches.state.toggle(row) }
    }
  }
}

/// One switch: a standard macOS sliding switch at the row's trailing end, its title as the
/// switch's label. Disabled while its command runs; the line a failed command left is drawn
/// under it in orange, in the Check action's failure line's font and padding.
private struct SwitchItem: View {
  let row: SwitchRow
  let pending: Bool
  let failure: String?
  let action: () -> Void

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      // The switch shows what the tool last said, never the click: flipping it runs the
      // command, and the row turns over only once the tool's next answer says so.
      Toggle(isOn: Binding(get: { row.isOn }, set: { _ in action() })) {
        Text(verbatim: row.title).lineLimit(1)
          // The label takes the row's spare width, so the switch sits at the trailing end.
          .frame(maxWidth: .infinity, alignment: .leading)
      }
      .toggleStyle(.switch)
      .controlSize(.mini)
      .padding(.horizontal, 10).padding(.vertical, 3)
      .disabled(pending)
      if let failure {
        Text(verbatim: failure).font(.callout).foregroundStyle(.orange)
          .padding(.horizontal, 10).padding(.vertical, 2)
      }
    }
  }
}
