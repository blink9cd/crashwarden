import Foundation
import Testing

@testable import MenubarCore

/// A settings file as install writes it, with `devicepull` and `menubar` as given (each its
/// JSON, or nil to leave the key out), any key replaced by `overrides`' raw JSON values,
/// and `extra`'s keys added, each with its raw JSON value.
private func settingsJSON(
  devicepull: String? = "\"/opt/sample/devicepull.py\"", menubar: String? = nil,
  overrides: [String: String] = [:], extra: KeyValuePairs<String, String> = [:]
) -> Data {
  var keys: [(String, String)] = [
    ("format", "1"), ("python", "\"/opt/sample/bin/python3\""),
    ("crashkeep", "\"/opt/sample/crashkeep.py\""),
    ("crashsieve", "\"/opt/sample/crashsieve.py\""),
    ("waiting_file", "\"/opt/sample/state/waiting.json\""),
    ("page_file", "\"/opt/sample/state/sweep.html\""),
  ]
  if let devicepull { keys.append(("devicepull", devicepull)) }
  if let menubar { keys.append(("menubar", menubar)) }
  keys += extra.map { ($0.key, $0.value) }
  let body = keys.compactMap { key, value -> String? in
    let raw = overrides[key] ?? value
    return raw.isEmpty ? nil : "\"\(key)\": \(raw)"
  }
  return Data("{\(body.joined(separator: ", "))}".utf8)
}

/// The error `data` is refused with, or nil when it parses.
private func refusal(_ data: Data) -> SettingsError? {
  guard case .failure(let error) = MenubarSettings.parse(data) else { return nil }
  return error
}

@Test func installsSettingsParse() throws {
  let settings = try MenubarSettings.parse(settingsJSON()).get()
  #expect(settings == Sample.settings())
  #expect(settings.python == "/opt/sample/bin/python3")
  #expect(settings.tools[.crashsieve] == "/opt/sample/crashsieve.py")
  #expect(settings.waitingFile == "/opt/sample/state/waiting.json")
  #expect(settings.pageFile == "/opt/sample/state/sweep.html")
}

@Test(arguments: [nil, "null"])
func devicepullAbsentOrNullMeansNoDevicepull(devicepull: String?) throws {
  let settings = try MenubarSettings.parse(settingsJSON(devicepull: devicepull)).get()
  #expect(settings == Sample.settingsWithoutDevicepull)
  #expect(settings.tools[.devicepull] == nil)
}

@Test func theMenubarKeyNamesTheAppsOwnScript() throws {
  let settings = try MenubarSettings.parse(settingsJSON(menubar: "\"/opt/sample/menubar.py\""))
    .get()
  #expect(settings == Sample.settings(menubar: true))
  #expect(settings.menubar == "/opt/sample/menubar.py")
}

@Test(arguments: [nil, "null"])
func menubarAbsentOrNullMeansNoMenubarSwitch(menubar: String?) throws {
  let settings = try MenubarSettings.parse(settingsJSON(menubar: menubar)).get()
  #expect(settings == Sample.settings())
  #expect(settings.menubar == nil)
}

@Test func aMenubarPathMustBeAbsoluteAndAString() {
  #expect(refusal(settingsJSON(menubar: "\"sample/menubar.py\"")) == .relativePath("menubar"))
  #expect(refusal(settingsJSON(menubar: "\"\"")) == .relativePath("menubar"))
  #expect(refusal(settingsJSON(menubar: "3")) == .malformed)
}

@Test func aFileOverTheCapIsRefusedUnread() {
  var data = settingsJSON()
  data.append(Data(repeating: 0x20, count: MenubarSettings.maxBytes))
  #expect(MenubarSettings.maxBytes == 64 * 1024)
  #expect(refusal(data) == .tooLarge)
  // At the cap exactly it is still read: trailing spaces are valid JSON.
  var atCap = settingsJSON()
  atCap.append(Data(repeating: 0x20, count: MenubarSettings.maxBytes - atCap.count))
  #expect(refusal(atCap) == nil)
}

