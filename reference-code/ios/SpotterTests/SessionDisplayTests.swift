import XCTest

/// The session screen's text for each state of the mockups: no exercise, set in progress, resting.
final class SessionDisplayTests: XCTestCase {
  func testASetInProgress() {
    let display = SessionDisplay(Samples.setInProgress(reps: 6))
    XCTAssertEqual(display.workoutStart, Timestamp.date(Samples.startedAt))
    XCTAssertEqual(display.title, "Squats")
    XCTAssertEqual(display.subtitle, "Set 3 in progress")
    XCTAssertEqual(display.counter, .reps("6"))
    XCTAssertEqual(display.weight, "100 kg")
    XCTAssertEqual(display.weightCaption, "set 3 · from last session")
    XCTAssertEqual(display.today.map(\.text), ["100 × 8", "100 × 8", "100 × 6…"])
    XCTAssertEqual(display.today.map(\.open), [false, false, true])
    XCTAssertTrue(display.canEndSet)
    XCTAssertEqual(display.changeExerciseLabel, "Change exercise")
  }

  func testResting() {
    let display = SessionDisplay(Samples.resting())
    XCTAssertEqual(display.subtitle, "Set 3 saved: 8 reps at 100 kg")
    XCTAssertEqual(display.counter, .rest(since: Timestamp.date("2026-11-21T18:28:12.000Z")!))
    XCTAssertEqual(display.weight, "102.5 kg")
    XCTAssertEqual(display.weightCaption, "next: set 4 · set by voice")
    XCTAssertFalse(display.canEndSet)
  }

  func testAnExerciseWithNothingDoneYet() {
    let display = SessionDisplay(Samples.active(nextKg: nil))
    XCTAssertEqual(display.subtitle, "Ready for set 1")
    XCTAssertEqual(display.counter, .ready)
    XCTAssertEqual(display.weight, "— kg")
    XCTAssertEqual(display.weightCaption, "next: set 1")
    XCTAssertEqual(display.today, [])
  }

  func testNoExerciseYet() {
    let display = SessionDisplay(Samples.watching())
    XCTAssertFalse(display.hasExercise)
    XCTAssertEqual(display.title, "Choose an exercise")
    XCTAssertNil(display.weight)
    XCTAssertEqual(display.changeExerciseLabel, "Choose exercise")
  }

  func testPerSideReps() {
    var live = Samples.setInProgress()
    live.sets[2].repsBySide = Sides(left: 6, right: 5)
    XCTAssertEqual(SessionDisplay(live).counter, .reps("L 6 / R 5"))
  }

  func testPendingWeightShowsWhileRequestsAreQueued() {
    let open = SessionDisplay(Samples.setInProgress(reps: 6), pendingWeightKg: 105)
    XCTAssertEqual(open.weight, "105 kg")
    XCTAssertEqual(open.weightCaption, "set 3 · set by hand")
    let resting = SessionDisplay(Samples.resting(), pendingWeightKg: 107.5)
    XCTAssertEqual(resting.weight, "107.5 kg")
    XCTAssertEqual(resting.weightCaption, "next: set 4 · set by hand")
    // Nothing pending: core's weight, as before.
    XCTAssertEqual(SessionDisplay(Samples.setInProgress(reps: 6), pendingWeightKg: nil).weight, "100 kg")
    // No exercise: there is no weight to show.
    XCTAssertNil(SessionDisplay(Samples.watching(), pendingWeightKg: 105).weight)
  }

  func testTheNoticeShowsForEightSeconds() {
    let notice = Notice(text: "Not counted: too fast", at: "2026-11-21T18:29:58.000Z")
    let at = Timestamp.date(notice.at)!
    XCTAssertEqual(SessionDisplay.notice(notice, serverNow: at.addingTimeInterval(7.9)), "Not counted: too fast")
    XCTAssertNil(SessionDisplay.notice(notice, serverNow: at.addingTimeInterval(8)))
    XCTAssertNil(SessionDisplay.notice(nil, serverNow: at))
  }

  func testTheLastSessionLine() {
    let info = LastSessionInfo(startedAt: Timestamp.date("2026-11-20T18:00:00.000Z")!, minutes: 48)
    let london = TimeZone(identifier: "Europe/London")!
    XCTAssertEqual(info.text(locale: Locale(identifier: "en_GB"), timeZone: london), "Fri 20 Nov · 48 min")
    XCTAssertEqual(LastSessionInfo(startedAt: info.startedAt, minutes: nil)
                     .text(locale: Locale(identifier: "en_GB"), timeZone: london), "Fri 20 Nov")
  }

