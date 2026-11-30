import CoreGraphics
import Foundation
import Testing

@testable import MenubarCore

/// `mark.json`, crashsieve's copy of the mark's geometry and its one source, as it is on disk.
private struct MarkFile: Decodable {
  struct ShapeFile: Decodable {
    let start: [Double]
    let steps: [[Double]]
  }
  struct Pupil: Decodable {
    let center: [Double]
    let radius: Double
  }
  let grid: Double
  let shield: ShapeFile
  let eye: ShapeFile
  let pupil: Pupil
  let cracks: [[[Double]]]
  let crackWidth: Double

  enum CodingKeys: String, CodingKey {
    case grid, shield, eye, pupil, cracks
    case crackWidth = "crack_width"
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
private func step(_ numbers: [Double]) -> MarkStep? {
  switch numbers.count {
  case 2: .line(point(numbers))
  case 6:
    .curve(
      point(Array(numbers[0..<2])), point(Array(numbers[2..<4])), point(Array(numbers[4..<6])))
  default: nil
  }
}

/// A shape from the file, or nil when a step has the wrong count.
private func shape(_ file: MarkFile.ShapeFile) -> MarkShape? {
  let steps = file.steps.compactMap(step)
  return steps.count == file.steps.count ? MarkShape(start: point(file.start), steps: steps) : nil
}

@Test func theShapesMatchTheMarkFile() throws {
  let file = try markFile()
  #expect(shape(file.shield) == Mark.shield)
  #expect(shape(file.eye) == Mark.eye)
}

@Test func thePupilCracksAndGridMatchTheMarkFile() throws {
  let file = try markFile()
  #expect(CGFloat(file.grid) == Mark.grid)
  #expect(point(file.pupil.center) == Mark.pupilCenter)
  #expect(CGFloat(file.pupil.radius) == Mark.pupilRadius)
  #expect(file.cracks.map { $0.map(point) } == Mark.cracks)
  #expect(CGFloat(file.crackWidth) == Mark.crackWidth)
}

@Test func aStepOfAnotherLengthIsNotAStep() {
  #expect(step([1, 2, 3]) == nil)
}

/// Every element of `path`, in order.
private func elements(_ path: CGPath) -> [CGPathElementType] {
  var kinds: [CGPathElementType] = []
  path.applyWithBlock { kinds.append($0.pointee.type) }
  return kinds
}

@Test func aShapeIsAClosedOutlineOfItsSteps() {
  let path = Mark.shield.path
  #expect(path.boundingBoxOfPath == CGRect(x: 3.5, y: 1.5, width: 17, height: 21))
  #expect(
    elements(path) == [
      .moveToPoint, .addLineToPoint, .addLineToPoint, .addCurveToPoint, .addCurveToPoint,
      .addLineToPoint, .closeSubpath,
    ])
}

@Test func aCrackIsAnOpenPolyline() {
  let path = Mark.crackPath(Mark.cracks[0])
  #expect(elements(path) == [.moveToPoint, .addLineToPoint, .addLineToPoint])
}

@Test func thePupilIsACircleAboutItsCenter() {
  #expect(Mark.pupilRect == CGRect(x: 9.5, y: 8.5, width: 5, height: 5))
}
