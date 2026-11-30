import Foundation

/// The judgment on a file the app trusts to name what it runs: the settings file, whose
/// interpreter and scripts the app executes. The live reader opens it without following a
/// link and asks here what the open and the descriptor's owner and mode say; install and
/// `menubar.py status` refuse a linked settings file the same way.
public enum OwnedFile {
  /// The mode bits that let the group or others write a file.
  public static let groupOrOtherWrite: UInt16 = UInt16(S_IWGRP | S_IWOTH)

  /// Why opening the file failed with `code` refuses it, or nil when the failure is the
  /// reader's ordinary kind (missing, unreadable). `O_NOFOLLOW` fails with `ELOOP` when
  /// the final place holds a link.
  public static func openRefusal(errno code: Int32) -> String? {
    code == ELOOP ? MenuText.isLink : nil
  }

  /// Why a file owned by `owner` with `mode` is refused for `user`, or nil when `user`
  /// owns it and neither the group nor others may write it. Ownership is judged first:
  /// another user's file is refused whatever its mode.
  public static func refusal(owner: UInt32, mode: UInt16, user: UInt32) -> String? {
    guard owner == user else { return MenuText.notOwnedByYou }
    guard mode & groupOrOtherWrite == 0 else { return MenuText.writableByOthers }
    return nil
  }
}
