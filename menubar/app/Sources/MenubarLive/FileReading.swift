// The settings file and `waiting.json`, read from disk, and the page file looked for.
//
// Excluded from coverage as a real-host seam: it only opens, measures and reads one file.
// Every judgment about the bytes is MenubarCore's, and tested there; this file's behavior at
// the file-system boundary is proven by MenubarLiveTests.
import Foundation
import MenubarCore

/// `FileReader` over the file system: one small regular file, read whole and afresh.
@MainActor
public final class LocalFileReader: FileReader {
  /// How much one read call takes.
  private static let chunkSize = 64 * 1024
  /// Whether a file must be the user's own: opened without following a link, owned by
  /// the user, and writable by neither group nor others, as `OwnedFile` judges.
  private let ownedOnly: Bool

  /// A reader of real files; with `ownedOnly`, of the user's own files alone, for the
  /// settings, which name what the app runs.
  public init(ownedOnly: Bool = false) {
    self.ownedOnly = ownedOnly
  }

  /// The file at `path` when it is a regular file of at most `limit` bytes.
  ///
  /// Opened nonblocking, so a pipe put where the file belongs cannot hang the app, and
  /// measured on the open descriptor, so the file checked is the file read. Reading stops
  /// one byte past the limit, so a file that grew after it was measured is refused too.
  public func read(_ path: String, limit: Int) -> FileRead {
    let flags = O_RDONLY | O_NONBLOCK | O_CLOEXEC | (ownedOnly ? O_NOFOLLOW : 0)
    let descriptor = open(path, flags)
    guard descriptor >= 0 else { return Self.openFailure(errno, ownedOnly: ownedOnly) }
    defer { close(descriptor) }
    var info = stat()
    guard fstat(descriptor, &info) == 0 else { return .failed(Self.systemReason(errno)) }
    guard info.st_mode & S_IFMT == S_IFREG else { return .failed(MenuText.notRegularFile) }
    if ownedOnly,
      let refusal = OwnedFile.refusal(owner: info.st_uid, mode: info.st_mode, user: getuid())
    {
      return .failed(refusal)
    }
    guard info.st_size <= limit else { return .tooLarge }
    return Self.readAll(descriptor, limit: limit)
  }

  /// Whether a non-directory file exists at `path`, by the file system's own answer.
  public func exists(_ path: String) -> Bool {
    var isDir: ObjCBool = false
    return FileManager.default.fileExists(atPath: path, isDirectory: &isDir) && !isDir.boolValue
  }

  /// What an open that failed with `code` reads as: missing, a link refused when the file
  /// must be the user's own, or the system's reason.
  private static func openFailure(_ code: Int32, ownedOnly: Bool) -> FileRead {
    if code == ENOENT { return .missing }
    if ownedOnly, let refusal = OwnedFile.openRefusal(errno: code) { return .failed(refusal) }
    return .failed(systemReason(code))
  }

  /// Every byte of `descriptor`, refused as too large past `limit`.
  private static func readAll(_ descriptor: Int32, limit: Int) -> FileRead {
    var kept = Data()
    var buffer = [UInt8](repeating: 0, count: chunkSize)
    while true {
      let count = Darwin.read(descriptor, &buffer, buffer.count)
      if count < 0, errno == EINTR { continue }
      guard count >= 0 else { return .failed(systemReason(errno)) }
      guard count > 0 else { return .data(kept) }
      kept.append(contentsOf: buffer[0..<count])
      if kept.count > limit { return .tooLarge }
    }
  }

  /// The system's text for `code`.
  private static func systemReason(_ code: Int32) -> String {
    String(cString: strerror(code))
  }
}
