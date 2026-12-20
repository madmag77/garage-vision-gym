import XCTest

/// The edit sheet (spec 2026-12-08 §3): a set's values by its measure, and only what changed is sent.
final class SetEditorTests: XCTestCase {
  private let detail = Samples.detail()
  private var squats: SessionDetail.Block { detail.blocks[0] }
  private var walks: SessionDetail.Block { detail.blocks[1] }

  func testAnUnchangedSetSendsNothing() {
    let editor = SetEditor(set: walks.sets[0], in: walks)
    XCTAssertEqual(editor.setId, "m1")
    XCTAssertEqual(editor.name, "Farmer's walk")
    XCTAssertNil(editor.change)
    XCTAssertEqual(editor.weightText, "60 kg")
  }

  func testOnlyWhatChangedIsSentAndNoWeightIsNull() {
    var editor = SetEditor(set: walks.sets[0], in: walks)
    editor.values.metres = 45
    XCTAssertEqual(editor.change, SetChange(distanceM: 45))
    editor.values.weightKg = nil
    XCTAssertEqual(editor.change, SetChange(distanceM: 45, clearsWeight: true))
    var squat = SetEditor(set: squats.sets[0], in: squats)
    squat.values.reps = 9
    XCTAssertEqual(squat.change, SetChange(reps: 9))
  }

  func testAPerSideSetSendsBothSides() {
    let rows = SessionDetail.Block(id: "b9", exerciseSlug: "dumbbell_row", exerciseName: "Dumbbell row",
                                   perSide: true, measure: .reps,
                                   sets: [.init(id: "r1", position: 1, weightKg: 35, reps: 13,
                                                repsBySide: Sides(left: 6, right: 7))])
    var editor = SetEditor(set: rows.sets[0], in: rows)
    editor.values.left = 7
    XCTAssertEqual(editor.change, SetChange(repsBySide: Sides(left: 7, right: 7)))
  }

  func testANewSetStartsFromTheBlocksLastSetAndSendsItsMeasure() {
    let walk = SetEditor(adding: .farmersWalk, after: walks.sets.last)
    XCTAssertNil(walk.setId)
    XCTAssertEqual(walk.newSet, NewSet(exercise: "farmers_walk", weightKg: 60, distanceM: 35))
    let plank = SetEditor(adding: .sidePlank, after: nil)
    XCTAssertFalse(plank.isValid)  // 0 s: core takes more than 0
    XCTAssertEqual(plank.weightText, "No weight")
    var pullups = SetEditor(adding: .pullup, after: nil)
    pullups.values.reps = 8
    pullups.values.weightKg = 10
    XCTAssertTrue(pullups.isValid)
    XCTAssertEqual(pullups.weightText, "+10 kg")
    XCTAssertEqual(pullups.newSet, NewSet(exercise: "pullup", weightKg: 10, reps: 8))
  }

  func testTheWeightStepsByCategory() {
    let plank = SetEditor(adding: .sidePlank, after: nil)
    XCTAssertEqual(plank.stepKg, 1)
    XCTAssertEqual(plank.weightStepped(by: 1).weightKg, 1)
    let squat = SetEditor(set: squats.sets[0], in: squats)
    XCTAssertEqual(squat.stepKg, 2.5)
    XCTAssertEqual(squat.weightStepped(by: -2.5).weightKg, 97.5)
  }
}
