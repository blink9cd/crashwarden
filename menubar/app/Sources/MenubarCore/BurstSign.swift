import CoreGraphics
import Foundation
import MenubarKitCore

/// crashwarden's sign, a burst, which the kit's warden frame cuts out of the family's
/// shield between the cracks.
///
/// An eight-point star on the family's 24-unit grid with y running down: sixteen vertices
/// about `center`, a step of 360 / 16 degrees apart from `startAngle`, their distances from
/// the center cycling through `radii`. The first vertex is a long point at -45 degrees, so
/// the long points fall on the diagonals and clear both cracks' ends. Each constant
/// restates crashsieve's `mark.json`, which the sweep page's heading draws too;
/// `MarkTests` fails when the two disagree. The star is cut as one closed area; nothing is
/// stroked and nothing is filled back.
public struct BurstSign: WardenSign {
  /// The star's center.
  public static let center = CGPoint(x: 12, y: 11)
  /// The star's points: twice as many vertices, a point and a notch for each.
  public static let points = 8
  /// Each vertex's distance from the center, cycling: a long point, a notch, a short point,
  /// a notch.
  public static let radii: [CGFloat] = [5.4, 2.1, 3.7, 2.1]
  /// The first vertex's angle in degrees, clockwise from the positive x axis since y runs
  /// down.
  public static let startAngle: CGFloat = -45

  /// The sixteen vertices, in order around the star.
  public static var vertices: [CGPoint] {
    let count = points * 2
    let step = 360 / CGFloat(count)
    return (0..<count).map { index in
      let radians = (startAngle + step * CGFloat(index)) * .pi / 180
      let radius = radii[index % radii.count]
      return CGPoint(x: center.x + radius * cos(radians), y: center.y + radius * sin(radians))
    }
  }

  /// The sign; it holds no state of its own.
  public init() {}

  /// None: the burst cuts no stroke.
  public var cutStrokes: [CGPath] { [] }

  /// The star, one closed outline through every vertex.
  public var cutAreas: [CGPath] {
    let path = CGMutablePath()
    path.addLines(between: Self.vertices)
    path.closeSubpath()
    return [path]
  }

  /// None: nothing is filled back.
  public var fillBacks: [CGPath] { [] }
}
