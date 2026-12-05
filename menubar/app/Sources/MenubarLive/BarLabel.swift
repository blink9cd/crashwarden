// The menu-bar label: crashwarden's glyph, handed to the kit's bar drawing with the words
// VoiceOver reads.
//
// Excluded from coverage as a real-host seam: AppKit drawing only. What it draws is
// MenubarCore's `BarState` and `BurstSign` in the kit's warden frame, tested there; the
// drawing itself is rendered to pixels and checked by MenubarLiveTests.
import AppKit
import MenubarCore
import MenubarKitCore
import MenubarKitViews

/// Crashwarden's bar label: the kit's `BarLabelDrawing` draws a `BarState` beside the glyph
/// drawn here (the count when crashes wait, the dot orange for attention, gray for unknown,
/// and blue for waiting findings with nothing worse), and the kit's `BarSpeech` words it
/// with crashwarden's phrase. The kit draws a failed dot red, which `BarState.make` never
/// makes for crashwarden.
///
/// The label is exactly as wide as the count shown (the kit's `BarCountText`), so the bar
/// may shift when the count gains or loses a digit, avoiding the visible gap a slot
/// reserved at the width of `99+` leaves after every one-digit count.
enum BarLabel {
  /// The glyph's side in points: the warden mark with crashwarden's `BurstSign`, drawn in
  /// code, so no binary enters the repository.
  static let side: CGFloat = 16

  /// The label for `state`, described for VoiceOver as `spoken(for:)` says.
  static func image(for state: BarState) -> NSImage {
    BarLabelDrawing.image(for: state, template: { template() }, spoken: spoken(for: state))
  }

  /// What VoiceOver reads for the bar in `state`: `Crashwarden: 3 need triage`, or with no
  /// count, the dot's words.
  static func spoken(for state: BarState) -> String {
    BarSpeech.describe(app: Layout.displayName, state: state, phrase: MenuText.triagePhrase)
  }

  /// The glyph as a template image, which the menu bar tints: the kit's warden frame with
  /// the burst cut between its cracks, in a flipped image so y runs down as on the grid,
  /// drawn at display time at whatever scale the screen asks for.
  static func template() -> NSImage {
    let image = NSImage(size: NSSize(width: side, height: side), flipped: true) { rect in
      guard let context = NSGraphicsContext.current?.cgContext else { return false }
      WardenMarkDrawing.draw(in: context, rect: rect, sign: BurstSign())
      return true
    }
    image.isTemplate = true
    image.accessibilityDescription = Layout.displayName
    return image
  }
}
