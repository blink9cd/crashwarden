// Interactive triage window powered by PageAppLive: loads the bundled `page-app.json` and
// `web/` folder, manages Dock activation policy through `PageWindowState`, and stops any
// running backend action when the app quits.
//
// Excluded from coverage as a real-host AppKit/WebKit/Security seam.
import AppKit
import CryptoKit
import Foundation
import MenubarCore
import MenubarKitCore
import MenubarKitViews
import PageAppCore
import PageAppLive
import Security

/// The bundled triage app, admitted: its settings, its `web/` folder, and the folder its
/// request files go in.
struct BundledApp {
  let settings: AppSettings
  let webRoot: URL
  let requestFolder: URL
}

/// Owns the single interactive `PageWindow` for Crashwarden triage.
@MainActor
public final class TriageWindowController: NSObject, NSWindowDelegate {
  /// The host's menu event telling the page to open its Devices panel and look for devices.
  static let addDeviceItem = "add-device"

  /// The triage window, once first opened.
  private(set) var page: PageWindow?
  private var bridge: BridgeHandler?
  private var windowState = PageWindowState()
  private let setDockPolicy: ActivationPolicySetter
  /// A test's own app in place of the bundled one; nil in the real app.
  private let loadApp: (@MainActor () -> BundledApp?)?
  /// Bring the window to the front.
  private let present: @MainActor (NSWindow) -> Void
  /// Show an alert when the bundled interactive triage window cannot be loaded.
  private let showAlert: @MainActor (String, String) -> Void

  /// Whether a backend triage action is currently running.
  public var isRunning: Bool { bridge?.isRunning ?? false }

  /// Create a controller with an injectable Dock activation-policy setter.
  public convenience init(
    setDockPolicy: @escaping ActivationPolicySetter = LiveHostSeams.setDockPolicy
  ) {
    self.init(
      setDockPolicy: setDockPolicy,
      loadApp: nil,
      present: { window in
        window.makeKeyAndOrderFront(nil)
        NSApplication.shared.activate(ignoringOtherApps: true)
      },
      showAlert: { title, message in
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = title
        alert.informativeText = message
        alert.addButton(withTitle: "OK")
        NSApplication.shared.activate(ignoringOtherApps: true)
        alert.runModal()
      }
    )
  }

  /// A controller opening `loadApp`'s app, or the bundled one when it is nil, and showing
  /// its window through `present`, so a test can open one without putting it on screen.
  init(
    setDockPolicy: @escaping ActivationPolicySetter,
    loadApp: (@MainActor () -> BundledApp?)?,
    present: @escaping @MainActor (NSWindow) -> Void,
    showAlert: @escaping @MainActor (String, String) -> Void = { _, _ in }
  ) {
    self.setDockPolicy = setDockPolicy
    self.loadApp = loadApp
    self.present = present
    self.showAlert = showAlert
    super.init()
  }

  /// Open or focus the interactive triage window, then tell its page that `menuItem` was
  /// chosen, when one is given; alerts and falls back to `fallbackPage` when bundled
  /// `page-app.json` is unavailable or fails verification.
  public func open(fallbackPage: String?, menuItem: String? = nil) {
    if page == nil {
      guard let loaded = loadApp.map({ $0() }) ?? loadBundledApp() else {
        showAlert(
          "Interactive triage window unavailable",
          "Could not verify the bundled triage window assets. Reinstall Crashwarden to restore interactive triage."
        )
        if let fallbackPage { MenubarKitViews.MenuActions.open(fallbackPage) }
        return
      }
      build(loaded)
    }
    guard let page else { return }
    let transition = windowState.open(path: "page-app://app/", fileExists: true)
    if let policy = transition.dockPolicyChanged { setDockPolicy(policy) }
    present(page.window)
    // The window holds what it is given until the page has loaded, then hands it over once,
    // so a first opening is told too and a later one is never told again.
    if let menuItem { bridge?.postMenu(menuItem) }
  }

  /// Make the window over `app` and its bridge, and start loading its page.
  private func build(_ app: BundledApp) {
    var late: BridgeHandler?
    let window = PageWindow(title: app.settings.displayName, webRoot: app.webRoot) {
      late?.handle($0, from: .main)
    }
    let panels = AppKitPanels { [weak window] _ in window?.window }
    let handler = BridgeHandler(
      settings: app.settings,
      runner: LiveBackendRunner(),
      requests: RequestFiles(folder: app.requestFolder),
      panels: panels,
      recents: RecentFolders(defaults: .standard),
      receive: { [weak window] _, text in window?.deliver(text) }
    )
    late = handler
    window.window.delegate = self
    page = window
    bridge = handler
    window.load()
  }

