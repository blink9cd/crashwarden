// Native notifications: permission sync, alert-notice reading, posting, and click routing.
//
// Excluded from coverage as a real-host seam: it only hands MenubarCore's parsed alert
// notice to UNUserNotificationCenter, syncs the permission file on disk, and routes a
// click to the triage window. Encoding, parsing, and URL matching are MenubarCore's
// (`AlertNotice`, `NotificationsPermissionFile`, `AlertURL`), tested there.
import Darwin
import Foundation
import MenubarCore
@preconcurrency import UserNotifications
import os

/// Posts crashsieve alerts via `UNUserNotificationCenter` and routes clicks to the triage
/// window.
///
/// Permission is requested once at startup and synced atomically (`0600`) to
/// `app-notifications.json` in crashsieve's state folder. crashsieve hands an alert to
/// the app only when that file reads `{"allowed": true}` and stays silent otherwise,
/// never falling back to `osascript`.
@MainActor
public final class Notifier: NSObject, UNUserNotificationCenterDelegate {
  /// The log for notification hand-off events.
  private static let log = Logger(subsystem: Layout.bundleID, category: "notifications")
  /// The notification options requested on first launch.
  private static let requestedOptions: UNAuthorizationOptions = [.alert, .sound]

  /// The center, or nil when running outside an app bundle where it is unavailable.
  private let center: UNUserNotificationCenter?
  /// The path to `app-notifications.json`, once configured.
  private var permissionFile: String?
  /// The path to `alert-notice.json`, once configured.
  private var noticeFile: String?
  /// The last written permission boolean, to avoid redundant disk writes.
  private var lastWrittenAllowed: Bool?
  /// Notice identifiers currently in flight to `UNUserNotificationCenter.add(_:)`.
  private var inFlightIDs: Set<String> = []
  /// The last notice identifier successfully posted, to avoid duplicate banners.
  private var lastSucceededID: String?
  /// Whether `start()` has already begun, so repeated calls are ignored.
  private var starting = false
  /// Whether `start()` has finished initial authorization and permission sync.
  private var started = false
  /// Whether `postLatestNotice()` was called before `start()` finished setup.
  private var pendingNotice = false
  /// Reader enforcing user ownership and `O_NOFOLLOW` on `alert-notice.json`.
  private let reader: LocalFileReader

  /// Called on the main actor when the user clicks a posted notification.
  public var onOpen: (@MainActor () -> Void)?

  /// Create a notifier; skips `UNUserNotificationCenter.current()` when unbundled.
  public override init() {
    let inAppBundle =
      Bundle.main.bundleURL.pathExtension == "app" && Bundle.main.bundleIdentifier != nil
    center = inAppBundle ? UNUserNotificationCenter.current() : nil
    reader = LocalFileReader(ownedOnly: true)
    super.init()
    center?.delegate = self
  }

  /// Configure state paths synchronously so cold-launch URL events see them immediately.
  public func configure(permissionFile: String, noticeFile: String) {
    guard self.permissionFile == nil else { return }
    self.permissionFile = permissionFile
    self.noticeFile = noticeFile
  }

  /// Request authorization once, sync `app-notifications.json`, and drain any alert
  /// received while startup was in flight.
  public func start() async {
    guard permissionFile != nil, noticeFile != nil, !starting else { return }
    starting = true
    if let center {
      await requestAuthorization(on: center)
    }
    await syncPermission()
    started = true
    if pendingNotice {
      pendingNotice = false
      await postLatestNotice()
    }
  }

  /// Query the live notification authorization status and write `app-notifications.json`
  /// atomically when the effective boolean changed.
  public func syncPermission() async {
    guard let permissionFile else { return }
    var allowed = false
    if let center {
      let status = await center.notificationSettings().authorizationStatus
      allowed = (status == .authorized || status == .provisional)
    }
    writePermission(allowed, to: permissionFile)
  }

  /// Read `alert-notice.json` and post it as a native notification when valid and new.
  public func postLatestNotice() async {
    guard let center, let noticeFile else { return }
    guard started else {
      pendingNotice = true
      return
    }
    guard case .data(let data) = reader.read(noticeFile, limit: AlertNotice.maxBytes),
      let notice = AlertNotice.parse(data)
    else {
      Self.log.error("Alert notice could not be read or parsed")
      return
    }
    guard notice.id != lastSucceededID, !inFlightIDs.contains(notice.id) else { return }
    inFlightIDs.insert(notice.id)
    defer { inFlightIDs.remove(notice.id) }
    let content = UNMutableNotificationContent()
    content.title = notice.title
    content.body = notice.message
    content.sound = .default
    let request = UNNotificationRequest(identifier: notice.id, content: content, trigger: nil)
    do {
      try await center.add(request)
      lastSucceededID = notice.id
      Self.log.notice("Posted alert notification \(notice.id, privacy: .public)")
    } catch {
      let code = (error as NSError).code
      Self.log.error("Failed to post alert notification: code \(code, privacy: .public)")
    }
  }