  // MARK: captions

  func testWeightSourceCaptions() {
    for (source, text) in [("voice", "set by voice"), ("dashboard", "set by hand"), ("watch", "set on the watch"),
                           ("edit", "edited"), ("auto", "from last session")] {
      var live = Samples.setInProgress()
      live.sets[2].weightSource = source
      XCTAssertEqual(SessionDisplay(live).weightCaption, "set 3 · \(text)", source)
    }
  }

  func testAWeightCarriedFromTodayIsNotCalledLastSessions() {
    // last session was 100 for every set; core carried today's given 110 to set 3 (auto)
    var live = Samples.setInProgress()
    live.sets[2].weightKg = 110
    XCTAssertEqual(SessionDisplay(live).weightCaption, "set 3 · same as last set")
  }

  func testLastSessionsPlannedWeight() {
    let last = LastSessionView(startedAt: "2026-11-20T18:00:00.000Z", sets: [
      PastSet(position: 1, weightKg: 40, reps: 5, repsBySide: nil),
      PastSet(position: 2, weightKg: nil, reps: 5, repsBySide: nil),
      PastSet(position: 3, weightKg: 60, reps: 5, repsBySide: nil),
    ])
    XCTAssertEqual([1, 2, 3, 4].map { last.plannedKg(position: $0) }, [40, 40, 60, 60])
    XCTAssertNil(LastSessionView(startedAt: last.startedAt, sets: []).plannedKg(position: 1))
  }

  func testAnUnknownSourceShowsOnlyThePrefix() {
    var live = Samples.setInProgress()
    live.sets[2].weightSource = "teleport"
    XCTAssertEqual(SessionDisplay(live).weightCaption, "set 3")
    var resting = Samples.resting()
    resting.next?.weightSource = "teleport"
    XCTAssertEqual(SessionDisplay(resting).weightCaption, "next: set 4")
  }

  func testAutoWithoutHistoryIsTheSameAsTheLastSet() {
    var live = Samples.setInProgress()
    live.lastSession = nil
    XCTAssertEqual(SessionDisplay(live).weightCaption, "set 3 · same as last set")
    live.lastSession = LastSessionView(startedAt: "2026-11-20T18:00:00.000Z",
                                       sets: [PastSet(position: 1, weightKg: nil, reps: 8, repsBySide: nil)])
    XCTAssertEqual(SessionDisplay(live).weightCaption, "set 3 · same as last set")
    var resting = Samples.resting()
    resting.next?.weightSource = "auto"
    resting.lastSession = nil
    XCTAssertEqual(SessionDisplay(resting).weightCaption, "next: set 4 · same as last set")
    // "voice" never depends on history.
    resting.next?.weightSource = "voice"
    XCTAssertEqual(SessionDisplay(resting).weightCaption, "next: set 4 · set by voice")
  }

  func testAnOpenSetWithNoWeight() {
    var live = Samples.setInProgress()
    live.sets[2].weightKg = nil
    let display = SessionDisplay(live)
    XCTAssertEqual(display.weight, "— kg")
    XCTAssertEqual(display.weightCaption, "set 3")
    XCTAssertEqual(display.today.last?.text, "— × 6…")
  }

  // MARK: subtitles and the counter

  func testASavedSetWithOneRep() {
    var live = Samples.resting()
    live.sets[2].reps = 1
    XCTAssertEqual(SessionDisplay(live).subtitle, "Set 3 saved: 1 rep at 100 kg")
  }

  func testASavedSetWithNoWeight() {
    var live = Samples.resting()
    live.sets[2].weightKg = nil
    XCTAssertEqual(SessionDisplay(live).subtitle, "Set 3 saved: 8 reps")
  }

  func testASavedPerSideSet() {
    var live = Samples.resting()
    live.sets[2].repsBySide = Sides(left: 6, right: 5)
    XCTAssertEqual(SessionDisplay(live).subtitle, "Set 3 saved: L 6 / R 5 at 100 kg")
    XCTAssertEqual(SessionDisplay(live).today[2].text, "100 × L 6 / R 5")
  }

  func testRestingWithoutARestStartIsReady() {
    var live = Samples.resting()
    live.restSince = nil
    XCTAssertEqual(SessionDisplay(live).counter, .ready)
    live.restSince = "not a time"
    XCTAssertEqual(SessionDisplay(live).counter, .ready)
  }

