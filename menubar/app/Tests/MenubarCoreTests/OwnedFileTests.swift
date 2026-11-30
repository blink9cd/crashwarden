import Foundation
import Testing

@testable import MenubarCore

/// An invented user id, and another one.
private let user: UInt32 = 4242
private let someoneElse: UInt32 = 4343

@Test func aFileTheUserOwnsAndAloneMayWriteIsAccepted() {
  for mode: UInt16 in [0o600, 0o644, 0o400, 0o755] {
    #expect(OwnedFile.refusal(owner: user, mode: S_IFREG | mode, user: user) == nil)
  }
}

@Test func aFileSomeoneElseOwnsIsRefused() {
  #expect(
    OwnedFile.refusal(owner: someoneElse, mode: S_IFREG | 0o600, user: user)
      == MenuText.notOwnedByYou)
  #expect(OwnedFile.refusal(owner: 0, mode: S_IFREG | 0o600, user: user) == MenuText.notOwnedByYou)
}

@Test(arguments: [UInt16(0o620), 0o602, 0o622, 0o666, 0o777])
func aFileTheGroupOrOthersMayWriteIsRefused(mode: UInt16) {
  #expect(
    OwnedFile.refusal(owner: user, mode: S_IFREG | mode, user: user) == MenuText.writableByOthers)
}

@Test func ownershipIsJudgedBeforeTheMode() {
  #expect(
    OwnedFile.refusal(owner: someoneElse, mode: S_IFREG | 0o666, user: user)
      == MenuText.notOwnedByYou)
}

@Test func anOpenRefusedForALinkSaysSo() {
  // O_NOFOLLOW refuses a link in the final place with ELOOP.
  #expect(OwnedFile.openRefusal(errno: ELOOP) == MenuText.isLink)
}

@Test(arguments: [ENOENT, EACCES, EISDIR])
func anyOtherOpenFailureIsLeftToTheReader(code: Int32) {
  #expect(OwnedFile.openRefusal(errno: code) == nil)
}
