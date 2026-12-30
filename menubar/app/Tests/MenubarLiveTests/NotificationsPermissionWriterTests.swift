import Foundation
import MenubarCore
import MenubarLive
import XCTest

final class NotificationsPermissionWriterTests: XCTestCase {
  func testWritesPermissionFileAtomicallyWithMode0600() throws {
    let tempDir = FileManager.default.temporaryDirectory
      .appendingPathComponent("crashwarden-notify-test-\(UUID().uuidString)", isDirectory: true)
    defer { try? FileManager.default.removeItem(at: tempDir) }
    let nested = tempDir.appendingPathComponent("state/app-notifications.json").path

    try NotificationsPermissionWriter.write(allowed: true, to: nested)
    let first = try Data(contentsOf: URL(fileURLWithPath: nested))
    XCTAssertEqual(first, NotificationsPermissionFile.encode(allowed: true))
    var info = stat()
    XCTAssertEqual(stat(nested, &info), 0)
    XCTAssertEqual(info.st_mode & 0o777, 0o600)

    try NotificationsPermissionWriter.write(allowed: false, to: nested)
    let second = try Data(contentsOf: URL(fileURLWithPath: nested))
    XCTAssertEqual(second, NotificationsPermissionFile.encode(allowed: false))
  }

  @MainActor
  func testSyncPermissionHealsModeSymlinkAndTamperedPayload() async throws {
    let tempDir = FileManager.default.temporaryDirectory
      .appendingPathComponent("crashwarden-notify-heal-\(UUID().uuidString)", isDirectory: true)
    defer { try? FileManager.default.removeItem(at: tempDir) }
    let permissionPath = tempDir.appendingPathComponent("state/app-notifications.json").path
    let noticePath = tempDir.appendingPathComponent("state/alert-notice.json").path
    let expected = NotificationsPermissionFile.encode(allowed: false)

    let notifier = Notifier()
    notifier.configure(permissionFile: permissionPath, noticeFile: noticePath)

    // First sync writes the initial 0600 file and caches lastWrittenAllowed = false.
    await notifier.syncPermission()
    var info = stat()
    XCTAssertEqual(lstat(permissionPath, &info), 0)
    XCTAssertEqual(info.st_mode & S_IFMT, S_IFREG)
    XCTAssertEqual(info.st_mode & 0o777, 0o600)
    XCTAssertEqual(try Data(contentsOf: URL(fileURLWithPath: permissionPath)), expected)
    let initialInode = info.st_ino

    // A second sync with an intact file skips redundant rewrites.
    await notifier.syncPermission()
    XCTAssertEqual(lstat(permissionPath, &info), 0)
    XCTAssertEqual(info.st_ino, initialInode)

    // Broadening permissions to 0644 is detected and healed back to 0600.
    XCTAssertEqual(chmod(permissionPath, 0o644), 0)
    await notifier.syncPermission()
    XCTAssertEqual(lstat(permissionPath, &info), 0)
    XCTAssertEqual(info.st_mode & S_IFMT, S_IFREG)
    XCTAssertEqual(info.st_mode & 0o777, 0o600)

    // Replacing the file with a symlink to a valid 0600 target is healed without modifying target.
    let targetPath = tempDir.appendingPathComponent("external-target.json").path
    try NotificationsPermissionWriter.write(allowed: false, to: targetPath)
    try FileManager.default.removeItem(atPath: permissionPath)
    try FileManager.default.createSymbolicLink(
      atPath: permissionPath, withDestinationPath: targetPath)
    await notifier.syncPermission()
    XCTAssertEqual(lstat(permissionPath, &info), 0)
    XCTAssertEqual(info.st_mode & S_IFMT, S_IFREG)
    XCTAssertEqual(info.st_mode & 0o777, 0o600)
    XCTAssertEqual(try Data(contentsOf: URL(fileURLWithPath: permissionPath)), expected)

    // Tampering with the payload while keeping 0600 mode is detected and healed.
    try NotificationsPermissionWriter.write(allowed: true, to: permissionPath)
    await notifier.syncPermission()
    XCTAssertEqual(lstat(permissionPath, &info), 0)
    XCTAssertEqual(info.st_mode & 0o777, 0o600)
    XCTAssertEqual(try Data(contentsOf: URL(fileURLWithPath: permissionPath)), expected)
  }
}
