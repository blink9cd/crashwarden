import Foundation

/// One signature needing triage, as crashsieve listed it.
public struct WaitingRow: Equatable, Sendable {
  /// The signature's twelve lowercase hex characters.
  public let signature: String
  /// The crashing process's name, as the sweep page shows it.
  public let process: String
  /// How many reports the signature holds, at least 1.
  public let reports: Int
  /// The report count at the lead's last update, for a lead that has grown since; else nil.
  public let grewFrom: Int?
  /// The signature's last report, when known.
  public let last: Date?
  /// The signature's triage tier (`large`, `medium`, `small`), when written.
  public let size: String?
  /// The signature's CVSS-style severity (`Critical`, `High`, `Medium`, `Low`), when written.
  public let severity: String?
  /// The signature's party identifier (`first-party-apple`, `third-party`, etc.), when written.
  public let party: String?
  /// The signature's human-readable party label, when written.
  public let partyLabel: String?
  /// The short error label (exception / signal), when written.
  public let error: String?

  public init(
    signature: String, process: String, reports: Int, grewFrom: Int?, last: Date?,
    size: String? = nil, severity: String? = nil, party: String? = nil,
    partyLabel: String? = nil, error: String? = nil
  ) {
    self.signature = signature
    self.process = process
    self.reports = reports
    self.grewFrom = grewFrom
    self.last = last
    self.size = size
    self.severity = severity
    self.party = party
    self.partyLabel = partyLabel
    self.error = error
  }
}

/// What `waiting.json` held: when it was built, how many signatures wait, and the newest.
public struct WaitingSnapshot: Equatable, Sendable {
  /// When crashsieve built the file.
  public let built: Date
  /// The waiting group's own count, bursts included, which may exceed the rows listed.
  public let waitingTotal: Int
  /// The newest waiting signatures, newest first, as the file lists them.
  public let rows: [WaitingRow]
  /// Every waiting signature the file names, listed or not, with its report count.
  public let reports: [String: Int]
  /// When the newest report of each came, for those the file gives a time.
  public let newest: [String: Date]
  /// Every waiting burst the file names, by id.
  public let bursts: [String]

  /// A snapshot whose `reports` name the listed `rows` too, as an older file, which names
  /// nothing else, leaves them.
  public init(
    built: Date, waitingTotal: Int, rows: [WaitingRow], reports: [String: Int] = [:],
    newest: [String: Date] = [:], bursts: [String] = []
  ) {
    self.built = built
    self.waitingTotal = waitingTotal
    self.rows = rows
    let listed = rows.map { ($0.signature, $0.reports) }
    self.reports = reports.merging(listed) { _, listed in listed }
    self.newest = newest
    self.bursts = bursts
  }
}

/// What reading `waiting.json` gave: a snapshot, or why it cannot be judged.
public enum WaitingRead: Equatable, Sendable {
  /// The file's snapshot, checked.
  case ready(WaitingSnapshot)
  /// The file is too large, unreadable, malformed, or from the future, for the reason
  /// given; the menu shows the reason in place of rows and the bar a gray dot.
  case unjudged(String)
  /// The file is sound but older than `WaitingFile.staleAfter`, and fails for nothing else:
  /// unjudged too, unless the alert agent that rewrites it is switched off, when it goes
  /// stale by design. It still says when it was `built`, which the STATUS section shows.
  case stale(built: Date)
  /// There is no file: unjudged as any other, and told apart so the STATUS section can
  /// say the waiting list was never built rather than leave its row out.
  case missing

  /// Why the file cannot be judged, nil when it reads.
  public var reason: String? {
    switch self {
    case .ready: nil
    case .unjudged(let reason): reason
    case .stale(let built): WaitingProblem.stale(built: built).reason
    case .missing: MenuText.waitingMissing
    }
  }
}

/// Reads crashsieve's `waiting.json`, trusting nothing about its shape.
public enum WaitingFile {
  /// The largest file read, the writer's own cap.
  public static let maxBytes = 64 * 1024
  /// How old a file may be before it is stale: the alert agent runs at least daily.
  public static let staleAfter: TimeInterval = 26 * 3600
  /// How far ahead of this Mac's clock a file's build time may be, for a clock that moved.
  public static let futureSlack: TimeInterval = 5 * 60
  /// The one format this app reads.
  public static let supportedFormat = 1

