import XCTest

/// Progress's text and layout (spec 2026-12-18 §1).
final class ProgressDisplayTests: XCTestCase {
  private let gb = Locale(identifier: "en_GB")
  private let now = Timestamp.date(Samples.serverTime)!  // Sat 21 Nov 2026
  private var london: Calendar {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = TimeZone(identifier: "Europe/London")!
    calendar.locale = gb
    calendar.firstWeekday = 2
    return calendar
  }

  func testTheMonthsGoBackToTheFirstWorkoutInWholeWeeks() throws {
    let months = ProgressDisplay.months(Samples.trainingDays(), now: now, calendar: london, locale: gb)
    XCTAssertEqual(months.map(\.title), ["November 2026", "October 2026", "September 2026"])
    XCTAssertEqual(months.map(\.count), ["3 workouts", "No workouts", "1 workout"])
    let november = months[0].cells
    XCTAssertEqual(november.count, 42)  // the 1st is a Sunday: six blanks before it
    XCTAssertEqual(november.prefix(7).map { $0?.number }, [nil, nil, nil, nil, nil, nil, 1])
    let days = november.compactMap { $0 }
    XCTAssertEqual(days.map(\.number), Array(1...30))
    XCTAssertEqual(days.filter { !$0.workouts.isEmpty }.map(\.number), [2, 20])
    XCTAssertEqual(days[19].workouts.map(\.sessionId), ["c", "d"])  // in the order they went
    XCTAssertEqual(days[19].name, "Friday 20 November")
    XCTAssertEqual(days.filter(\.today).map(\.number), [21])
  }

  func testADayIsThePhonesLocalDay() {
    let late = [TrainingDay(sessionId: "x", startedAt: "2026-07-31T23:30:00.000Z", sets: 1)]  // 00:30 in London
    let months = ProgressDisplay.months(late, now: now, calendar: london, locale: gb)
    XCTAssertEqual(months.last?.title, "August 2026")
    XCTAssertEqual(months.last?.cells.compactMap { $0 }.first?.workouts.count, 1)
  }

  func testWithoutWorkoutsThereIsThisMonth() {
    XCTAssertEqual(ProgressDisplay.months([], now: now, calendar: london, locale: gb).map(\.count), ["No workouts"])
    XCTAssertEqual(ProgressDisplay.weekdays(london), ["M", "T", "W", "T", "F", "S", "S"])
  }

  func testAChoiceAndAnExerciseRow() {
    XCTAssertEqual(ProgressDisplay.choice(Samples.trainingDays()[0], locale: gb, timeZone: london.timeZone),
                   "18:05 · 7 sets")
    let rows = Samples.progressExercises()
    XCTAssertEqual(rows.map { ProgressDisplay.name($0.slug, $0.name) }, ["Bench press", "Leg press"])
    XCTAssertEqual(rows.map { ProgressDisplay.subtitle($0, now: now, locale: gb, timeZone: london.timeZone) },
                   ["4 workouts · last Fri 20 Nov", "1 workout · last Sun, 2 Nov 2025"])
  }

  private func week(_ back: Int, _ sets: MuscleSets = Samples.muscleSets()) -> ProgressDisplay.MuscleWeek {
    ProgressDisplay.week(sets, back: back, now: now, calendar: london, locale: gb)
  }

  func testAWeeksSetsCountWholeForAMainMuscleAndHalfForAHelpingOne() {
    let week = week(0)  // from Monday 16 November: 3 benches, 3 dips, 3 squats
    XCTAssertEqual(week.title, "This week")
    XCTAssertEqual(week.rows.map(\.name), ["Shoulders", "Chest", "Triceps", "Glutes", "Quads", "Calves"])
    XCTAssertEqual(week.rows.map(\.sets), [3, 4.5, 4.5, 1.5, 3, 1.5])
    XCTAssertEqual(week.most, 4.5)
    XCTAssertEqual(week.rows[1].exercises, ["Bench press 3", "Dip 1½"])
    XCTAssertEqual(week.rows[2].exercises, ["Dip 3", "Bench press 1½"])
    XCTAssertEqual(week.rows[0].exercises, ["Bench press 1½", "Dip 1½"])
  }

  func testTheUsualWeekIsTheMeanOfTheWeeksBeforeSinceTrainingBegan() throws {
    // Seven weeks from the first workout's (28 September): 4 benches and 8 squats in them.
    let rows = week(0).rows
    XCTAssertEqual(try XCTUnwrap(rows[1].usual), 4.0 / 7, accuracy: 1e-9)
    XCTAssertEqual(rows.map(ProgressDisplay.sets), ["3 · usually ½", "4½ · usually ½", "4½ · usually ½",
                                                    "1½ · usually ½", "3 · usually 1", "1½ · usually ½"])
    let first = week(7)
    XCTAssertFalse(first.hasEarlier)
    XCTAssertEqual(first.rows.map(ProgressDisplay.sets), ["4", "8", "4"])  // nothing before it to compare with
  }

