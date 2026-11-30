import Foundation

/// A strict second reading of a settings file, for what `JSONDecoder` lets through.
///
/// `JSONDecoder` keeps the first of two same-named keys where the Python reader keeps the
/// last, skips a leading byte order mark, and decodes `1.0` and `1e0` into an `Int`, so
/// the two readers could take one file as naming different interpreters. This walk
/// refuses any object that repeats a key (compared by Unicode scalars once its escapes are
/// decoded, as Python compares them) and anything but one JSON value between whitespace,
/// and keeps the raw token under the top-level `format` key so the caller can demand the
/// integer token itself. It runs on a document `JSONDecoder` has already accepted, so it
/// checks structure without re-validating every number and literal.
struct SettingsScan {
  /// What a walk of one document found.
  enum Outcome: Equatable {
    /// One plain JSON value, with the raw token of its top-level `format`, if any.
    case plain(formatToken: String?)
    /// Some object in it names one key twice.
    case repeatedKey
    /// Not one plain JSON value between whitespace.
    case notPlain
  }

  /// The deepest nesting walked, as `JSONDecoder`'s own limit: deeper is refused.
  static let maxDepth = 512
  /// The bytes JSON allows between tokens.
  private static let whitespace: Set<UInt8> = [0x20, 0x09, 0x0A, 0x0D]
  /// The bytes that end a number or literal token.
  private static let tokenEnds: Set<UInt8> = whitespace.union(Array(",:[]{}\"".utf8))
  private static let quote = UInt8(ascii: "\"")
  private static let backslash = UInt8(ascii: "\\")

  private let bytes: [UInt8]
  private var index = 0
  /// The raw text of the top-level `format` value, when the document has one.
  private var formatToken: String?
  /// Whether the walk stopped at a key its object had already named.
  private var repeatedKey = false

  /// What a walk of `data` finds.
  static func read(_ data: Data) -> Outcome {
    var scan = SettingsScan(bytes: Array(data))
    let walked = scan.value(depth: 0)
    if scan.repeatedKey { return .repeatedKey }
    scan.skipWhitespace()
    guard walked, scan.index == scan.bytes.count else { return .notPlain }
    return .plain(formatToken: scan.formatToken)
  }

  private init(bytes: [UInt8]) {
    self.bytes = bytes
  }

  /// Whether the next byte is `ascii`.
  private func next(is ascii: Unicode.Scalar) -> Bool {
    index < bytes.count && bytes[index] == UInt8(ascii: ascii)
  }

  private mutating func skipWhitespace() {
    while index < bytes.count, Self.whitespace.contains(bytes[index]) { index += 1 }
  }

  /// One value at `depth` (the number of containers around it), walked past.
  private mutating func value(depth: Int) -> Bool {
    skipWhitespace()
    if next(is: "{") { return depth < Self.maxDepth && object(depth: depth + 1) }
    if next(is: "[") { return depth < Self.maxDepth && array(depth: depth + 1) }
    if next(is: "\"") { return string() != nil }
    return token() != nil
  }

  /// A number or literal: the bytes up to the next structural or whitespace byte.
  private mutating func token() -> String? {
    let start = index
    while index < bytes.count, !Self.tokenEnds.contains(bytes[index]) { index += 1 }
    guard index > start else { return nil }
    return String(bytes: bytes[start..<index], encoding: .utf8)
  }

  /// A string from its opening quote past its closing one, its escapes decoded.
  private mutating func string() -> String? {
    let start = index
    index += 1
    while index < bytes.count, bytes[index] != Self.quote {
      index += bytes[index] == Self.backslash ? 2 : 1
    }
    guard index < bytes.count else { return nil }
    index += 1
    return try? JSONDecoder().decode(String.self, from: Data(bytes[start..<index]))
  }

  /// An array's values, from its `[` past its `]`.
  private mutating func array(depth: Int) -> Bool {
    index += 1
    skipWhitespace()
    if next(is: "]") {
      index += 1
      return true
    }
    repeat {
      guard value(depth: depth) else { return false }
    } while separator()
    return closes("]")
  }

  /// An object's members, from its `{` past its `}`, refusing a key it has seen.
  private mutating func object(depth: Int) -> Bool {
    index += 1
    skipWhitespace()
    if next(is: "}") {
      index += 1
      return true
    }
    var keys = Set<[UInt32]>()
    repeat {
      guard member(depth: depth, keys: &keys) else { return false }
    } while separator()
    return closes("}")
  }

  /// One `"key": value` member of an object at `depth`, its key added to `keys`.
  private mutating func member(depth: Int, keys: inout Set<[UInt32]>) -> Bool {
    skipWhitespace()
    guard next(is: "\""), let key = string() else { return false }
    guard keys.insert(key.unicodeScalars.map(\.value)).inserted else {
      repeatedKey = true
      return false
    }
    skipWhitespace()
    guard next(is: ":") else { return false }
    index += 1
    skipWhitespace()
    let start = index
    guard value(depth: depth) else { return false }
    if depth == 1, key == "format" {
      formatToken = String(bytes: bytes[start..<index], encoding: .utf8)
    }
    return true
  }

  /// Whether a `,` follows, walked past: another value comes.
  private mutating func separator() -> Bool {
    skipWhitespace()
    guard next(is: ",") else { return false }
    index += 1
    return true
  }

  /// Whether the container ends here with `close`, walked past.
  private mutating func closes(_ close: Unicode.Scalar) -> Bool {
    guard next(is: close) else { return false }
    index += 1
    return true
  }
}
