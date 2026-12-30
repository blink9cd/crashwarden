// The menu's rows that can be a problem: the waiting signatures, the folded group of the
// acknowledged ones, and the health rows, each drawn by the kit's `ProblemRow`.
//
// Excluded from coverage as a real-host seam: it only draws MenubarCore's lines and hands each
// click to the tested `MenubarController` and `SnoozeState`.
import MenubarCore
import MenubarKitViews
import SwiftUI

/// The FINDINGS section's rows: the waiting rows, newest first, each opening triage on click
/// with Acknowledge beside it, and the note counting those only the page shows. A message in
/// their place is the section's empty line, which the kit's `MenuSection` draws, so this draws
/// nothing for it.
struct WaitingRows: View {
  let section: WaitingSection
  /// The crash report page the overflow note opens, when configured.
  let page: String?
  let onOpen: @MainActor () -> Void
  let controller: MenubarController

  var body: some View {
    if case .rows(let lines, let cut) = section {
      CappedRows(lines, id: \.signature) { line in
        ProblemRow(
          light: WaitingLine.light, name: line.process, detail: line.reports,
          time: line.grew ? MenuText.grew : nil, onOpen: onOpen,
          control: .acknowledge { controller.acknowledge(signature: line.signature) })
      }
      if cut > 0 { MoreOnPage(count: cut, path: page) }
    }
  }
}

/// The folded group of acknowledged findings: each listed one with Undo, and Undo all, which also
/// brings back those only the page lists.
struct AcknowledgedRows: View {
  let findings: AcknowledgedFindings
  let page: String?
  let onOpen: @MainActor () -> Void
  let controller: MenubarController

  var body: some View {
    AcknowledgedGroup(count: findings.count) {
      ForEach(findings.lines, id: \.signature) { line in
        ProblemRow(
          light: WaitingLine.light, name: line.process, detail: line.reports, onOpen: onOpen,
          control: .undo { controller.undo(signature: line.signature) })
      }
      if findings.cut > 0 { MoreOnPage(count: findings.cut, path: page) }
      MenuItem(title: MenuText.undoAll, symbol: "arrow.uturn.backward", closes: false) {
        controller.undoAllFindings()
      }
    }
  }
}

/// One agent's health row, with Acknowledge or Undo in place, and Reset snoozes on
/// devicepull's while its snooze file cannot be used.
struct HealthProblemRow: View {
  let row: HealthLine
  let controller: MenubarController
  /// Observed, so the button redraws while its command runs.
  @ObservedObject var snoozes: SnoozeSwitches

  var body: some View {
    ProblemRow(
      light: row.light, name: row.name, detail: row.detail, help: row.help, control: control,
      actions: actions)
    if row.tool == .devicepull, let failure = snoozes.state.failure(SnoozeAction.resetID) {
      NoteLine(text: failure)
    }
  }

  private var control: AcknowledgeControl {
    guard let tool = row.tool else { return .none }
    return switch row.control {
    case .none: .none
    case .acknowledge: .acknowledge { controller.acknowledge(tool) }
    case .undo: .undo { controller.undo(tool) }
    }
  }

  private var actions: [RowAction] {
    guard row.resetsSnoozes, snoozes.state.canSnooze else { return [] }
    let reset = RowAction(
      title: SnoozeAction.reset.title, help: MenuText.resetSnoozesHelp,
      pending: snoozes.state.isPending(SnoozeAction.resetID)
    ) { snoozes.state.reset() }
    return [reset]
  }
}
