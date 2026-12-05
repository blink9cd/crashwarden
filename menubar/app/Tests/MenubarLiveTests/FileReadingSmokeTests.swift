import Foundation
import MenubarCore
import Testing

@testable import MenubarLive

// The live file reader at its file-system boundary, over a temporary folder of the test's
// own. Nothing here reads or writes outside that folder.

/// A temporary folder, removed when the test ends.
private struct Scratch: ~Copyable {
  let folder: URL

  init() throws {
    folder = FileManager.default.temporaryDirectory
      .appendingPathComponent("menubar-read-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  }

  deinit {
    try? FileManager.default.removeItem(at: folder)
  }

  /// The path of `name` in the folder, written with `data` when given.
  func path(_ name: String, data: Data? = nil) throws -> String {
    let file = folder.appendingPathComponent(name)
    if let data { try data.write(to: file) }
    return file.path
  }
}

@MainActor
@Test func aSmallFileIsReadWhole() throws {
  let scratch = try Scratch()
  let path = try scratch.path("waiting.json", data: Data("{\"format\": 1}".utf8))
  #expect(LocalFileReader().read(path, limit: 64) == .data(Data("{\"format\": 1}".utf8)))
}

@MainActor
@Test func aFileAtTheLimitIsReadAndOnePastItIsNot() throws {
  let scratch = try Scratch()
  let atLimit = try scratch.path("at.json", data: Data(repeating: 0x20, count: 16))
  let over = try scratch.path("over.json", data: Data(repeating: 0x20, count: 17))
  #expect(LocalFileReader().read(atLimit, limit: 16) == .data(Data(repeating: 0x20, count: 16)))
  #expect(LocalFileReader().read(over, limit: 16) == .tooLarge)
}

@MainActor
@Test func aMissingFileReadsAsMissing() throws {
  let scratch = try Scratch()
  #expect(LocalFileReader().read(try scratch.path("absent.json"), limit: 64) == .missing)
}

@MainActor
@Test func aFolderIsNotARegularFile() throws {
  let scratch = try Scratch()
  #expect(
    LocalFileReader().read(scratch.folder.path, limit: 64) == .failed(MenuText.notRegularFile))
}

@MainActor
@Test func anUnreadableFileGivesTheSystemsReason() throws {
  let scratch = try Scratch()
  let path = try scratch.path("locked.json", data: Data("{}".utf8))
  try FileManager.default.setAttributes([.posixPermissions: 0o000], ofItemAtPath: path)
  defer { try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path) }
  guard case .failed(let reason) = LocalFileReader().read(path, limit: 64) else {
    Issue.record("expected a failure for a file without read permission")
    return
  }
  #expect(!reason.isEmpty)
}

@MainActor
@Test func theOwnedReaderReadsTheUsersOwnFile() throws {
  let scratch = try Scratch()
  let path = try scratch.path("settings.json", data: Data("{}".utf8))
  try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path)
  #expect(LocalFileReader(ownedOnly: true).read(path, limit: 64) == .data(Data("{}".utf8)))
}

@MainActor
@Test func theOwnedReaderRefusesALinkThePlainReaderFollows() throws {
  let scratch = try Scratch()
  let target = try scratch.path("elsewhere.json", data: Data("{}".utf8))
  let link = try scratch.path("settings.json")
  try FileManager.default.createSymbolicLink(atPath: link, withDestinationPath: target)
  #expect(LocalFileReader(ownedOnly: true).read(link, limit: 64) == .failed(MenuText.isLink))
  #expect(LocalFileReader().read(link, limit: 64) == .data(Data("{}".utf8)))
}

@MainActor
@Test func theOwnedReaderRefusesAFileOthersMayWrite() throws {
  let scratch = try Scratch()
  let path = try scratch.path("settings.json", data: Data("{}".utf8))
  try FileManager.default.setAttributes([.posixPermissions: 0o620], ofItemAtPath: path)
  #expect(
    LocalFileReader(ownedOnly: true).read(path, limit: 64) == .failed(MenuText.writableByOthers))
}

@MainActor
@Test func aFileExistsOnceWrittenAndNotBefore() throws {
  let scratch = try Scratch()
  let absent = try scratch.path("sweep.html")
  #expect(!LocalFileReader().exists(absent))
  let written = try scratch.path("sweep.html", data: Data("<html></html>".utf8))
  #expect(LocalFileReader().exists(written))
}
