import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

@Test func eachToolHasItsRowName() {
  #expect(Tool.allCases.map(MenuText.toolName) == ["crashkeep", "crashsieve", "devicepull"])
}

@Test func aReportCountIsSingularOnlyAtOne() {
  #expect(MenuText.reports(1) == "1 crash")
  #expect(MenuText.reports(2) == "2 crashes")
  #expect(MenuText.reports(0) == "0 crashes")
}

@Test func theSectionHeadersAndTheMoreLine() {
  // The waiting signatures are findings, in their own section.
  #expect(MenuText.waitingHeader == "FINDINGS")
  #expect(MenuText.waitingHeader(count: 18) == "FINDINGS  (18)")
  #expect(MenuText.healthHeader == "HEALTH")
  #expect(MenuText.nothingWaiting == "None")
  #expect(MenuText.grew == "grew")
  #expect(MenuText.countOverflow == "99+")
}

@Test func theActionsTitles() {
  #expect(MenuText.openCrashReportPage == "Open crash report page")
  #expect(MenuText.checkForCrashes == "Check for new crashes now")
  #expect(MenuText.quit == "Quit")
  #expect(MenuText.checkingTrailing == "Checking…")
}

@Test func theNotSetUpRows() {
  #expect(
    MenuText.noSettings
      == "Not set up yet: from crashwarden's folder, run python menubar/menubar.py --mode install"
  )
  #expect(
    MenuText.badSettings("not the settings JSON")
      == "The settings could not be read: not the settings JSON. From crashwarden's folder, "
      + "run python menubar/menubar.py --mode install again.")
  #expect(MenuText.isLink == "the settings file is a link")
}

@Test func theCheckFailureLines() {
  #expect(
    MenuText.checkFailed("the device pull took over 5 minutes")
      == "Check for new crashes failed: the device pull took over 5 minutes")
  #expect(
    MenuText.checkFailed(.devicePull, "launchctl timed out")
      == "Check for new crashes failed: the device pull: launchctl timed out")
  #expect(
    MenuText.checkFailed(.alertAgent, "launchctl exited 5")
      == "Check for new crashes failed: the alert agent: launchctl exited 5")
  #expect(MenuText.launchctlExited(5) == "launchctl exited 5")
  #expect(MenuText.launchctlTimedOut == "launchctl timed out")
  #expect(
    MenuText.launchctlCouldNotStart("no such file") == "launchctl could not start: no such file")
  #expect(MenuText.notRegularFile == "not a regular file")
}

@Test func eachLightHasASpokenName() {
  #expect(MenuText.lightName(.good) == "healthy")
  #expect(MenuText.lightName(.attention) == "needs a look")
  #expect(MenuText.lightName(.unknown) == MenuText.cannotJudge)
  #expect(MenuText.lightName(.pending) == MenuText.checking)
  #expect(MenuText.lightName(.off) == "switched off")
}

@Test func eachSwitchFailureHasItsWords() {
  #expect(MenuText.switchFailed("the command timed out") == "Switch failed: the command timed out")
  #expect(MenuText.commandExited(2) == "the command exited 2")
  #expect(MenuText.commandTimedOut == "the command timed out")
  #expect(
    MenuText.commandCouldNotStart("no such file") == "the command could not start: no such file")
  #expect(MenuText.crashwardenHeader == "CRASHWARDEN")
  #expect(MenuText.switchName(.menubar) == "Start at login")
}

/// The bar's spoken label is the kit's with crashwarden's own phrase: the count and "needs
/// triage" or "need triage", or with no count, what the dot means. A file that cannot be
/// judged claims no count, so it never says all clear.
@Test(arguments: [
  (BarState(count: nil, dot: nil), "Crashwarden: all clear"),
  (BarState(count: "3", dot: .attention), "Crashwarden: 3 need triage"),
  (BarState(count: "99+", dot: .attention), "Crashwarden: 99+ need triage"),
  (BarState(count: nil, dot: .attention), "Crashwarden: something needs a look"),
  (BarState(count: nil, dot: .unknown), "Crashwarden: something cannot be judged"),
  (BarState(count: "1", dot: .attention), "Crashwarden: 1 needs triage"),
  (BarState(count: "3", dot: .finding), "Crashwarden: 3 need triage"),
  (BarState(count: "1", dot: .finding), "Crashwarden: 1 needs triage"),
])
func theBarLabelIsSpoken(state: BarState, spoken: String) {
  #expect(
    BarSpeech.describe(app: Layout.displayName, state: state, phrase: MenuText.triagePhrase)
      == spoken)
}

@Test func theBarsPhraseIsNeedsTriage() {
  #expect(MenuText.triagePhrase == CountPhrase(singular: "needs triage", plural: "need triage"))
}