  /// Stop any running backend action before the app terminates.
  public func stopRunning(then: (@MainActor () -> Void)? = nil) {
    guard let bridge else {
      then?()
      return
    }
    bridge.stopRunning(then: then)
  }

  public func windowWillClose(_ notification: Notification) {
    if let policy = windowState.close().dockPolicyChanged { setDockPolicy(policy) }
  }

  /// Locate and verify the bundled `page-app.json` and `web/` folder.
  private func loadBundledApp() -> BundledApp? {
    guard
      let settingsURL = Bundle.main.url(
        forResource: SettingsTrust.resourceName, withExtension: nil),
      let settings = loadSealedSettings(at: settingsURL.path),
      let requestFolder = RequestFiles.defaultFolder(name: settings.name)
    else { return nil }
    let webRoot = settingsURL.deletingLastPathComponent()
      .appendingPathComponent(SettingsTrust.webFolder, isDirectory: true)
    guard FileManager.default.fileExists(atPath: webRoot.appendingPathComponent("index.html").path)
    else { return nil }
    return BundledApp(settings: settings, webRoot: webRoot, requestFolder: requestFolder)
  }

  /// Load `page-app.json`: in debug builds read directly through `SettingsFile`; in release
  /// builds verify the bundle's own signature against `Layout.bundleID` and the sealed SHA-256
  /// digest before admitting the decoded settings.
  private func loadSealedSettings(at path: String) -> AppSettings? {
    if !SettingsFile.isRelease {
      return try? SettingsFile.load(bundled: path, isRelease: false, seal: .unchecked).get()
    }
    guard let sealed = verifyOwnBundleSeal(resource: path),
      let data = readRegularFile(at: path),
      data.count <= SettingsTrust.maxBytes
    else { return nil }
    let digest = Data(SHA256.hash(data: data))
    guard digest == sealed else { return nil }
    return try? JSONDecoder().decode(AppSettings.self, from: data)
  }

  /// Verify this running bundle's strict signature, bundle ID (`Layout.bundleID`), and sealed
  /// `web/index.html`, returning the sealed SHA-256 digest of `page-app.json`.
  private func verifyOwnBundleSeal(resource: String) -> Data? {
    var running: SecCode?
    var code: SecStaticCode?
    guard SecCodeCopySelf([], &running) == errSecSuccess, let running,
      SecCodeCopyStaticCode(running, [], &code) == errSecSuccess, let code
    else { return nil }
    let staticFlags = SecCSFlags(rawValue: kSecCSStrictValidate | kSecCSCheckAllArchitectures)
    let runningFlags = SecCSFlags(rawValue: kSecCSStrictValidate)
    guard SecStaticCodeCheckValidity(code, staticFlags, nil) == errSecSuccess,
      SecCodeCheckValidity(running, runningFlags, nil) == errSecSuccess
    else { return nil }
    var infoDict: CFDictionary?
    SecCodeCopySigningInformation(
      code, SecCSFlags(rawValue: kSecCSInternalInformation), &infoDict)
    let info = infoDict as? [String: Any] ?? [:]
    let plist = info[kSecCodeInfoPList as String] as? [String: Any]
    let plistID = plist?["CFBundleIdentifier"] as? String
    let signingID = info[kSecCodeInfoIdentifier as String] as? String
    guard plistID == Layout.bundleID, signingID == Layout.bundleID else { return nil }
    var location: CFURL?
    SecCodeCopyPath(code, [], &location)
    guard let bundleURL = location as URL?,
      let canonicalBundle = canonicalPath(bundleURL),
      let canonicalFile = canonicalPath(URL(filePath: resource)),
      SettingsTrust.isSealedResource(canonicalFile, inBundle: canonicalBundle)
    else { return nil }
    let directory = info["ResourceDirectory"]
    guard SettingsTrust.webSealed(resourceDirectory: directory) else { return nil }
    return SettingsTrust.sealedDigest(resourceDirectory: directory)
  }

  private func readRegularFile(at path: String) -> Data? {
    let descriptor = Darwin.open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard descriptor >= 0 else { return nil }
    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)
    var status = stat()
    guard fstat(descriptor, &status) == 0, status.st_mode & S_IFMT == S_IFREG else { return nil }
    return try? handle.read(upToCount: SettingsTrust.maxBytes + 1) ?? Data()
  }

  private func canonicalPath(_ url: URL) -> String? {
    guard let resolved = realpath(url.path(percentEncoded: false), nil) else { return nil }
    defer { free(resolved) }
    return String(cString: resolved)
  }
}