  /// What `read` gave, judged at `now`.
  public static func read(_ read: FileRead, now: Date) -> WaitingRead {
    switch read {
    case .missing: return .missing
    case .tooLarge: return .unjudged(MenuText.waitingTooLarge)
    case .failed(let reason): return .unjudged(MenuText.waitingUnreadable(reason))
    case .data(let data):
      do {
        return .ready(try snapshot(of: data, now: now))
      } catch .stale(let built) {
        return .stale(built: built)
      } catch {
        return .unjudged(error.reason)
      }
    }
  }

  /// The snapshot `data` holds, checked at `now`.
  private static func snapshot(of data: Data, now: Date) throws(WaitingProblem) -> WaitingSnapshot {
    guard data.count <= maxBytes else { throw .tooLarge }
    guard let parsed = try? JSONSerialization.jsonObject(with: data),
      let top = parsed as? [String: Any]
    else { throw .notJSON }
    let object = JSONObject(top, path: "")
    let format = try object.integer("format")
    guard format == supportedFormat else { throw .format(format) }
    let built = try object.instant("built")
    guard built.timeIntervalSince(now) <= futureSlack else { throw .future }
    let total = try object.object("groups").integer("waiting")
    let rows = try object.objects("waiting").map(row(of:))
    let reports = named(top["signatures"])
    let bursts = namedBursts(top["bursts"])
    // A count below the rows or named findings the file lists (zero beside a non-empty list,
    // or a negative count, among them) is a writer at odds with itself: refused, so the menu
    // never shows rows under "None" or counts a negative number more.
    guard total >= rows.count, total >= reports.count + bursts.count else {
      throw .badKey("groups.waiting")
    }
    // Checked last, so a stale file is one that fails for nothing else: the only kind of
    // file a switched-off alert agent excuses.
    guard now.timeIntervalSince(built) <= staleAfter else { throw .stale(built: built) }
    return WaitingSnapshot(
      built: built, waitingTotal: total, rows: firstOfEach(rows.filter(isListable)),
      reports: reports, newest: times(top["newest"]),
      bursts: bursts)
  }

  /// The well-formed names of `value`, the file's signatures with their report counts. The
  /// key was added within format 1, so one missing or malformed names nothing: what it would
  /// have named is still counted, and only cannot be acknowledged.
  private static func named(_ value: Any?) -> [String: Int] {
    guard let raw = value as? [String: Any] else { return [:] }
    var out: [String: Int] = [:]
    for (key, item) in raw where isSignature(key) {
      guard let number = item as? NSNumber,
        CFGetTypeID(number) != CFBooleanGetTypeID()
      else { continue }
      let count = number.intValue
      if Double(count) == number.doubleValue, count >= 1 {
        out[key] = count
      }
    }
    return out
  }

  /// The newest report of each signature in `value`, by the same rule.
  private static func times(_ value: Any?) -> [String: Date] {
    (value as? [String: String] ?? [:]).filter { isSignature($0.key) }
      .compactMapValues(ISOInstant.instant)
  }

  /// The well-formed burst ids of `value`, each once, by the same rule.
  private static func namedBursts(_ value: Any?) -> [String] {
    Set((value as? [String] ?? []).filter(isSignature)).sorted()
  }

  /// `rows` with each signature's later rows dropped, so a repeated one is listed once,
  /// as its first row.
  private static func firstOfEach(_ rows: [WaitingRow]) -> [WaitingRow] {
    var seen = Set<String>()
    return rows.filter { seen.insert($0.signature).inserted }
  }

  /// The row `object` holds, every key present and typed, its process through the display
  /// step; whether it is listed is `isListable`'s call.
  private static func row(of object: JSONObject) throws(WaitingProblem) -> WaitingRow {
    WaitingRow(
      signature: try object.string("signature"),
      process: Display.shown(try object.string("process")),
      reports: try object.integer("reports"),
      grewFrom: try object.isNull("grew_from") ? nil : object.integer("grew_from"),
      last: try object.isNull("last") ? nil : object.instant("last"),
      size: try object.optionalString("size").map(Display.shown),
      severity: try object.optionalString("severity").map(Display.shown),
      party: try object.optionalString("party").map(Display.shown),
      partyLabel: try object.optionalString("party_label").map(Display.shown),
      error: try object.optionalString("error").map(Display.shown))
  }

