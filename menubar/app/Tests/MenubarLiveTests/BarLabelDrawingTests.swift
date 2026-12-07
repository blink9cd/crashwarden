// Renders the menu-bar label to pixels, so the drawing itself is under test: an `NSImage`
// drawing handler runs only when the image is drawn, so its size alone proves nothing about
// the dot or the count.
import AppKit
import MenubarCore
import MenubarKitCore
import Testing

@testable import MenubarLive

/// The label for `state`, drawn in the light appearance into a bitmap of its own size.
@MainActor
private func render(_ state: BarState) -> NSBitmapImageRep {
  let image = BarLabel.image(for: state)
  let width = Int(image.size.width.rounded(.up))
  let height = Int(image.size.height.rounded(.up))
  guard
    let rep = NSBitmapImageRep(
      bitmapDataPlanes: nil, pixelsWide: width, pixelsHigh: height, bitsPerSample: 8,
      samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
      bytesPerRow: 0, bitsPerPixel: 0)
  else { fatalError("a bitmap of the label's size") }
  let appearance = NSAppearance(named: .aqua) ?? NSAppearance.currentDrawing()
  appearance.performAsCurrentDrawingAppearance {
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    image.draw(in: NSRect(x: 0, y: 0, width: width, height: height))
    NSGraphicsContext.restoreGraphicsState()
  }
  return rep
}

/// One kind of pixel the dot draws.
private enum Paint {
  case orange
  case gray
  case red
  case blue
}

/// Whether `color` is a solid pixel of `paint`. The glyph and the count draw in the label
/// color, black in the light appearance, so neither is ever orange or mid-gray.
private func isPaint(_ color: NSColor, _ paint: Paint) -> Bool {
  guard let rgb = color.usingColorSpace(.deviceRGB), rgb.alphaComponent > 0.9 else {
    return false
  }
  let (red, green, blue) = (rgb.redComponent, rgb.greenComponent, rgb.blueComponent)
  switch paint {
  case .orange:
    return red > 0.8 && green > 0.3 && green < 0.8 && blue < 0.35
  case .red:
    return red > 0.8 && green < 0.3 && blue < 0.35
  case .blue:
    // The system blue, the finding dot's color.
    return red < 0.3 && green > 0.3 && green < 0.7 && blue > 0.8
  case .gray:
    let mid = 0.35...0.75
    return mid.contains(red) && mid.contains(green) && mid.contains(blue)
      && abs(red - green) < 0.08 && abs(green - blue) < 0.08
  }
}

/// The columns of `rep` holding at least one pixel of `paint`.
private func columns(of paint: Paint, in rep: NSBitmapImageRep) -> [Int] {
  (0..<rep.pixelsWide).filter { column in
    (0..<rep.pixelsHigh).contains { row in
      rep.colorAt(x: column, y: row).map { isPaint($0, paint) } ?? false
    }
  }
}

/// The strongest opacity in the columns `start..<end` of `rep`.
private func peakInk(_ rep: NSBitmapImageRep, from start: CGFloat, until end: CGFloat) -> CGFloat {
  var peak: CGFloat = 0
  for column in max(0, Int(start))..<min(rep.pixelsWide, Int(end)) {
    for row in 0..<rep.pixelsHigh {
      peak = max(peak, rep.colorAt(x: column, y: row)?.alphaComponent ?? 0)
    }
  }
  return peak
}

/// The glyph's width, where the dot sits and the count's gap begins.
@MainActor
private func glyphWidth() -> CGFloat {
  BarLabel.template().size.width
}

/// Each count, alone and beside each dot.
private let counts: [String?] = [nil, "1", "99", "99+"]
private let dots: [BarDot?] = [nil, .attention, .failed, .unknown, .finding]

