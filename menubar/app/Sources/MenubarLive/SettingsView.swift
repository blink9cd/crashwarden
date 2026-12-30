// The Settings section, drawn under its row while open: the agent switches, the device
// switches, and Crashwarden's own Start at login switch, each group under the kit's heading
// with its dividing line, in the kit's Settings stack, as the other trays draw theirs.
//
// Excluded from coverage as a real-host seam: it only draws MenubarCore's `SettingsSection`
// and hands each click to MenubarCore's `SettingsSwitchState`, tested there. A switch row
// keeps the menu open, so its pending state shows where it was clicked, and a failed
// command's line shows under its switch in the kit's note line, as the Check action's does.
import MenubarCore
import MenubarKitViews
import SwiftUI

/// The headed groups of switches: AGENTS, DEVICES, and CRASHWARDEN (Start at login), each
/// left out when it has none. Without settings every switch draws disabled.
struct SettingsView: View {
  let section: SettingsSection
  /// Observed, so a row's pending state and failure line redraw as they change, even when
  /// the section itself has not.
  @ObservedObject var switches: SettingsSwitches

  var body: some View {
    SettingsStack {
      if !section.agents.isEmpty {
        group(header: MenuText.agentsHeader, rows: section.agents)
      }
      if !section.devices.isEmpty {
        group(header: MenuText.devicesHeader, rows: section.devices)
      }
      if let login = section.login {
        group(header: MenuText.crashwardenHeader, rows: [login])
      }
    }
  }

  /// One group: its heading, then a switch per row, each with the line a failed command
  /// left under it. Both modules name a `SwitchRow` (the core's row, the kit's view), so
  /// each is named by its module.
  @ViewBuilder
  private func group(header: String, rows: [MenubarCore.SwitchRow]) -> some View {
    SectionHeader(header)
    ForEach(rows, id: \.id) { row in
      // The switch shows what the tool or launchd last said, never the click.
      MenubarKitViews.SwitchRow(
        name: row.title, isOn: row.isOn, pending: switches.state.isPending(row.id),
        failure: switches.state.failure(row.id)
      ) { switches.state.toggle(row) }
      .disabled(!switches.state.canSwitch)
      if let failure = switches.state.failure(row.id) { NoteLine(text: failure) }
    }
  }
}
