// The menu-bar label: the glyph, the health dot over it, and the waiting count beside it.
//
// Excluded from coverage as a real-host seam: AppKit drawing only. What it draws is
// MenubarCore's `BarState`, tested there; the drawing itself is rendered to pixels and
// checked by MenubarLiveTests.
import AppKit
import MenubarCore

/// Draws a `BarState`: the template glyph alone when nothing waits and all is well; the
/// count in a fixed slot beside it when crashes wait; the dot overlaid on the glyph, orange
/// for attention and gray for unknown. The count and the dot are independent.
enum BarLabel {
  /// The glyph's side in points: crashwarden's mark (`Mark`), drawn in code, so no binary
  /// enters the repository.
  static let side: CGFloat = 16
  /// The dot's share of the glyph's side.
  static let dotShare: CGFloat = 0.42
  /// The space between the glyph and the count's slot, in points.
  static let countGap: CGFloat = 3

  /// The count's font, the menu bar's own.
  static var countFont: NSFont { NSFont.menuBarFont(ofSize: 0) }

  /// The count's slot: as wide as the widest count, `MenuText.countOverflow`, three
  /// characters; as tall as the font's line, never the string drawn. So the bar never moves
  /// as the count changes, and stays narrow enough to fit beside a notch.
  static var slotSize: NSSize {
    let font = countFont
    let widest = (MenuText.countOverflow as NSString).size(withAttributes: [.font: font])
    return NSSize(
      width: widest.width.rounded(.up),
      height: (font.ascender - font.descender + font.leading).rounded(.up))
  }

  /// The label for `state`, described for VoiceOver with its count and its health.
  static func image(for state: BarState) -> NSImage {
    let glyph = template().size
    let slot = slotSize
    let size =
      state.count == nil
      ? glyph
      : NSSize(width: glyph.width + countGap + slot.width, height: max(glyph.height, slot.height))
    let image = NSImage(size: size, flipped: false) { rect in
      // Drawn at display time, so the label color follows the menu bar's appearance.
      let glyphRect = NSRect(
        x: rect.minX, y: rect.midY - glyph.height / 2, width: glyph.width, height: glyph.height)
      BarLabel.template().draw(in: glyphRect)
      if let count = state.count {
        let slotRect = NSRect(
          x: glyphRect.maxX + countGap, y: rect.midY - slot.height / 2, width: slot.width,
          height: slot.height)
        (count as NSString).draw(in: slotRect, withAttributes: countAttributes)
      }
      if let dot = state.dot { BarLabel.tintAndDot(rect, glyph: glyphRect, dot: dot) }
      return true
    }
    // A template the menu bar tints, until the dot's color must survive.
    image.isTemplate = state.dot == nil
    image.accessibilityDescription = MenuText.barLabel(state)
    return image
  }

  /// Paint what is drawn in `rect` the label color, keeping its opacity, then the dot at the
  /// lower right corner of the `glyph`'s own rectangle.
  static func tintAndDot(_ rect: NSRect, glyph: NSRect, dot: BarDot) {
    NSColor.labelColor.set()
    rect.fill(using: .sourceAtop)
    let side = glyph.width * dotShare
    color(of: dot).setFill()
    NSBezierPath(ovalIn: NSRect(x: glyph.maxX - side, y: glyph.minY, width: side, height: side))
      .fill()
  }

  /// The dot's color: orange for attention, gray for unknown.
  static func color(of dot: BarDot) -> NSColor {
    switch dot {
    case .attention: .systemOrange
    case .unknown: .systemGray
    }
  }

  /// The count's attributes: the menu bar's font, cut at the tail should it ever overflow
  /// the slot, in black, so a template keeps only the opacity.
  static var countAttributes: [NSAttributedString.Key: Any] {
    let style = NSMutableParagraphStyle()
    style.lineBreakMode = .byTruncatingTail
    return [.font: countFont, .paragraphStyle: style, .foregroundColor: NSColor.black]
  }

  /// The glyph as a template image, which the menu bar tints: the mark, drawn at display
  /// time at whatever scale the screen asks for.
  static func template() -> NSImage {
    let image = NSImage(size: NSSize(width: side, height: side), flipped: true) { rect in
      guard let context = NSGraphicsContext.current?.cgContext else { return false }
      BarLabel.drawMark(in: context, rect: rect)
      return true
    }
    image.isTemplate = true
    image.accessibilityDescription = Layout.displayName
    return image
  }

  /// Draw the mark filling `rect` of a flipped `context`, so y runs down as on its grid.
  ///
  /// The cuts erase with the clear blend mode inside a transparency layer of their own, so
  /// they remove only the shield, never whatever the context already held beneath it.
  static func drawMark(in context: CGContext, rect: CGRect) {
    context.saveGState()
    context.translateBy(x: rect.minX, y: rect.minY)
    context.scaleBy(x: rect.width / Mark.grid, y: rect.height / Mark.grid)
    context.beginTransparencyLayer(auxiliaryInfo: nil)
    context.setFillColor(NSColor.black.cgColor)
    context.setStrokeColor(NSColor.black.cgColor)
    context.addPath(Mark.shield.path)
    context.fillPath()
    context.setBlendMode(.clear)
    context.addPath(Mark.eye.path)
    context.fillPath()
    context.setLineWidth(Mark.crackWidth)
    for crack in Mark.cracks {
      context.addPath(Mark.crackPath(crack))
      context.strokePath()
    }
    context.setBlendMode(.normal)
    context.fillEllipse(in: Mark.pupilRect)
    context.endTransparencyLayer()
    context.restoreGState()
  }
}
