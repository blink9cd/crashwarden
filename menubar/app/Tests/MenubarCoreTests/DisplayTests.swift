import Foundation
import Testing

@testable import MenubarCore

@Test func plainTextIsShownAsItIs() {
  #expect(Display.shown("SampleApp 3 signatures waiting") == "SampleApp 3 signatures waiting")
  #expect(Display.shown("") == "")
}

@Test func controlAndFormatScalarsAreSpelledAsCrashsieveSpellsThem() {
  // A bell and a newline are controls (Cc); the right-to-left override and a zero-width
  // space are format characters (Cf); a language tag is Cf beyond the first plane.
  #expect(Display.shown("a\u{07}b\nc") == "a\\u0007b\\u000ac")
  #expect(Display.shown("sample\u{202E}exe\u{200B}") == "sample\\u202eexe\\u200b")
  #expect(Display.shown("tag\u{E0001}") == "tag\\U000e0001")
}

@Test func otherScalarsStayAsTheyAre() {
  #expect(Display.shown("caf\u{E9} \u{1F600}") == "caf\u{E9} \u{1F600}")
}

@Test func aValueAtTheCapIsKeptAndOnePastItIsClipped() {
  let atCap = String(repeating: "a", count: Display.cap)
  #expect(Display.shown(atCap) == atCap)
  let clipped = Display.shown(atCap + "b")
  #expect(clipped.unicodeScalars.count == Display.cap)
  #expect(clipped == String(repeating: "a", count: Display.cap - 1) + Display.truncated)
}

@Test func theCapCountsTheSpelledForm() {
  // Each control spells as six scalars, so far fewer than the cap fill it.
  // Clipping never splits an escape mid-token, so only whole escapes fit before the mark.
  let shown = Display.shown(String(repeating: "\u{07}", count: 100))
  #expect(shown.unicodeScalars.count <= Display.cap)
  #expect(
    shown == String(repeating: "\\u0007", count: (Display.cap - 1) / 6) + Display.truncated
  )
}

/// Any string of scalars, controls and format characters included, comes out within the
/// cap, with none of them left, and is a fixed point: shown twice reads as shown once.
@Test func anyTextIsShownWithinTheCapAndStable() {
  var generator = SeededGenerator(seed: 0x5EED_0D15)
  let hostile: [Unicode.Scalar] = ["\u{07}", "\n", "\u{202E}", "\u{200B}", "\u{E0001}", "a"]
  for _ in 0..<2000 {
    let length = Int.random(in: 0...400, using: &generator)
    var text = String.UnicodeScalarView()
    for _ in 0..<length {
      let scalar =
        Bool.random(using: &generator)
        ? hostile[Int.random(in: 0..<hostile.count, using: &generator)]
        : generator.scalar()
      text.append(scalar)
    }
    let shown = Display.shown(String(text))
    #expect(isDisplaySafe(shown))
    #expect(Display.shown(shown) == shown)
  }
}
