import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

private let fullBundledRuntimeJSON = """
  {
    "formula": "crashwarden",
    "python_rel": "libexec/venv/bin/python",
    "script_rel": "libexec/menubar/menubar.py",
    "scripts": {
      "crashkeep": "libexec/crashkeep/crashkeep.py",
      "crashsieve": "libexec/crashsieve/crashsieve.py",
      "devicepull": "libexec/devicepull/devicepull.py"
    }
  }
  """

private func emptyLookup(stateHome: String? = nil) -> MenubarSettings.HomebrewLookup {
  MenubarSettings.HomebrewLookup(
    home: "/var/tmp/example",
    stateHome: stateHome,
    probes: HomebrewProbes(
      isDirectory: { _ in false },
      fileExists: { _ in false },
      isExecutable: { _ in false }
    )
  )
}

private func fullLookup(stateHome: String? = nil) -> MenubarSettings.HomebrewLookup {
  let prefix = "/opt/homebrew/opt/crashwarden"
  let dirs: Set<String> = [prefix]
  let files: Set<String> = [
    "\(prefix)/libexec/menubar/menubar.py",
    "\(prefix)/libexec/crashkeep/crashkeep.py",
    "\(prefix)/libexec/crashsieve/crashsieve.py",
    "\(prefix)/libexec/devicepull/devicepull.py",
  ]
  let execs: Set<String> = ["\(prefix)/libexec/venv/bin/python"]
  return MenubarSettings.HomebrewLookup(
    home: "/var/tmp/example",
    stateHome: stateHome,
    inheritedPath: "/usr/bin:/bin",
    probes: HomebrewProbes(
      isDirectory: { dirs.contains($0) },
      fileExists: { files.contains($0) },
      isExecutable: { execs.contains($0) }
    )
  )
}

@Test @MainActor func readWithFallbackPrefersSettingsJsonOverBundledRuntime() {
  let files = FakeFileReader()
  let path = "/var/tmp/example/settings.json"
  files.files[path] = .data(
    Data(
      """
      {
        "format": 1,
        "python": "/opt/sample/bin/python3",
        "crashkeep": "/opt/sample/crashkeep.py",
        "crashsieve": "/opt/sample/crashsieve.py",
        "devicepull": "/opt/sample/devicepull.py",
        "waiting_file": "/opt/sample/state/waiting.json",
        "page_file": "/opt/sample/state/sweep.html"
      }
      """.utf8))
  var bundledRead = false
  let result = SettingsLoad.readWithFallback(
    path: path,
    files: files,
    readBundledRuntime: {
      bundledRead = true
      return .missing
    },
    lookup: emptyLookup()
  )
  #expect(!bundledRead)
  #expect(result.load == .loaded(Sample.settings()))
  #expect(result.path == nil)
}

@Test @MainActor func readWithFallbackResolvesBundledRuntimeWithCustomStateHome() {
  let files = FakeFileReader()
  let prefix = "/opt/homebrew/opt/crashwarden"
  let result = SettingsLoad.readWithFallback(
    path: "/var/tmp/example/missing.json",
    files: files,
    readBundledRuntime: { .data(Data(fullBundledRuntimeJSON.utf8)) },
    lookup: fullLookup(stateHome: "/var/tmp/xdg-state")
  )
  #expect(result.path == "\(prefix)/bin:/opt/homebrew/bin:/usr/bin:/bin")
  if case .loaded(let settings) = result.load {
    #expect(settings.python == "\(prefix)/libexec/venv/bin/python")
    #expect(settings.menubar == "\(prefix)/libexec/menubar/menubar.py")
    #expect(settings.tools[.crashkeep] == "\(prefix)/libexec/crashkeep/crashkeep.py")
    #expect(settings.tools[.crashsieve] == "\(prefix)/libexec/crashsieve/crashsieve.py")
    #expect(settings.tools[.devicepull] == "\(prefix)/libexec/devicepull/devicepull.py")
    #expect(settings.waitingFile == "/var/tmp/xdg-state/crashwarden/waiting.json")
    #expect(settings.pageFile == "/var/tmp/xdg-state/crashwarden/sweep.html")
  } else {
    Issue.record("expected loaded settings from bundled runtime")
  }
}

@Test @MainActor func readWithFallbackUsesDefaultStateHomeWhenUnsetOrInvalid() {
  let files = FakeFileReader()
  for invalidStateHome in [nil, "", "relative/state", "/var/tmp/bad\u{0}state"] {
    let result = SettingsLoad.readWithFallback(
      path: "/var/tmp/example/missing.json",
      files: files,
      readBundledRuntime: { .data(Data(fullBundledRuntimeJSON.utf8)) },
      lookup: fullLookup(stateHome: invalidStateHome)
    )
    if case .loaded(let settings) = result.load {
      #expect(settings.waitingFile == "/var/tmp/example/.local/state/crashwarden/waiting.json")
    } else {
      Issue.record("expected default state path for \(String(describing: invalidStateHome))")
    }
  }
}

@Test @MainActor func readWithFallbackReportsBundledRuntimeFileReadProblems() {
  let files = FakeFileReader()
  let missingPath = "/var/tmp/example/missing.json"

  let missing = SettingsLoad.readWithFallback(
    path: missingPath,
    files: files,
    readBundledRuntime: { .missing },
    lookup: emptyLookup()
  )
  #expect(missing.load == .failed(.missing))

  let tooLarge = SettingsLoad.readWithFallback(
    path: missingPath,
    files: files,
    readBundledRuntime: { .tooLarge },
    lookup: emptyLookup()
  )
  #expect(tooLarge.load == .failed(.invalid(SettingsError.tooLarge.description)))

  let unreadable = SettingsLoad.readWithFallback(
    path: missingPath,
    files: files,
    readBundledRuntime: { .failed("denied") },
    lookup: emptyLookup()
  )
  #expect(unreadable.load == .failed(.invalid("denied")))
}

@Test @MainActor func readWithFallbackReportsDecodeResolveAndMissingToolProblems() {
  let files = FakeFileReader()
  let missingPath = "/var/tmp/example/missing.json"

  let malformed = SettingsLoad.readWithFallback(
    path: missingPath,
    files: files,
    readBundledRuntime: { .data(Data("{".utf8)) },
    lookup: emptyLookup()
  )
  #expect(malformed.load == .failed(.invalid(HomebrewRuntimeError.malformed.description)))

  let incompleteJSON = """
    {
      "formula": "crashwarden",
      "python_rel": "libexec/venv/bin/python",
      "script_rel": "libexec/menubar/menubar.py"
    }
    """
  let incomplete = SettingsLoad.readWithFallback(
    path: missingPath,
    files: files,
    readBundledRuntime: { .data(Data(incompleteJSON.utf8)) },
    lookup: fullLookup()
  )
  #expect(
    incomplete.load
      == .failed(.invalid("bundled homebrew runtime missing crashkeep or crashsieve script")))

  let missingFormula = SettingsLoad.readWithFallback(
    path: missingPath,
    files: files,
    readBundledRuntime: { .data(Data(incompleteJSON.utf8)) },
    lookup: emptyLookup()
  )
  if case .failed(.invalid(let text)) = missingFormula.load {
    #expect(text.contains("brew install crashwarden"))
  } else {
    Issue.record("expected missing formula failure")
  }
}
