import Foundation

/// The one display step every string another process wrote passes before the menu shows
/// it: a waiting row's process, and a status answer's tool, summary, and reasons. Any
/// app that crashes chooses its own process name, so each value is untrusted.
public enum Display {
  /// The most scalars a shown value holds, crashsieve's field cap.
  public static let cap = 256
  /// The visible mark a clipped value ends in, crashsieve's own.
  public static let truncated = "\u{2026}"
  /// The first scalar past the Basic Multilingual Plane: from here a `\U` escape.
  private static let bmpEnd: UInt32 = 0x10000

  /// `text` with every control (Cc) and format (Cf) scalar spelled out as crashsieve's
  /// `shown` spells it, `\u` and four lowercase hex digits, or `\U` and eight past the
  /// first plane, then clipped to `cap` scalars with `truncated` last.
  ///
  /// Each scalar spells as at least one, so only the first `cap + 1` are looked at: a
  /// huge value costs no more than a capped one. The result holds neither kind of scalar
  /// and is no longer than the cap, so showing it again leaves it as it is.
  public static func shown(_ text: String) -> String {
    var spelled = String.UnicodeScalarView()
    for scalar in text.unicodeScalars.prefix(cap + 1) {
      if isHidden(scalar) {
        spelled.append(contentsOf: spell(scalar).unicodeScalars)
      } else {
        spelled.append(scalar)
      }
    }
    guard spelled.count > cap else { return String(spelled) }
    return String(String.UnicodeScalarView(spelled.prefix(cap - 1))) + truncated
  }

  /// Whether `scalar` can hide or reorder the text around it: a control or a format
  /// character (bidirectional marks and zero-width characters among them).
  private static func isHidden(_ scalar: Unicode.Scalar) -> Bool {
    switch scalar.properties.generalCategory {
    case .control, .format: true
    default: false
    }
  }

  /// `scalar` as visible escape text.
  private static func spell(_ scalar: Unicode.Scalar) -> String {
    let hex = String(scalar.value, radix: 16)
    if scalar.value < bmpEnd {
      return "\\u" + String(repeating: "0", count: 4 - hex.count) + hex
    }
    return "\\U" + String(repeating: "0", count: 8 - hex.count) + hex
  }
}
