import MenubarKitCore

// The clicks that acknowledge a problem, and bring it back.
extension MenubarController {
  /// Acknowledge everything wrong with `tool` now.
  public func acknowledge(_ tool: Tool) {
    let problems = problems(of: tool)
    change { $0.acknowledge(problems) }
  }

  /// Bring back everything wrong with `tool`.
  public func undo(_ tool: Tool) {
    let problems = problems(of: tool)
    change { kept in
      for problem in problems { kept.undo(problem.id) }
    }
  }

  /// Acknowledge the waiting `signature` at the reports it has now.
  public func acknowledge(signature: String) {
    let mine = findings.filter { $0.id == Findings.signaturePrefix + signature }
    change { $0.acknowledge(mine) }
  }

  /// Bring the acknowledged `signature` back.
  public func undo(signature: String) {
    change { $0.undo(Findings.signaturePrefix + signature) }
  }

  /// Acknowledge every waiting signature and burst the file names.
  public func acknowledgeAllFindings() {
    let all = findings
    change { $0.acknowledge(all) }
  }

  /// Bring every acknowledged finding back.
  public func undoAllFindings() {
    let all = findings
    change { kept in
      for finding in all { kept.undo(finding.id) }
    }
  }

  /// Every finding the waiting file names now.
  private var findings: [Problem] {
    guard case .ready(let snapshot) = waiting else { return [] }
    return Findings.problems(snapshot)
  }
}