  /// Whether `row` may be shown: a well-formed signature and at least one report. Any other
  /// row is dropped, never the whole file, so one odd entry hides only itself.
  private static func isListable(_ row: WaitingRow) -> Bool {
    row.reports >= 1 && isSignature(row.signature)
  }

  /// Whether `text` is exactly twelve lowercase hex characters.
  private static func isSignature(_ text: String) -> Bool {
    text.utf8.count == signatureLength && text.utf8.allSatisfy(hexDigits.contains)
  }

  /// A signature's length.
  private static let signatureLength = 12
  /// The bytes a signature may hold.
  private static let hexDigits = Set("0123456789abcdef".utf8)
}

/// Why `waiting.json` was refused, each with its own reason.
enum WaitingProblem: Error {
  case tooLarge
  case notJSON
  case format(Int)
  case badKey(String)
  /// Older than the stale bound, built at `built`.
  case stale(built: Date)
  case future

  /// The reason the menu shows.
  var reason: String {
    switch self {
    case .tooLarge: MenuText.waitingTooLarge
    case .notJSON: MenuText.waitingNotJSON
    case .format(let format): MenuText.waitingFormat(format)
    case .badKey(let key): MenuText.waitingBadKey(key)
    case .stale: MenuText.waitingStale
    case .future: MenuText.waitingFuture
    }
  }
}

/// One JSON object from `JSONSerialization`, with typed reads that name the key path they
/// failed on.
private struct JSONObject {
  /// The object's keys and values.
  let values: [String: Any]
  /// Where the object sits in the file, such as `waiting[2]`; empty at the top.
  let path: String

  init(_ values: [String: Any], path: String) {
    self.values = values
    self.path = path
  }

  /// The path naming `key` in this object.
  private func named(_ key: String) -> String {
    path.isEmpty ? key : "\(path).\(key)"
  }

  /// The integer under `key`. A boolean is refused, though Foundation would read `true` as 1,
  /// and so is a number with a fraction.
  func integer(_ key: String) throws(WaitingProblem) -> Int {
    guard let number = values[key] as? NSNumber,
      CFGetTypeID(number) != CFBooleanGetTypeID(), let value = number as? Int
    else { throw .badKey(named(key)) }
    return value
  }

  /// The string under `key`.
  func string(_ key: String) throws(WaitingProblem) -> String {
    guard let value = values[key] as? String else { throw .badKey(named(key)) }
    return value
  }

  /// The string under `key`, or nil when `key` is absent or JSON null; any other type fails.
  func optionalString(_ key: String) throws(WaitingProblem) -> String? {
    guard let value = values[key], !(value is NSNull) else { return nil }
    guard let text = value as? String else { throw .badKey(named(key)) }
    return text
  }

  /// The ISO 8601 instant, with its offset, under `key`.
  func instant(_ key: String) throws(WaitingProblem) -> Date {
    guard let date = ISOInstant.instant(try string(key)) else { throw .badKey(named(key)) }
    return date
  }

  /// The object under `key`.
  func object(_ key: String) throws(WaitingProblem) -> JSONObject {
    guard let value = values[key] as? [String: Any] else { throw .badKey(named(key)) }
    return JSONObject(value, path: named(key))
  }

  /// The array of objects under `key`, each named by its index.
  func objects(_ key: String) throws(WaitingProblem) -> [JSONObject] {
    guard let items = values[key] as? [Any] else { throw .badKey(named(key)) }
    return try items.enumerated().map { (index, item) throws(WaitingProblem) in
      let path = "\(named(key))[\(index)]"
      guard let value = item as? [String: Any] else { throw .badKey(path) }
      return JSONObject(value, path: path)
    }
  }

  /// Whether `key` holds JSON null; a missing key is refused, since the writer always
  /// writes every key, null or not.
  func isNull(_ key: String) throws(WaitingProblem) -> Bool {
    guard let value = values[key] else { throw .badKey(named(key)) }
    return value is NSNull
  }
}
