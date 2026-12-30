import Foundation
import MenubarKitCore

/// The HEALTH section's snooze rows' state: which are expanded, which are waiting on their
/// command or on devicepull's fresh answer after it, and the line a failed one left.
///
/// It keeps no snooze of its own. Whether a device is snoozed is read fresh from
/// devicepull's status answer (`SnoozeSection`), so every snooze ends by asking devicepull
/// afresh, as a switch ends by asking its tool (`SettingsSwitchState`). Each change it
/// reports through `onChange`, which the live layer turns into a redraw.
@MainActor
public final class SnoozeState {
  /// Called after any change a row would show.
  public var onChange: (@MainActor () -> Void)?

  /// Whether the items can act: the settings name the scripts to run.
  public var canSnooze: Bool { settings != nil }

  /// The settings naming the interpreter and devicepull's script; nil when unusable.
  private let settings: MenubarSettings?
  /// The runner each snooze command goes through.
  private let runner: any CommandRunner
  /// Ask a tool for its status again, then call back once its answer is shown.
  private let refresh: SettingsSwitchState.Refresh
  /// The devices whose row is expanded, by id.
  private var open: Set<String> = [] {
    didSet { onChange?() }
  }
  /// The devices whose command, or the fresh answer after it, is still to come.
  private var pending: Set<String> = [] {
    didSet { onChange?() }
  }
  /// Each failed device's line, kept until the menu has shown it.
  private var failures: [String: ShownUntilSeen] = [:] {
    didSet { onChange?() }
  }

  /// Snoozes running commands for `settings` through `runner`, asking devicepull afresh
  /// through `refresh` after each.
  public init(
    settings: MenubarSettings?, runner: any CommandRunner,
    refresh: @escaping SettingsSwitchState.Refresh
  ) {
    self.settings = settings
    self.runner = runner
    self.refresh = refresh
  }

  /// Whether device `id`'s row is expanded to its items.
  public func isOpen(_ id: String) -> Bool {
    open.contains(id)
  }

  /// Expand device `id`'s row, or collapse it.
  public func toggleOpen(_ id: String) {
    if open.contains(id) { open.remove(id) } else { open.insert(id) }
  }

  /// Whether device `id` is waiting on its command or the answer after it.
  public func isPending(_ id: String) -> Bool {
    pending.contains(id)
  }

  /// The line device `id`'s last failed command left.
  public func failure(_ id: String) -> String? {
    failures[id]?.line
  }

  /// Move the unusable snooze file aside, as `perform` runs any other snooze command.
  public func reset() {
    perform(.reset, on: SnoozeAction.resetID)
  }

  /// Do `action` to device `id`, unless it is already pending or there are no settings.
  public func perform(_ action: SnoozeAction, on id: String) {
    guard !pending.contains(id), let settings,
      let command = SnoozeCommands.command(action, id: id, settings: settings)
    else { return }
    pending.insert(id)
    failures[id] = nil
    runner.run(command) { [weak self] outcome in
      self?.finish(id, action: action, outcome: outcome)
    }
  }

  /// Device `id`'s command ended as `outcome`. A failure leaves its line and frees the row
  /// at once; a success keeps it pending until devicepull's fresh answer is shown.
  private func finish(_ id: String, action: SnoozeAction, outcome: CommandOutcome) {
    guard let failure = SnoozeCommands.failure(for: outcome, action: action) else {
      refresh(.devicepull) { [weak self] in self?.pending.remove(id) }
      return
    }
    var notice = ShownUntilSeen()
    notice.record(failure)
    failures[id] = notice
    pending.remove(id)
    refresh(.devicepull) {}
  }

  /// The menu opened: failure lines it has already shown are cleared.
  public func menuOpened() {
    failures = failures.compactMapValues { notice in
      var opened = notice
      opened.menuOpened()
      return opened.line == nil ? nil : opened
    }
  }

  /// The menu closed: a failure line has been seen only when its row was expanded and
  /// drawing it, but Reset snoozes' line, which stands under the health rows whenever the
  /// menu is open.
  public func menuClosed() {
    failures = Dictionary(
      uniqueKeysWithValues: failures.map { id, notice in
        var closed = notice
        closed.menuClosed(drawn: open.contains(id) || id == SnoozeAction.resetID)
        return (id, closed)
      })
  }
}
