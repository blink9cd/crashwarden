import CoreGraphics

/// One step of a mark shape's outline: a line to a point, or a cubic curve through two
/// control points to its end.
public enum MarkStep: Equatable, Sendable {
  case line(CGPoint)
  case curve(CGPoint, CGPoint, CGPoint)
}

/// A closed outline on the mark's grid: a start point, then its steps.
public struct MarkShape: Equatable, Sendable {
  public let start: CGPoint
  public let steps: [MarkStep]

  public init(start: CGPoint, steps: [MarkStep]) {
    self.start = start
    self.steps = steps
  }

  /// The outline as a path, closed back to the start.
  public var path: CGPath {
    let path = CGMutablePath()
    path.move(to: start)
    for step in steps {
      switch step {
      case .line(let end): path.addLine(to: end)
      case .curve(let first, let second, let end):
        path.addCurve(to: end, control1: first, control2: second)
      }
    }
    path.closeSubpath()
    return path
  }
}

/// crashwarden's mark, a cracked shield with an eye, on a 24-unit grid with y running down.
///
/// Each constant restates crashsieve's `mark.json`, which the sweep page's heading draws
/// too; `MarkTests` fails when the two disagree, so the file stays the one source. The
/// shield is filled; the eye and both cracks are cut out of it, and the pupil is filled
/// back. `BarLabel` draws it.
public enum Mark {
  /// The grid's side.
  public static let grid: CGFloat = 24
  /// The shield: a peaked top, straight sides, curving to a point below.
  public static let shield = MarkShape(
    start: CGPoint(x: 12, y: 1.5),
    steps: [
      .line(CGPoint(x: 20.5, y: 4.6)),
      .line(CGPoint(x: 20.5, y: 11)),
      .curve(CGPoint(x: 20.5, y: 16.2), CGPoint(x: 17, y: 20.1), CGPoint(x: 12, y: 22.5)),
      .curve(CGPoint(x: 7, y: 20.1), CGPoint(x: 3.5, y: 16.2), CGPoint(x: 3.5, y: 11)),
      .line(CGPoint(x: 3.5, y: 4.6)),
    ])
  /// The eye: an almond, cut out of the shield.
  public static let eye = MarkShape(
    start: CGPoint(x: 5.8, y: 11),
    steps: [
      .curve(CGPoint(x: 8.4, y: 6.4), CGPoint(x: 15.6, y: 6.4), CGPoint(x: 18.2, y: 11)),
      .curve(CGPoint(x: 15.6, y: 15.6), CGPoint(x: 8.4, y: 15.6), CGPoint(x: 5.8, y: 11)),
    ])
  /// The pupil's center and radius: a circle filled back inside the eye.
  public static let pupilCenter = CGPoint(x: 12, y: 11)
  public static let pupilRadius: CGFloat = 2.5
  /// The fracture, above the eye and below it: open polylines cut out of the shield.
  public static let cracks: [[CGPoint]] = [
    [CGPoint(x: 13.2, y: 0.5), CGPoint(x: 10.8, y: 4.6), CGPoint(x: 12.6, y: 8)],
    [CGPoint(x: 11.4, y: 14), CGPoint(x: 13.4, y: 18.2), CGPoint(x: 11.8, y: 23.5)],
  ]
  /// The width of each crack's cut.
  public static let crackWidth: CGFloat = 1.7

  /// The square the pupil's circle fills.
  public static var pupilRect: CGRect {
    CGRect(
      x: pupilCenter.x - pupilRadius, y: pupilCenter.y - pupilRadius, width: pupilRadius * 2,
      height: pupilRadius * 2)
  }

  /// `points` as an open path: a crack is a stroke, never an area.
  public static func crackPath(_ points: [CGPoint]) -> CGPath {
    let path = CGMutablePath()
    path.addLines(between: points)
    return path
  }
}
