// The HEALTH section's device snoozes, drawn under devicepull's row: one disclosure row
// per device devicepull offers a snooze for, its standing as trailing words, expanding in
// place to Snooze 1 week, 2 weeks, 1 month and, when snoozed, Unsnooze.
//
// Excluded from coverage as a real-host seam: it only draws MenubarCore's `SnoozeRow`s and
// hands each click to MenubarCore's `SnoozeState`, tested there. Every row keeps the menu
// open, so a pending row and a failed command's line show where they were clicked.
import Combine
import MenubarCore
import MenubarKitViews
import SwiftUI

/// MenubarCore's `SnoozeState`, observable.
@MainActor
final class SnoozeSwitches: ObservableObject {
  /// The state every snooze row is drawn from.
  let state: SnoozeState

  /// `state`, publishing each change it reports.
  init(state: SnoozeState) {
    self.state = state
    state.onChange = { [weak self] in self?.objectWillChange.send() }
  }
}

/// The snooze rows, each expanding to its items while open.
struct SnoozeRows: View {
  let rows: [MenubarCore.SnoozeRow]
  /// Observed, so a row's open, pending and failed states redraw as they change.
  @ObservedObject var snoozes: SnoozeSwitches

  var body: some View {
    CappedRows(rows, id: \.id) { row in
      MenuItem(
        title: row.title, symbol: "moon.zzz", trailingText: row.detail,
        disclosure: snoozes.state.isOpen(row.id), closes: false
      ) { snoozes.state.toggleOpen(row.id) }
      if snoozes.state.isOpen(row.id) {
        ForEach(row.actions, id: \.self) { action in
          MenuItem(
            title: action.title, symbol: nil, closes: false,
            enabled: snoozes.state.canSnooze && !snoozes.state.isPending(row.id)
          ) { snoozes.state.perform(action, on: row.id) }
        }
        if let failure = snoozes.state.failure(row.id) { NoteLine(text: failure) }
      }
    }
  }
}