  func testAnUnknownStateIsShownByItsContent() {
    var live = Samples.resting()
    live.state = .other("paused")
    XCTAssertEqual(SessionDisplay(live).title, "Squats")
    var none = Samples.watching()
    none.state = .other("paused")
    XCTAssertFalse(SessionDisplay(none).hasExercise)
    XCTAssertEqual(SessionDisplay(none).title, "Choose an exercise")
  }

  // MARK: pending weight and the notice

  func testPendingWeightWhenCoreHasNone() {
    let display = SessionDisplay(Samples.active(nextKg: nil), pendingWeightKg: 2.5)
    XCTAssertEqual(display.weight, "2.5 kg")
    XCTAssertEqual(display.weightCaption, "next: set 1 · set by hand")
  }

  func testTheNoticeEdges() {
    let notice = Notice(text: "Not counted: too fast", at: "2026-11-21T18:29:58.000Z")
    let at = Timestamp.date(notice.at)!
    // The phone's offset can put a fresh notice a moment in the future.
    XCTAssertEqual(SessionDisplay.notice(notice, serverNow: at.addingTimeInterval(-1)), "Not counted: too fast")
    XCTAssertNil(SessionDisplay.notice(notice, serverNow: at.addingTimeInterval(-2)))
    XCTAssertNil(SessionDisplay.notice(Notice(text: "x", at: "garbage"), serverNow: at))
  }

  func testVoiceOverLabels() {
    let en = Locale(identifier: "en_US")
    XCTAssertEqual(SessionDisplay.repsLabel("6"), "6 reps")
    XCTAssertEqual(SessionDisplay.repsLabel("1"), "1 rep")
    XCTAssertEqual(SessionDisplay.repsLabel("L 6 / R 5"), "Left 6, right 5 reps")
    XCTAssertEqual(SessionDisplay.restLabel(110, locale: en), "Rest, 1 minute, 50 seconds")
    XCTAssertEqual(SessionDisplay.workoutTimeLabel(32 * 60 + 14, locale: en), "Workout time, 32 minutes")
    XCTAssertEqual(SessionDisplay.workoutTimeLabel(nil, locale: en), "Workout time, not known")
  }

  func testAManualExerciseBetweenSetsOffersStartSet() {
    let display = SessionDisplay(Samples.walkResting())
    XCTAssertEqual(display.title, "Farmer's walk")
    XCTAssertEqual(display.subtitle, "Set 1 saved: 40 m · 60 kg")
    XCTAssertEqual(display.today.map(\.text), ["40 m · 60 kg"])
    XCTAssertEqual(display.weight, "60 kg")
    XCTAssertTrue(display.canStartSet)
    XCTAssertFalse(display.canEndSet)
  }

  func testAManualSetInProgressShowsItsTimer() {
    let display = SessionDisplay(Samples.walkInProgress())
    XCTAssertEqual(display.counter, .timer(since: Timestamp.date("2026-11-21T18:29:18.000Z")!))
    XCTAssertEqual(display.today.map(\.text), ["40 m · 60 kg", "…"])
    XCTAssertFalse(display.canStartSet)
    XCTAssertTrue(display.canEndSet)
    XCTAssertFalse(SessionDisplay(Samples.resting()).canStartSet)  // counted: the set starts with the first rep
  }

  func testABodyweightWeightIsAdded() {
    XCTAssertEqual(SessionDisplay(Samples.pullupReady()).weight, "+0 kg")
    XCTAssertEqual(SessionDisplay(Samples.pullupReady(), pendingWeightKg: 10).weight, "+10 kg")
  }

  func testTheSetTimeLabel() {
    XCTAssertEqual(SessionDisplay.setTimeLabel(42, locale: Locale(identifier: "en_US")), "Set time, 42 seconds")
  }

  func testTheHeartRateShowsWhileItIsAtMostThirtySecondsOldOnCoresClock() {
    let now = Timestamp.date(Samples.serverTime)!  // 18:30:00
    let reading = LiveHeartRate(bpm: 128, at: "2026-11-21T18:29:40.000Z")
    XCTAssertEqual(SessionDisplay.heartRate(reading, serverNow: now), "♥ 128")
    XCTAssertNil(SessionDisplay.heartRate(reading, serverNow: now.addingTimeInterval(11)))
    XCTAssertNil(SessionDisplay.heartRate(nil, serverNow: now))
  }
}
