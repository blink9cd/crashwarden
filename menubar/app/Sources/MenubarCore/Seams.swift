import Foundation

// The file seams between the tested core and the real host; the clock and the command
// runner are the kit's (MenubarKitCore). The live layer implements each over a file; the
// tests implement each with a fake.

/// What reading a small file gave.
public enum FileRead: Equatable, Sendable {
  /// The file's whole content, within the limit asked for.
  case data(Data)
  /// There is no file at the path.
  case missing
  /// The file is larger than the limit asked for, so it was not read.
  case tooLarge
  /// The file could not be read, for the reason given.
  case failed(String)
}

/// Reads one small file whole, afresh on each call, or asks only whether one exists.
@MainActor
public protocol FileReader: AnyObject {
  /// The file at `path`, read whole when it holds at most `limit` bytes.
  func read(_ path: String, limit: Int) -> FileRead
  /// Whether anything is at `path` now, without reading it: the crash report page, which
  /// the page action opens only once it has been written.
  func exists(_ path: String) -> Bool
}
