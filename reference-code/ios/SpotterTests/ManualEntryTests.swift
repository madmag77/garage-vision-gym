import XCTest

/// A manual set's number after End (spec 2026-12-08 §2): what core saved, the picker's steps, and the PATCH Done sends.
final class ManualEntryTests: XCTestCase {
  func testItStartsFromTheNumberCoreSaved() {
    XCTAssertEqual(ManualEntry(Samples.manualSet(2, distance: 40), measure: .distance),
                   ManualEntry(setId: "m2", position: 2, measure: .distance, saved: 40))
    XCTAssertEqual(ManualEntry(Samples.manualSet(1, kg: nil, seconds: 43), measure: .time)?.text, "43 s")
    XCTAssertEqual(ManualEntry(Samples.manualSet(1, kg: nil, reps: 8), measure: .reps)?.text, "8 reps")
    XCTAssertEqual(ManualEntry(Samples.manualSet(2, distance: 40), measure: .distance)?.text, "40 m")
    XCTAssertNil(ManualEntry(Samples.walkInProgress().openSet, measure: .distance))  // still open
    XCTAssertNil(ManualEntry(nil, measure: .reps))
  }

  func testRepsStepByOneAndMetresAndSecondsByFive() {
    var reps = ManualEntry(setId: "x", position: 1, measure: .reps, saved: 8)
    reps.turn(to: 9.4)
    XCTAssertEqual(reps.value, 9)
    reps.turn(to: -3)
    XCTAssertEqual(reps.value, 0)
    var metres = ManualEntry(setId: "x", position: 1, measure: .distance, saved: 40)
    metres.turn(to: 43)
    XCTAssertEqual(metres.value, 45)
    metres.turn(to: 1)
    XCTAssertEqual(metres.value, 5)  // core takes more than 0
    metres.turn(to: 20_000)
    XCTAssertEqual(metres.value, 10_000)
    var seconds = ManualEntry(setId: "x", position: 1, measure: .time, saved: 43)
    seconds.turn(to: 47.4)
    XCTAssertEqual(seconds.value, 45)
    XCTAssertEqual(seconds.step, 5)
    XCTAssertEqual(reps.step, 1)
  }

  func testDoneSendsAChangeOnlyForANewNumber() {
    var walk = ManualEntry(setId: "m2", position: 2, measure: .distance, saved: 40)
    XCTAssertNil(walk.change)
    walk.turn(to: 45)
    XCTAssertEqual(walk.change, SetChange(distanceM: 45))
    walk.turn(to: 40)
    XCTAssertNil(walk.change)
    var reps = ManualEntry(setId: "p1", position: 1, measure: .reps, saved: 8)
    reps.turn(to: 10)
    XCTAssertEqual(reps.change, SetChange(reps: 10))
    var hold = ManualEntry(setId: "h1", position: 1, measure: .time, saved: 43)
    hold.turn(to: 60)
    XCTAssertEqual(hold.change, SetChange(durationS: 60))
  }
}
