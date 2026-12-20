import XCTest

final class FormatTests: XCTestCase {
  func testKilos() {
    XCTAssertEqual(Kilos.text(100), "100")
    XCTAssertEqual(Kilos.text(102.5), "102.5")
    XCTAssertEqual(Kilos.text(102.25), "102.25")
    XCTAssertEqual(Kilos.text(0), "0")
    XCTAssertEqual(Kilos.text(97.499999), "97.5")
    XCTAssertEqual(Kilos.text(500), "500")
    XCTAssertEqual(Kilos.text(0.25), "0.25")
    XCTAssertEqual(Kilos.text(102.75), "102.75")
  }

  func testWeightStepsLikeTheDashboard() {
    XCTAssertEqual(Weights.step(100, by: 2.5, category: "barbell"), 102.5)
    XCTAssertEqual(Weights.step(100, by: -2.5, category: "barbell"), 97.5)
    XCTAssertEqual(Weights.step(1, by: -2.5, category: "dumbbell"), 0)
    XCTAssertEqual(Weights.step(499, by: 2.5, category: "barbell"), 500)
    XCTAssertEqual(Weights.step(nil, by: 2.5, category: "barbell"), 20)
    XCTAssertEqual(Weights.step(nil, by: -2.5, category: "dumbbell"), 2.5)
  }

  func testDurations() {
    XCTAssertEqual(Durations.text(0), "0:00")
    XCTAssertEqual(Durations.text(108.9), "1:48")
    XCTAssertEqual(Durations.text(1934), "32:14")
    XCTAssertEqual(Durations.text(3725), "1:02:05")
    XCTAssertEqual(Durations.text(-5), "0:00")
  }

  func testPlural() {
    XCTAssertEqual(Plural.count(1, "set", "sets"), "1 set")
    XCTAssertEqual(Plural.count(0, "set", "sets"), "0 sets")
    XCTAssertEqual(Plural.count(3, "set", "sets"), "3 sets")
  }

  /// Every client writes a set the same way (dashboard `setText`): the number by its measure, then the weight; a
  /// bodyweight exercise's weight is added weight.
  func testSetText() {
    XCTAssertEqual(SetText.text(.distance, category: "dumbbell", distanceM: 40, weightKg: 60), "40 m · 60 kg")
    XCTAssertEqual(SetText.text(.distance, category: "dumbbell", distanceM: 42.5), "42.5 m")
    XCTAssertEqual(SetText.text(.time, category: "bodyweight", durationS: 45), "45 s")
    XCTAssertEqual(SetText.text(.time, category: "bodyweight", durationS: 44.6), "45 s")
    XCTAssertEqual(SetText.text(.reps, category: "bodyweight", reps: 8, weightKg: 10), "8 reps · +10 kg")
    XCTAssertEqual(SetText.text(.reps, category: "bodyweight", reps: 1, weightKg: 0), "1 rep")
    XCTAssertEqual(SetText.text(.reps, category: "barbell", reps: 8, weightKg: 100), "8 reps · 100 kg")
    XCTAssertEqual(SetText.text(.reps, category: "dumbbell", reps: 13, repsBySide: Sides(left: 6, right: 7),
                                weightKg: 35), "L 6 / R 7 · 35 kg")
    XCTAssertEqual(SetText.weight(nil, category: "barbell"), nil)
    XCTAssertEqual(SetText.weight(102.5, category: "barbell"), "102.5 kg")
  }

  func testHeartRates() {
    XCTAssertEqual(HeartRates.text(128), "♥ 128")
    let at = Date(timeIntervalSince1970: 1_795_285_800)
    XCTAssertEqual(HeartRates.live(bpm: 128, at: at, serverNow: at.addingTimeInterval(30)), "♥ 128")
    XCTAssertNil(HeartRates.live(bpm: 128, at: at, serverNow: at.addingTimeInterval(30.5)))
    XCTAssertEqual(HeartRates.live(bpm: 128, at: at, serverNow: at.addingTimeInterval(-1)), "♥ 128")
    XCTAssertEqual(HeartRates.set(avg: 142, max: 158), "♥ 142 · max 158")
    XCTAssertNil(HeartRates.set(avg: nil, max: nil))
    XCTAssertNil(HeartRates.set(avg: 142, max: nil))
  }

  func testAppVersion() {
    XCTAssertEqual(AppVersion.text(build: "261209.1320", commit: "d0e53b3"), "Build 261209.1320 · d0e53b3")
    XCTAssertEqual(AppVersion.text(build: "1", commit: ""), "Build 1")
    XCTAssertEqual(AppVersion.text(build: nil, commit: nil), "Build unknown")
  }
}
