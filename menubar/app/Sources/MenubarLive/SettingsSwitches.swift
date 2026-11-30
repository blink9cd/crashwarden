// The Settings section's state, observed by the views that draw it.
//
// Excluded from coverage as a real-host seam: it only turns each change MenubarCore's
// `SettingsSwitchState` reports into SwiftUI's change signal, so a pending or failed row
// redraws while the menu stays open. The state itself is MenubarCore's, tested there.
import Combine
import Foundation
import MenubarCore

/// MenubarCore's `SettingsSwitchState`, observable.
@MainActor
final class SettingsSwitches: ObservableObject {
  /// The state every switch row and the section's row are drawn from.
  let state: SettingsSwitchState

  /// `state`, publishing each change it reports.
  init(state: SettingsSwitchState) {
    self.state = state
    state.onChange = { [weak self] in self?.objectWillChange.send() }
  }
}
