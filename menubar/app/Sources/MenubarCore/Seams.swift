import Foundation

// The seams between the tested core and the real host. The live layer implements each
// over a process, a file, or the run loop; the tests implement each with a fake.

/// A handle to scheduled or running work; canceling it stops the work.
@MainActor
public protocol Cancellable: AnyObject {
  /// Stop the work. Canceling twice is harmless.
  func cancel()
}

/// The time, and timers on it. Named apart from the standard library's `Clock` protocol so
/// a file importing both reads unambiguously.
@MainActor
public protocol MenubarClock: AnyObject {
  /// Seconds on a monotonic clock: only differences between readings mean anything.
  var now: Double { get }
  /// Run `body` every `seconds` until canceled, first after one period.
  func repeating(every seconds: Double, _ body: @escaping @MainActor () -> Void)
    -> any Cancellable
  /// Run `body` once, `seconds` from now, unless canceled first.
  func once(after seconds: Double, _ body: @escaping @MainActor () -> Void) -> any Cancellable
}

/// One program to run: its path, its arguments, and how long it may take.
public struct Command: Equatable, Sendable {
  /// The program's absolute path.
  public let executable: String
  /// Its arguments, without the program itself.
  public let arguments: [String]
  /// How long it may run before it is stopped and counted as timed out.
  public let timeoutSeconds: Double

  /// A command running `executable` with `arguments`, stopped after `timeoutSeconds`.
  public init(executable: String, arguments: [String], timeoutSeconds: Double) {
    self.executable = executable
    self.arguments = arguments
    self.timeoutSeconds = timeoutSeconds
  }
}

/// How a command ended.
public enum CommandOutcome: Equatable, Sendable {
  /// It exited with `code`, having written `output` to standard output.
  case exited(code: Int32, output: Data)
  /// It ran past its timeout and was stopped.
  case timedOut
  /// It never started, for the reason given.
  case couldNotStart(String)
}

/// Runs commands off the main thread and reports each outcome on it.
@MainActor
public protocol CommandRunner: AnyObject {
  /// Run `command`, then call `done` once on the main actor with how it ended.
  func run(_ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void)
}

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

/// Reads one small file whole, afresh on each call.
@MainActor
public protocol FileReader: AnyObject {
  /// The file at `path`, read whole when it holds at most `limit` bytes.
  func read(_ path: String, limit: Int) -> FileRead
}