@MainActor
@Test(arguments: counts, dots)
func theDotIsDrawnOnlyWhenThereIsOneInItsOwnColor(count: String?, dot: BarDot?) {
  let rep = render(BarState(count: count, dot: dot))
  let orange = columns(of: .orange, in: rep)
  let gray = columns(of: .gray, in: rep)
  let blue = columns(of: .blue, in: rep)
  switch dot {
  case nil:
    #expect(orange.isEmpty)
    #expect(gray.isEmpty)
    #expect(blue.isEmpty)
  case .attention:
    #expect(!orange.isEmpty)
    #expect(gray.isEmpty)
  case .failed:
    // The kit draws its failed dot red, which BarState.make never asks of crashwarden.
    #expect(orange.isEmpty)
    #expect(gray.isEmpty)
    #expect(!columns(of: .red, in: rep).isEmpty)
  case .unknown:
    #expect(orange.isEmpty)
    #expect(!gray.isEmpty)
  case .finding:
    // Waiting signatures with nothing worse: blue.
    #expect(orange.isEmpty)
    #expect(gray.isEmpty)
    #expect(!blue.isEmpty)
  case .waiting:
    // Green waiting dot is unused by crashwarden.
    #expect(orange.isEmpty)
    #expect(gray.isEmpty)
    #expect(blue.isEmpty)
  }
  // The dot overlays the glyph, never the count.
  let red = columns(of: .red, in: rep)
  #expect((orange + gray + red + blue).allSatisfy { CGFloat($0) < glyphWidth() + 1 })
}

/// The glyph alone, drawn `scale` pixels to each grid unit, so a point on the mark's grid
/// is a pixel: one unit is too thin to test at the menu bar's own size.
@MainActor
private func renderMark(scale: Int) -> NSBitmapImageRep {
  let side = Int(WardenMark.grid) * scale
  guard
    let rep = NSBitmapImageRep(
      bitmapDataPlanes: nil, pixelsWide: side, pixelsHigh: side, bitsPerSample: 8,
      samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
      bytesPerRow: 0, bitsPerPixel: 0)
  else { fatalError("a bitmap of the mark's size") }
  NSGraphicsContext.saveGraphicsState()
  NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
  BarLabel.template().draw(in: NSRect(x: 0, y: 0, width: side, height: side))
  NSGraphicsContext.restoreGraphicsState()
  return rep
}

/// The opacity at grid point (`gridX`, `gridY`), y running down as on the warden grid.
private func ink(
  _ rep: NSBitmapImageRep, _ gridX: CGFloat, _ gridY: CGFloat, scale: Int
) -> CGFloat {
  let factor = CGFloat(scale)
  return rep.colorAt(x: Int(gridX * factor), y: Int(gridY * factor))?.alphaComponent ?? 0
}

/// Grid points the mark must fill: the shield's corners and flanks, and a spot between the
/// burst's upper-right long point and its short right point.
private let filled: [(CGFloat, CGFloat)] = [(6, 5), (17, 6), (7, 17), (17, 15), (15.7, 9.5)]
/// Grid points it must leave clear: the burst's center, a spot just inside its upper-right
/// long point, its short top point, the cracks, and the corners outside the shield.
private let cleared: [(CGFloat, CGFloat)] = [
  (12, 11), (15.1, 7.9), (12, 8), (12, 2.5), (12.4, 16.1), (1, 1), (1, 23), (23, 23),
]

@MainActor
@Test func theMarkFillsTheShieldAndCutsTheBurstAndCracks() {
  let scale = 8
  let rep = renderMark(scale: scale)
  for (gridX, gridY) in filled {
    #expect(ink(rep, gridX, gridY, scale: scale) > 0.9, "filled at \(gridX), \(gridY)")
  }
  for (gridX, gridY) in cleared {
    #expect(ink(rep, gridX, gridY, scale: scale) < 0.1, "clear at \(gridX), \(gridY)")
  }
}