@Test(arguments: ["", "[1, 2]", "not json", "{\"format\": 1}"])
func anythingButTheSettingsObjectIsMalformed(text: String) {
  #expect(refusal(Data(text.utf8)) == .malformed)
}

@Test(arguments: ["format", "python", "crashkeep", "crashsieve", "waiting_file", "page_file"])
func aMissingKeyIsMalformed(key: String) {
  // An empty override leaves the key out.
  #expect(refusal(settingsJSON(overrides: [key: ""])) == .malformed)
}

@Test(arguments: ["python", "crashkeep", "crashsieve", "waiting_file", "page_file", "devicepull"])
func aMistypedPathIsMalformed(key: String) {
  #expect(refusal(settingsJSON(overrides: [key: "3"])) == .malformed)
}

@Test func anotherFormatIsRefused() {
  #expect(refusal(settingsJSON(overrides: ["format": "2"])) == .unsupportedFormat(2))
}

@Test(arguments: ["python", "crashkeep", "crashsieve", "devicepull", "waiting_file", "page_file"])
func aRelativeOrEmptyPathIsRefused(key: String) {
  #expect(refusal(settingsJSON(overrides: [key: "\"sample/tool.py\""])) == .relativePath(key))
  #expect(refusal(settingsJSON(overrides: [key: "\"\""])) == .relativePath(key))
}

@Test func eachRefusalSaysWhatIsWrong() {
  #expect(SettingsError.tooLarge.description == "the settings file is over 64 KiB")
  #expect(SettingsError.malformed.description == "not the settings JSON")
  #expect(SettingsError.unsupportedFormat(2).description == "format 2 is not supported")
  #expect(SettingsError.relativePath("python").description == "python is not an absolute path")
}

@MainActor
@Test func loadingReadsTheFileThroughTheReaderUnderTheCap() {
  let files = FakeFileReader()
  files.files["/opt/sample/settings.json"] = .data(settingsJSON())
  #expect(
    SettingsLoad.read(path: "/opt/sample/settings.json", files: files) == .loaded(Sample.settings())
  )
  #expect(
    files.reads == [.init(path: "/opt/sample/settings.json", limit: MenubarSettings.maxBytes)])
}

@MainActor
@Test func loadingSaysWhyTheSettingsCannotBeUsed() {
  let files = FakeFileReader()
  let path = "/opt/sample/settings.json"
  #expect(SettingsLoad.read(path: path, files: files) == .failed(.missing))
  files.files[path] = .tooLarge
  #expect(
    SettingsLoad.read(path: path, files: files)
      == .failed(.invalid("the settings file is over 64 KiB")))
  files.files[path] = .failed("permission denied")
  #expect(
    SettingsLoad.read(path: path, files: files)
      == .failed(.invalid("permission denied")))
  files.files[path] = .data(Data("{}".utf8))
  #expect(SettingsLoad.read(path: path, files: files) == .failed(.invalid("not the settings JSON")))
}

/// One case of the settings vectors both readers share.
private struct SettingsVector: Decodable {
  let name: String
  let text: String
  let accepted: Bool
}

/// The shared vectors file's shape.
private struct SettingsVectors: Decodable {
  let vectors: [SettingsVector]
}

