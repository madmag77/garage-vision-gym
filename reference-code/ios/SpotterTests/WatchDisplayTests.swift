import XCTest

/// The main page's text: the exercise, "Set N" and the weight (spec §2).
final class WatchDisplayTests: XCTestCase {
  private func state(_ view: LiveState, pending: Double? = nil) -> WatchFeature.State {
    var state = WatchFeature.State()
    state.current = view
    state.pendingWeight = pending
    return state
  }

  func testBetweenSetsItShowsTheNextSet() {
    let display = WatchDisplay(state(Samples.resting()))
    XCTAssertEqual(display, WatchDisplay(title: "Squat", setLine: "Set 4", weight: "102.5 kg", pending: false,
                                         canEndSet: false))
  }

  func testDuringASetItShowsTheOpenSetAndEndSet() {
    let display = WatchDisplay(state(Samples.setInProgress()))
    XCTAssertEqual(display, WatchDisplay(title: "Squat", setLine: "Set 3", weight: "100 kg", pending: false,
                                         canEndSet: true))
  }

  func testAPendingWeightShowsInsteadOfCoresAndIsMarked() {
    let display = WatchDisplay(state(Samples.resting(), pending: 105))
    XCTAssertEqual(display.weight, "105 kg")
    XCTAssertTrue(display.pending)
  }

  func testAnUnknownWeightIsADash() {
    XCTAssertEqual(WatchDisplay(state(Samples.active(nextKg: nil))).weight, "—")
  }

  func testNoExerciseAsksForOneAndShowsNoWeight() {
    XCTAssertEqual(WatchDisplay(state(Samples.watching())),
                   WatchDisplay(title: "Pick an exercise", setLine: nil, weight: nil, pending: false, canEndSet: false))
  }

  func testTheCrownStepsAndStartsByCategory() {
    XCTAssertEqual(WatchWeights.step(category: "barbell"), 2.5)
    XCTAssertEqual(WatchWeights.step(category: "dumbbell"), 1)
    XCTAssertEqual(WatchWeights.step(category: "machine"), 2.5)
    XCTAssertEqual(WatchWeights.start(category: "barbell"), 20)
    XCTAssertEqual(WatchWeights.start(category: "dumbbell"), 10)
    XCTAssertEqual(WatchWeights.start(category: "machine"), 20)
  }

  func testAManualExerciseBetweenSetsOffersStartSet() {
    XCTAssertEqual(WatchDisplay(state(Samples.walkResting())),
                   WatchDisplay(title: "Farmer's walk", setLine: "Set 2", weight: "60 kg", pending: false,
                                canEndSet: false, canStartSet: true))
  }

  func testAManualSetInProgressTimesFromItsStartOnTheWatchsClock() {
    var watch = state(Samples.walkInProgress())
    let started = Timestamp.date("2026-11-21T18:29:18.000Z")!
    XCTAssertEqual(WatchDisplay(watch).timerStart, started)
    XCTAssertTrue(WatchDisplay(watch).canEndSet)
    XCTAssertFalse(WatchDisplay(watch).canStartSet)
    watch.clockOffset = 2  // core is 2 s ahead: on the Watch's clock the set began 2 s earlier
    XCTAssertEqual(WatchDisplay(watch).timerStart, started.addingTimeInterval(-2))
    XCTAssertNil(WatchDisplay(state(Samples.setInProgress())).timerStart)  // a counted set shows reps, not a timer
  }

  func testABodyweightWeightIsAddedWeight() {
    XCTAssertEqual(WatchDisplay(state(Samples.pullupReady())).weight, "—")
    XCTAssertEqual(WatchDisplay(state(Samples.pullupReady(), pending: 10)).weight, "+10 kg")
    XCTAssertEqual(WatchWeights.step(category: "bodyweight"), 1)
    XCTAssertEqual(WatchWeights.start(category: "bodyweight"), 0)
  }

  func testTheHeartRateShowsWhileTheReducerHoldsIt() {
    var withReading = state(Samples.resting())
    withReading.heartRate = HeartRate(bpm: 128, at: Timestamp.date(Samples.serverTime)!)
    XCTAssertEqual(WatchDisplay(withReading).heartRate, "♥ 128")
    XCTAssertNil(WatchDisplay(state(Samples.resting())).heartRate)  // none yet, or expired (heartRateExpired)
  }
}