@MainActor
@Test func theGlyphIsASquareOfItsSide() {
  #expect(BarLabel.template().size == NSSize(width: BarLabel.side, height: BarLabel.side))
  #expect(BarLabel.template().isTemplate)
  #expect(BarLabel.template().accessibilityDescription == Layout.displayName)
}

@MainActor
@Test func theGlyphAloneIsATemplateTheSizeOfTheMark() {
  let image = BarLabel.image(for: BarState(count: nil, dot: nil))
  #expect(image.isTemplate)
  #expect(image.size == BarLabel.template().size)
}

@MainActor
@Test func aDotStopsTheLabelBeingATemplate() {
  #expect(!BarLabel.image(for: BarState(count: nil, dot: .unknown)).isTemplate)
  #expect(!BarLabel.image(for: BarState(count: "4", dot: .attention)).isTemplate)
  #expect(!BarLabel.image(for: BarState(count: "4", dot: .finding)).isTemplate)
  #expect(BarLabel.image(for: BarState(count: "4", dot: nil)).isTemplate)
}

/// The count's width in the menu bar's font, rounded up to a whole point.
private func countWidth(_ count: String) -> CGFloat {
  (count as NSString).size(withAttributes: [.font: NSFont.menuBarFont(ofSize: 0)]).width
    .rounded(.up)
}

/// The label is as wide as the count shown, so a one-digit count leaves no gap to its
/// right; the bar may shift as the count changes length.
@MainActor
@Test(arguments: dots)
func theLabelFitsTheCountShown(dot: BarDot?) {
  let shown = ["1", "99", "99+"]
  let sizes = shown.map { BarLabel.image(for: BarState(count: $0, dot: dot)).size }
  #expect(sizes[0].width < sizes[1].width && sizes[1].width < sizes[2].width)
  #expect(Set(sizes.map(\.height)).count == 1)
  for (count, size) in zip(shown, sizes) {
    #expect(size.width == glyphWidth() + BarCountFit.countGap + countWidth(count))
  }
}

/// The count's line is as tall as the font's line, not the string drawn in it.
@MainActor
@Test func theLabelHeightComesFromTheFont() {
  let font = NSFont.menuBarFont(ofSize: 0)
  let line = (font.ascender - font.descender + font.leading).rounded(.up)
  let size = BarLabel.image(for: BarState(count: "1", dot: nil)).size
  #expect(size.height == max(BarLabel.template().size.height, line))
}

@MainActor
@Test(arguments: ["1", "99", "99+"])
func theCountIsDrawnBesideTheGlyph(count: String) {
  let rep = render(BarState(count: count, dot: nil))
  let start = glyphWidth() + BarCountFit.countGap
  #expect(peakInk(rep, from: start, until: CGFloat(rep.pixelsWide)) > 0.5)
}

/// Columns at the label's right edge the count's ink must reach. The font's own side bearing
/// and the width's round-up leave up to two blank columns at 1x ("1" and "3" measured), so
/// four bound that while still failing any reserved slot (the old one left about 17).
private let edgeColumns: CGFloat = 4

/// The count's ink reaches the label's right edge: no gap trails a short count, and the
/// widest count is not clipped.
@MainActor
@Test(arguments: ["1", "99+"])
func theCountReachesTheLabelsEdge(count: String) {
  let rep = render(BarState(count: count, dot: nil))
  let width = CGFloat(rep.pixelsWide)
  #expect(peakInk(rep, from: width - edgeColumns, until: width) > 0.5)
}

@MainActor
@Test(arguments: counts, dots)
func theLabelIsSpokenWithTheCountAndTheHealth(count: String?, dot: BarDot?) {
  let state = BarState(count: count, dot: dot)
  let spoken = BarSpeech.describe(
    app: Layout.displayName, state: state, phrase: MenuText.triagePhrase)
  #expect(BarLabel.spoken(for: state) == spoken)
  #expect(BarLabel.image(for: state).accessibilityDescription == spoken)
}
