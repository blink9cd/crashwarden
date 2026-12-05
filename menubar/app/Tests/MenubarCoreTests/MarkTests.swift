import CoreGraphics
import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

/// `mark.json`, crashsieve's copy of the mark's geometry, as it is on disk: the sweep page's
/// heading draws it, and the tray draws the kit's frame with `BurstSign`, so these tests hold
/// the two to one picture.
private struct MarkFile: Decodable {
  struct ShapeFile: Decodable {
    let start: [Double]
    let steps: [[Double]]
  }
  let grid: Double
  let shield: ShapeFile
  let burst: BurstFile
  let cracks: [[[Double]]]
  let crackWidth: Double
  let crackCap: String
  let crackJoin: String

  enum CodingKeys: String, CodingKey {
    case grid, shield, burst, cracks
    case crackWidth = "crack_width"
    case crackCap = "crack_cap"
    case crackJoin = "crack_join"
  }
}

/// `mark.json`'s burst: the star's center, point count, radii cycle and start angle.
private struct BurstFile: Decodable {
  let center: [Double]
  let points: Int
  let radii: [Double]
  let startAngle: Double

  enum CodingKeys: String, CodingKey {
    case center, points, radii
    case startAngle = "start_angle"
  }
}

/// The file: four folders up is the menu-bar folder, five crashwarden's, then crashsieve's.
private func markFile() throws -> MarkFile {
  var url = URL(fileURLWithPath: #filePath)
  for _ in 0..<5 { url = url.deletingLastPathComponent() }
  let data = try Data(contentsOf: url.appendingPathComponent("crashsieve/mark.json"))
  return try JSONDecoder().decode(MarkFile.self, from: data)
}

/// A point from the file's `[x, y]`.
private func point(_ pair: [Double]) -> CGPoint {
  CGPoint(x: pair[0], y: pair[1])
}

/// A step from the file's numbers: two a line, six a curve, and nothing else.
private func step(_ numbers: [Double]) -> WardenStep? {
  switch numbers.count {
  case 2: .line(point(numbers))
  case 6:
    .curve(
      point(Array(numbers[0..<2])), point(Array(numbers[2..<4])), point(Array(numbers[4..<6])))
  default: nil
  }
}

/// A shape from the file, or nil when a step has the wrong count.
private func shape(_ file: MarkFile.ShapeFile) -> WardenShape? {
  let steps = file.steps.compactMap(step)
  return steps.count == file.steps.count ? WardenShape(start: point(file.start), steps: steps) : nil
}

@Test func theKitsFrameIsTheMarkFilesShieldAndCracks() throws {
  let file = try markFile()
  #expect(shape(file.shield) == WardenMark.shield)
  #expect(CGFloat(file.grid) == WardenMark.grid)
  #expect(file.cracks.map { $0.map(point) } == WardenMark.cracks)
  #expect(CGFloat(file.crackWidth) == WardenMark.crackWidth)
}

/// The file's names for a stroke's caps and joins: SVG's, which Core Graphics spells as cases.
private let lineCaps: [String: CGLineCap] = ["butt": .butt, "round": .round, "square": .square]
private let lineJoins: [String: CGLineJoin] = ["miter": .miter, "round": .round, "bevel": .bevel]

@Test func theKitsCrackCapsAndJoinsAreTheMarkFiles() throws {
  let file = try markFile()
  #expect(lineCaps[file.crackCap] == WardenMark.crackCap)
  #expect(lineJoins[file.crackJoin] == WardenMark.crackJoin)
}

@Test func theBurstIsTheMarkFilesBurst() throws {
  let burst = try markFile().burst
  #expect(point(burst.center) == BurstSign.center)
  #expect(burst.points == BurstSign.points)
  #expect(burst.radii.map { CGFloat($0) } == BurstSign.radii)
  #expect(CGFloat(burst.startAngle) == BurstSign.startAngle)
}

@Test func aStepOfAnotherLengthIsNotAStep() {
  #expect(step([1, 2, 3]) == nil)
}

/// Whether two points agree to within float rounding.
private func nearly(_ left: CGPoint, _ right: CGPoint) -> Bool {
  abs(left.x - right.x) < 1e-9 && abs(left.y - right.y) < 1e-9
}

@Test func theBurstHasTwoVerticesPerPointWithItsRadiiCycling() {
  let vertices = BurstSign.vertices
  #expect(vertices.count == 16)
  let radii: [CGFloat] = [5.4, 2.1, 3.7, 2.1]
  for (index, vertex) in vertices.enumerated() {
    let radius = hypot(vertex.x - 12, vertex.y - 11)
    #expect(abs(radius - radii[index % 4]) < 1e-9, "vertex \(index)")
  }
}

@Test func theLongPointsFallOnTheDiagonals() {
  let vertices = BurstSign.vertices
  let offset = 5.4 / 2.0.squareRoot()
  // y runs down, so -45 degrees is up and to the right.
  #expect(nearly(vertices[0], CGPoint(x: 12 + offset, y: 11 - offset)))
  #expect(nearly(vertices[4], CGPoint(x: 12 + offset, y: 11 + offset)))
  #expect(nearly(vertices[8], CGPoint(x: 12 - offset, y: 11 + offset)))
  #expect(nearly(vertices[12], CGPoint(x: 12 - offset, y: 11 - offset)))
}

/// Every element of `path`, in order.
private func elements(_ path: CGPath) -> [CGPathElementType] {
  var kinds: [CGPathElementType] = []
  path.applyWithBlock { kinds.append($0.pointee.type) }
  return kinds
}

@Test func theBurstIsOneClosedAreaCutAndNothingElse() {
  let sign = BurstSign()
  #expect(sign.cutStrokes.isEmpty)
  #expect(sign.fillBacks.isEmpty)
  #expect(sign.cutAreas.count == 1)
  // A move to the first vertex, a line to each of the other fifteen, then closed.
  let lines = [CGPathElementType](repeating: .addLineToPoint, count: 15)
  let expected: [CGPathElementType] = [.moveToPoint] + lines + [.closeSubpath]
  #expect(elements(sign.cutAreas[0]) == expected)
  // The center is cut; a spot between two points, outside the star, is not.
  #expect(sign.cutAreas[0].contains(CGPoint(x: 12, y: 11)))
  #expect(!sign.cutAreas[0].contains(CGPoint(x: 15.7, y: 9.5)))
}