  func testAnEarlierWeekKeepsTheMusclesItMissed() {
    let last = week(1)
    XCTAssertEqual(last.title, "Last week")
    XCTAssertTrue(last.hasEarlier)
    XCTAssertEqual(last.rows.map(\.name), ["Shoulders", "Chest", "Triceps", "Glutes", "Quads", "Calves"])
    XCTAssertEqual(last.rows.map(\.sets), [2, 4, 2, 0, 0, 0])
    XCTAssertEqual(last.rows[4].exercises, [])
    XCTAssertEqual(week(2).title, "2 – 8 Nov")
    XCTAssertEqual(week(3).title, "26 Oct – 1 Nov")
  }

  func testWithoutSetsThereIsNoRow() {
    let empty = week(0, MuscleSets(exercises: [:], workouts: []))
    XCTAssertEqual(empty, .init(title: "This week", rows: [], most: 1, hasEarlier: false))
    XCTAssertEqual([0, 0.5, 1, 2.6, 12.2].map(ProgressDisplay.halves), ["0", "½", "1", "2½", "12"])
  }

  func testTheMusclesAnExerciseWorks() {
    var bench = Samples.benchProgress()
    XCTAssertEqual(ProgressDisplay.worked(bench, locale: gb), "Chest, helped by shoulders and triceps")
    bench.secondary = []
    XCTAssertEqual(ProgressDisplay.worked(bench, locale: gb), "Chest")
    bench.primary = []
    XCTAssertNil(ProgressDisplay.worked(bench, locale: gb))
  }

  func testTheRecordsSayTheirSetAndDay() {
    var bench = Samples.benchProgress()
    let tiles = ProgressDisplay.tiles(bench, now: now, locale: gb, timeZone: london.timeZone)
    XCTAssertEqual(tiles.map(\.title), ["Heaviest weight", "One rep max (est.)", "Best set volume", "Workout volume"])
    XCTAssertEqual(tiles.map(\.value), ["70 kg", "81.7 kg", "750 kg", "1620 kg"])
    XCTAssertEqual(tiles.map(\.detail), ["70 kg × 5 · Wed 30 Sep", "70 kg × 5 · Wed 30 Sep",
                                         "50 kg × 15 · Wed, 1 Oct 2025", "Mon 2 Nov"])
    bench.perSide = true  // its reps are both arms' together: left out
    XCTAssertEqual(ProgressDisplay.tiles(bench, now: now, locale: gb, timeZone: london.timeZone)[0].detail,
                   "Wed 30 Sep")
  }

  func testValuesReadByTheirMetric() {
    XCTAssertEqual(ProgressDisplay.value(25, .weight, category: "bodyweight"), "+25 kg")
    XCTAssertEqual(ProgressDisplay.value(12, .reps, category: "bodyweight"), "12 reps")
    XCTAssertEqual(ProgressDisplay.value(40, .distance, category: "dumbbell"), "40 m")
    XCTAssertEqual(ProgressDisplay.value(45, .duration, category: "bodyweight"), "45 s")
    XCTAssertEqual(ProgressDisplay.value(75, .duration, category: "bodyweight"), "1:15")
    XCTAssertEqual(ProgressDisplay.title(.weight, category: "bodyweight"), "Most added weight")
  }

  func testTheChartHasTheSpansWorkoutsThatHaveTheMetric() {
    let bench = Samples.benchProgress()
    func ids(_ metric: ProgressMetric, _ span: ProgressFeature.Span) -> [String] {
      ProgressDisplay.dots(bench, metric, span, now: now, calendar: london).map(\.id)
    }
    XCTAssertEqual(ids(.weight, .all), ["z", "a", "b", "d"])
    XCTAssertEqual(ids(.oneRepMax, .all), ["a", "b", "d"])
    XCTAssertEqual(ids(.weight, .year), ["a", "b", "d"])
    let all = ProgressDisplay.dots(bench, .weight, .all, now: now, calendar: london)
    XCTAssertEqual(all.map(\.run), [0, 1, 1, 1])  // a year's break: no line across it
    XCTAssertEqual(all.map(\.alone), [true, false, false, false])
    let dots = ProgressDisplay.dots(bench, .weight, .quarter, now: now, calendar: london)
    XCTAssertEqual(ProgressDisplay.nearest(dots, to: Timestamp.date("2026-11-05T00:00:00.000Z")!)?.id, "b")
    XCTAssertNil(ProgressDisplay.nearest([], to: now))
  }
}
