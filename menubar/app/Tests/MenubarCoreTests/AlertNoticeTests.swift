import Foundation
import MenubarCore
import XCTest

final class AlertNoticeTests: XCTestCase {
  func testPermissionFilePathIsBesideWaitingFile() {
    let path = NotificationsPermissionFile.path(beside: "/tmp/state/waiting.json")
    XCTAssertEqual(path, "/tmp/state/app-notifications.json")
  }

  func testPermissionFileEncodesAllowedFlag() throws {
    let allowedObj =
      try JSONSerialization.jsonObject(
        with: NotificationsPermissionFile.encode(allowed: true)
      ) as? [String: Any]
    XCTAssertEqual(allowedObj?["allowed"] as? Bool, true)

    let deniedObj =
      try JSONSerialization.jsonObject(
        with: NotificationsPermissionFile.encode(allowed: false)
      ) as? [String: Any]
    XCTAssertEqual(deniedObj?["allowed"] as? Bool, false)
  }

  func testNoticePathIsBesideWaitingFile() {
    let path = AlertNotice.path(beside: "/tmp/state/waiting.json")
    XCTAssertEqual(path, "/tmp/state/alert-notice.json")
  }

  func testNoticeParsesValidJSON() {
    let message = "new: sample EXC_CRASH (0123456789ab)"
    let raw = Data(#"{"id":"abc123","title":"crashsieve","message":"\#(message)"}"#.utf8)
    let notice = AlertNotice.parse(raw)
    XCTAssertEqual(
      notice,
      AlertNotice(id: "abc123", title: "crashsieve", message: message)
    )
  }

  func testNoticeRejectsOversizedMalformedOrEmptyFields() {
    let oversized = Data(repeating: UInt8(ascii: " "), count: AlertNotice.maxBytes + 1)
    XCTAssertNil(AlertNotice.parse(oversized))
    XCTAssertNil(AlertNotice.parse(Data("not json".utf8)))
    XCTAssertNil(AlertNotice.parse(Data(#"{"id":"","title":"t","message":"m"}"#.utf8)))
    XCTAssertNil(AlertNotice.parse(Data(#"{"id":"1","title":"","message":"m"}"#.utf8)))
    XCTAssertNil(AlertNotice.parse(Data(#"{"id":"1","title":"t","message":""}"#.utf8)))
    XCTAssertNil(AlertNotice.parse(Data(#"{"id":"1","title":"t"}"#.utf8)))
  }

  func testAlertURLMatchesExactSchemeAndHostOnly() throws {
    XCTAssertTrue(AlertURL.isAlert(try XCTUnwrap(URL(string: "crashwarden://alert"))))
    XCTAssertTrue(AlertURL.isAlert(try XCTUnwrap(URL(string: "CRASHWARDEN://ALERT/"))))
    XCTAssertFalse(AlertURL.isAlert(try XCTUnwrap(URL(string: "https://alert"))))
    XCTAssertFalse(AlertURL.isAlert(try XCTUnwrap(URL(string: "crashwarden://other"))))
    XCTAssertFalse(AlertURL.isAlert(try XCTUnwrap(URL(string: "crashwarden://alert/extra"))))
    XCTAssertFalse(AlertURL.isAlert(try XCTUnwrap(URL(string: "crashwarden://alert?x=1"))))
    XCTAssertFalse(AlertURL.isAlert(try XCTUnwrap(URL(string: "crashwarden://alert#frag"))))
    XCTAssertFalse(AlertURL.isAlert(try XCTUnwrap(URL(string: "crashwarden://user@alert"))))
    XCTAssertFalse(AlertURL.isAlert(try XCTUnwrap(URL(string: "crashwarden://alert:80"))))
    XCTAssertTrue(AlertURL.matchesAlert(eventText: "crashwarden://alert"))
    XCTAssertFalse(AlertURL.matchesAlert(eventText: nil))
    XCTAssertFalse(AlertURL.matchesAlert(eventText: "not a url with spaces"))
  }
}
