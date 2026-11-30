import Foundation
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
  #expect(MenuText.waitingHeader == "NEEDS TRIAGE")
  #expect(MenuText.waitingHeader(count: 18) == "NEEDS TRIAGE  (18)")
  #expect(MenuText.healthHeader == "HEALTH")
  #expect(MenuText.andMore(13) == "+13 more")
  #expect(MenuText.nothingWaiting == "None")
  #expect(MenuText.barNothingWaiting == "all clear")
  #expect(MenuText.grew == "grew")
  #expect(MenuText.countOverflow == "99+")
}

@Test func theActionsTitles() {
  #expect(MenuText.openCrashReportPage == "Open crash report page")
  #expect(MenuText.checkForCrashes == "Check for new crashes now")
  #expect(MenuText.quit == "Quit")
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
}

/// The bar's spoken label states the count and the health; a file that cannot be judged
/// claims no count, so it never says nothing is waiting.
@Test(arguments: [
  (BarState(count: nil, dot: nil), "Crashwarden: all clear, no agent needs a look"),
  (BarState(count: "3", dot: nil), "Crashwarden: 3 need triage, no agent needs a look"),
  (BarState(count: "99+", dot: .attention), "Crashwarden: 99+ need triage, an agent needs a look"),
  (BarState(count: nil, dot: .attention), "Crashwarden: all clear, an agent needs a look"),
  (BarState(count: nil, dot: .unknown), "Crashwarden: something cannot be judged"),
  (BarState(count: "1", dot: .unknown), "Crashwarden: 1 needs triage, something cannot be judged"),
])
func theBarLabelIsSpoken(state: BarState, spoken: String) {
  #expect(MenuText.barLabel(state) == spoken)
}
