import Testing

@testable import MenubarLive

/// A one-shot timer, such as the health recheck 5 s after an answer that would light the dot,
/// fires with no slack, so a nap never stretches it; repeating ones keep a share of theirs.
@Test func aOneShotTimerHasNoSlack() {
  #expect(RunLoopClock.tolerance(forInterval: 5, repeats: false) == 0)
}

@Test func aRepeatingTimerKeepsItsShareOfSlack() {
  let expected = 60 * RunLoopClock.toleranceShare
  #expect(RunLoopClock.tolerance(forInterval: 60, repeats: true) == expected)
}
