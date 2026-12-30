import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

// A device out of reach says nothing of a failure on this Mac seen before it: the failure is
// neither forgotten nor, when the device is back, new. Every other problem is judged as ever.

private let one = "AAAA1234"
private let two = "BBBB5678"

/// devicepull's reason for a copy of device `id` that failed on this Mac for `error`.
private func failed(_ id: String, _ error: String = "no space") -> Said {
  Said(
    text: "\(id): the last run failed on this Mac: \(error)",
    cause: "\(id): failed on this Mac since the copy at 2021-03-05T07:00:00: \(error)")
}

@MainActor
@Test func aDayOutOfReachBringsNoKnownFailureBack() {
  let rig = AcknowledgeRig()
  rig.say(.devicepull, [failed(one)])
  rig.controller.acknowledge(.devicepull)
  // Away, with the tool healthy, and with something else wrong.
  rig.say(.devicepull, exit: 0, unreachable: [one])
  #expect(rig.store.kept.stored.count == 1)
  rig.say(.devicepull, [failed(two)], unreachable: [one])
  #expect(rig.isLit)
  rig.say(.devicepull, [failed(one)])
  #expect(!rig.isLit)
  // Another failure of the same device is new.
  rig.say(.devicepull, [failed(one), failed(one, "denied")])
  #expect(rig.isLit)
}

@MainActor
@Test func aDeviceOutOfReachKeepsNoOtherProblemKnown() {
  let rig = AcknowledgeRig()
  let drift = Said(text: "the agent runs at another time")
  rig.say(.devicepull, [failed(one), failed(two), drift])
  rig.controller.acknowledge(.devicepull)
  rig.say(.devicepull, exit: 0, unreachable: [one])
  #expect(rig.store.kept.stored.count == 1)
  rig.say(.devicepull, [failed(two)])
  #expect(rig.isLit)
}

@MainActor
@Test func aFailureOfADeviceReachedSinceIsForgotten() {
  let rig = AcknowledgeRig()
  rig.say(.devicepull, [failed(one)])
  rig.controller.acknowledge(.devicepull)
  rig.say(.devicepull, exit: 0, unreachable: [one])
  rig.say(.devicepull, exit: 0)
  #expect(rig.store.kept.stored.isEmpty)
}
