// The app: a menu-bar extra in the window style, and its label.
//
// Excluded from coverage as a real-host seam: SwiftUI and AppKit only.
import AppKit
import MenubarCore
import MenubarKitViews
import SwiftUI

/// The crashwarden menu-bar app: one menu-bar extra, and no window.
public struct MenubarApp: App {
  @StateObject private var state = AppState.live()

  /// The app, its state made and started on first use.
  public init() {}

  /// One menu-bar extra in the window style, its label the glyph, the dot and the count,
  /// redrawn on each change.
  public var body: some Scene {
    MenuBarExtra {
      MenuView(state: state)
    } label: {
      let bar = state.controller.barState
      // The kit's label sets the spoken words on the SwiftUI image too, which the menu bar
      // reads. The id reads `revision`, tying the label to every change the controller
      // reports.
      BarLabelImage(image: BarLabel.image(for: bar), spoken: BarLabel.spoken(for: bar))
        .id(state.revision)
    }
    .menuBarExtraStyle(.window)
  }
}