  /// Request `[.alert, .sound]` authorization once; refusal is a normal user choice.
  private func requestAuthorization(on center: UNUserNotificationCenter) async {
    do {
      let granted = try await center.requestAuthorization(options: Self.requestedOptions)
      Self.log.notice("Notification authorization answered: granted \(granted, privacy: .public)")
    } catch {
      let code = (error as NSError).code
      Self.log.error("Notification authorization failed: code \(code, privacy: .public)")
    }
  }

  /// Whether `path` is a regular, user-owned `0600` file whose bytes match the encoded
  /// `allowed` payload, opened without following symlinks.
  private static func hasExpectedPermission(_ allowed: Bool, at path: String) -> Bool {
    let expected = NotificationsPermissionFile.encode(allowed: allowed)
    let descriptor = Darwin.open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard descriptor >= 0 else { return false }
    defer { _ = Darwin.close(descriptor) }
    var info = stat()
    guard Darwin.fstat(descriptor, &info) == 0,
      (info.st_mode & S_IFMT) == S_IFREG,
      info.st_uid == Darwin.getuid(),
      (info.st_mode & 0o777) == 0o600,
      info.st_size == expected.count
    else { return false }
    var kept = Data()
    var buffer = [UInt8](repeating: 0, count: 256)
    while true {
      let count = Darwin.read(descriptor, &buffer, buffer.count)
      if count < 0 {
        if errno == EINTR { continue }
        return false
      }
      if count == 0 { return kept == expected }
      kept.append(contentsOf: buffer[0..<count])
      if kept.count > expected.count { return false }
    }
  }

  /// Atomically write `allowed` (`0600`) to `path` unless `path` is already a regular,
  /// user-owned `0600` file with the exact encoded payload.
  private func writePermission(_ allowed: Bool, to path: String) {
    if allowed == lastWrittenAllowed, Self.hasExpectedPermission(allowed, at: path) {
      return
    }
    do {
      try NotificationsPermissionWriter.write(allowed: allowed, to: path)
      lastWrittenAllowed = allowed
    } catch {
      Self.log.error(
        "Failed to write notification permission file: \(error.localizedDescription, privacy: .private)"
      )
    }
  }

  /// Show the banner and play the sound even while the app is active.
  public nonisolated func userNotificationCenter(
    _ center: UNUserNotificationCenter, willPresent notification: UNNotification
  ) async -> UNNotificationPresentationOptions {
    [.banner, .list, .sound]
  }

  /// Open the triage window when the user clicks the notification.
  public nonisolated func userNotificationCenter(
    _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse
  ) async {
    await MainActor.run { onOpen?() }
  }
}

/// Atomic `0600` writer for `app-notifications.json`.
public enum NotificationsPermissionWriter {
  /// Folder mode when creating a missing parent directory.
  private static let folderMode = 0o700

  /// Write `{"allowed": <allowed>}` to `path` atomically with mode `0600`.
  public static func write(allowed: Bool, to path: String) throws {
    let targetURL = URL(fileURLWithPath: path)
    let folder = targetURL.deletingLastPathComponent().path
    if !FileManager.default.fileExists(atPath: folder) {
      try FileManager.default.createDirectory(
        atPath: folder, withIntermediateDirectories: true,
        attributes: [.posixPermissions: folderMode])
    }
    let payload = NotificationsPermissionFile.encode(allowed: allowed)
    let template = "\(folder)/.app-notifications.XXXXXX"
    var buffer = Array(template.utf8CString)
    let descriptor = mkstemp(&buffer)
    guard descriptor >= 0 else {
      throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
    }
    let tempPath: String = buffer.withUnsafeBufferPointer { ptr in
      guard let base = ptr.baseAddress else { return "" }
      return String(cString: base)
    }
    var writeError = writeAll(payload, to: descriptor)
    if writeError == nil, Darwin.fchmod(descriptor, S_IRUSR | S_IWUSR) != 0 {
      writeError = NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
    }
    if writeError == nil, Darwin.fsync(descriptor) != 0 {
      writeError = NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
    }
    if Darwin.close(descriptor) != 0, writeError == nil {
      writeError = NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
    }
    if let writeError {
      _ = Darwin.unlink(tempPath)
      throw writeError
    }
    if Darwin.rename(tempPath, path) != 0 {
      let code = Int(errno)
      _ = Darwin.unlink(tempPath)
      throw NSError(domain: NSPOSIXErrorDomain, code: code)
    }
  }

  /// Write every byte of `payload` to `descriptor`, retrying on `EINTR`.
  private static func writeAll(_ payload: Data, to descriptor: Int32) -> Error? {
    payload.withUnsafeBytes { raw in
      guard let base = raw.baseAddress else { return nil }
      var remaining = raw.count
      var offset = 0
      while remaining > 0 {
        let written = Darwin.write(descriptor, base.advanced(by: offset), remaining)
        if written < 0 {
          if errno == EINTR { continue }
          return NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
        }
        offset += written
        remaining -= written
      }
      return nil
    }
  }
}