/// The vectors in the menu-bar folder's `tests/settings_vectors.json`, four folders above
/// this test file, which the Python suite reads too.
private func sharedVectors() throws -> [SettingsVector] {
  var url = URL(fileURLWithPath: #filePath)
  for _ in 0..<4 { url = url.deletingLastPathComponent() }
  let file = url.appendingPathComponent("tests").appendingPathComponent("settings_vectors.json")
  return try JSONDecoder().decode(SettingsVectors.self, from: Data(contentsOf: file)).vectors
}

@Test func theSharedVectorsReadAsPythonReadsThem() throws {
  let vectors = try sharedVectors()
  #expect(vectors.count > 10)
  for vector in vectors {
    let refused = refusal(Data(vector.text.utf8)) != nil
    #expect(refused == !vector.accepted, "\(vector.name)")
  }
}

@Test(arguments: ["1.0", "1e0", "1E0", "-0", "1.5"])
func theFormatMustBeTheIntegerTokenOne(token: String) {
  // JSONDecoder reads 1.0 and 1e0 as the Int 1; Python reads them as floats and refuses.
  #expect(refusal(settingsJSON(overrides: ["format": token])) == .malformed)
}

@Test(arguments: ["python", "pyth\\u006fn"])
func aKeyGivenTwiceIsRefusedWhicheverCopyWouldWin(key: String) {
  // JSONDecoder keeps the first copy and Python's reader the last, so neither may win.
  let twice = settingsJSON(extra: [key: "\"/opt/other/bin/python3\""])
  #expect(refusal(twice) == .duplicateKey)
}

@Test(arguments: ["python", "crashkeep", "crashsieve", "waiting_file", "page_file", "devicepull"])
func aNulInAPathIsRefused(key: String) {
  // posix_spawn would stop at the NUL and run the path's prefix.
  let data = settingsJSON(overrides: [key: "\"/opt/sample/x\\u0000y\""])
  #expect(refusal(data) == .nulCharacter(key))
}

@Test func aNulInTheMenubarPathIsRefused() {
  let data = settingsJSON(menubar: "\"/opt/sample/menubar.py\\u0000x\"")
  #expect(refusal(data) == .nulCharacter("menubar"))
}

@Test func theRequirementIsOptionalText() throws {
  let pinned = try MenubarSettings.parse(
    settingsJSON(extra: ["requirement": "\"identifier \\\"local.sample.app\\\"\""])
  ).get()
  #expect(pinned.requirement == "identifier \"local.sample.app\"")
  #expect(try MenubarSettings.parse(settingsJSON()).get().requirement == nil)
  let null = try MenubarSettings.parse(settingsJSON(extra: ["requirement": "null"])).get()
  #expect(null == Sample.settings())
  #expect(refusal(settingsJSON(extra: ["requirement": "\"\""])) == .emptyText("requirement"))
  #expect(refusal(settingsJSON(extra: ["requirement": "3"])) == .malformed)
  #expect(
    refusal(settingsJSON(extra: ["requirement": "\"x\\u0000\""])) == .nulCharacter("requirement"))
}

@Test func theNewRefusalsSayWhatIsWrong() {
  #expect(SettingsError.duplicateKey.description == "the settings name a key twice")
  #expect(SettingsError.nulCharacter("python").description == "python holds a NUL character")
  #expect(SettingsError.emptyText("requirement").description == "requirement is not text")
}

@Test(arguments: [
  "", " ", "{", "[", "[1", "[1 2]", "{\"a\" 1}", "{\"a\": 1 2}", "{1: 2}", "{\"a", "\"a",
  "{\"a\": }", "[1,]", "{} x", "\u{FEFF}{}",
])
func theScanRefusesWhatIsNotOnePlainJSONValue(text: String) {
  #expect(SettingsScan.read(Data(text.utf8)) == .notPlain)
}

@Test(arguments: ["{\"a\": 1, \"a\": 2}", "[{\"b\": {\"a\": 1, \"\\u0061\": 2}}]"])
func theScanFindsAKeyGivenTwiceAtAnyDepth(text: String) {
  #expect(SettingsScan.read(Data(text.utf8)) == .repeatedKey)
}

@Test func theScanWalksNestingAndKeepsTheTopLevelFormatToken() {
  let text = " {\"x\": [[], {}, [{\"format\": 2}], \"a\\\"b\"], \"format\" : 1.0 } "
  #expect(SettingsScan.read(Data(text.utf8)) == .plain(formatToken: "1.0"))
  #expect(SettingsScan.read(Data("[1, true, null]".utf8)) == .plain(formatToken: nil))
}

/// `depth` arrays, each the only value of the one around it.
private func nestedArrays(_ depth: Int) -> Data {
  Data((String(repeating: "[", count: depth) + String(repeating: "]", count: depth)).utf8)
}

@Test func theScanStopsPastItsDepth() {
  #expect(SettingsScan.read(nestedArrays(SettingsScan.maxDepth + 1)) == .notPlain)
  #expect(SettingsScan.read(nestedArrays(SettingsScan.maxDepth)) == .plain(formatToken: nil))
}
