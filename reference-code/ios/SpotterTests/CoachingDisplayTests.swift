import XCTest

/// The session screen's form-feedback sections (form-feedback spec §7): between sets only.
final class CoachingDisplayTests: XCTestCase {
  /// One number per check core sends, in its order, each at core's digits with its aim.
  func testBetweenSetsTheLastSetAndTheCuesShow() throws {
    let display = CoachingDisplay(Samples.restingRow())
    let last = try XCTUnwrap(display.lastSet)
    XCTAssertEqual(last.title, "Last set · set 3 · L 6 · R 7")
    XCTAssertEqual(last.headline, "Lowered too fast on all 13 reps. Torso lifted on 11.")
    XCTAssertFalse(last.good)
    XCTAssertEqual(last.numbers, [
      .init(id: "lowering", label: "Lowering", value: "0.8 s", aim: "aim 1.5 s+",
            missedRep: "rep 9: 0.5 s · 13 missed", met: false,
            spoken: "Lowering 0.8 seconds, aim 1.5 seconds or more, rep 9 was 0.5 seconds, 13 reps missed"),
      .init(id: "torso_rise", label: "Torso rise", value: "12°", aim: "aim 6° or less",
            missedRep: "rep 12: 19° · 11 missed", met: false,
            spoken: "Torso rise 12 degrees, aim 6 degrees or less, rep 12 was 19 degrees, 11 reps missed"),
    ])
    XCTAssertEqual(display.cues, Samples.rowCoaching.cues)
    XCTAssertFalse(display.isEmpty)
  }

  func testBothSectionsHideDuringASet() {
    var live = Samples.restingRow()
    live.state = .set
    live.sets.append(SetView(id: "s4", position: 4, weightKg: 35, weightSource: "auto", reps: 2, partialReps: 0,
                             repsBySide: Sides(left: 1, right: 1), startedAt: "2026-11-21T18:29:30.000Z",
                             endedAt: nil, open: true))
    XCTAssertTrue(CoachingDisplay(live).isEmpty)
  }

  func testNothingShowsWithoutAnExerciseOrFromAnOlderCore() {
    var watching = Samples.watching()
    watching.coaching = Samples.rowCoaching
    XCTAssertTrue(CoachingDisplay(watching).isEmpty)
    XCTAssertTrue(CoachingDisplay(Samples.resting()).isEmpty)
  }

  func testCuesShowWithoutALastSet() {
    var live = Samples.restingRow()
    live.lastSet = nil
    let display = CoachingDisplay(live)
    XCTAssertNil(display.lastSet)
    XCTAssertEqual(display.cues.count, 4)
  }

  /// A new exercise's check shows with no code of its own: the screen names no check.
  func testAPressCheckShowsLikeAnyOther() throws {
    var live = Samples.restingRow()
    live.lastSet?.checks = [CheckSummary(key: "lean_back", label: "Lean back", unit: "°", digits: 0, value: 9,
                                         aim: CheckAim(max: 10, min: nil), missed: 0, measured: 8)]
    let last = try XCTUnwrap(CoachingDisplay(live).lastSet)
    XCTAssertEqual(last.numbers, [
      .init(id: "lean_back", label: "Lean back", value: "9°", aim: "aim 10° or less", met: true,
            spoken: "Lean back 9 degrees, aim 10 degrees or less"),
    ])
  }

  func testACheckWithoutAReadingIsADash() throws {
    var live = Samples.restingRow()
    live.lastSet?.checks[1].value = nil
    live.lastSet?.checks[1].measured = 0
    live.lastSet?.repsBySide = nil
    let last = try XCTUnwrap(CoachingDisplay(live).lastSet)
    XCTAssertEqual(last.title, "Last set · set 3 · 13 reps")
    XCTAssertEqual(last.numbers[1], .init(id: "torso_rise", label: "Torso rise", value: "—", aim: "aim 6° or less",
                                          met: nil, spoken: "Torso rise not measured, aim 6 degrees or less"))
  }

  /// Core says at most or at least; an aim with neither (a newer core's) shows no aim rather than a wrong one.
  func testAnAimWithNeitherBoundShowsNoAim() throws {
    var live = Samples.restingRow()
    live.lastSet?.checks[0].aim = CheckAim(max: nil, min: nil)
    live.lastSet?.checks[0].worst = nil
    let number = try XCTUnwrap(CoachingDisplay(live).lastSet?.numbers.first)
    XCTAssertEqual(number.aim, "")
    XCTAssertEqual(number.spoken, "Lowering 0.8 seconds")
  }

  /// `Kilos.text` makes a whole aim an `Int`, which traps beyond `Int`'s range: a huge aim is written as it is.
  func testAHugeAimIsShownWithoutTrapping() throws {
    var live = Samples.restingRow()
    live.lastSet?.checks[1].aim = CheckAim(max: 1e20, min: nil)
    let number = try XCTUnwrap(CoachingDisplay(live).lastSet?.numbers.last)
    XCTAssertEqual(number.aim, "aim 1e+20° or less")
  }

  /// Core rounds to the check's digits; the phone shows its number at those digits and rounds nothing again, so a
  /// whole number keeps its decimals and a float's noise from JSON is cut.
  func testCoresNumbersAreShownAtTheirDigits() throws {
    var live = Samples.restingRow()
    live.lastSet?.checks[0].value = 2
    live.lastSet?.checks[1].value = 3
    XCTAssertEqual(try XCTUnwrap(CoachingDisplay(live).lastSet).numbers.map(\.value), ["2.0 s", "3°"])
    live.lastSet?.checks[0].value = 0.30000000000000004
    live.lastSet?.checks[1].value = -2
    XCTAssertEqual(try XCTUnwrap(CoachingDisplay(live).lastSet).numbers.map(\.value), ["0.3 s", "-2°"])
    // A tiny negative that rounds to zero is "0", never "-0".
    live.lastSet?.checks[0].value = -0.01
    live.lastSet?.checks[1].value = -0.0
    XCTAssertEqual(try XCTUnwrap(CoachingDisplay(live).lastSet).numbers.map(\.value), ["0.0 s", "0°"])
  }

  /// The median can meet the aim while a rep missed it (a squat set: median 1.0 s, aim 0.8 s+, rep 1 at 0.6 s), so an
  /// amber tile names the rep furthest from the aim, with how many missed when more than one did.
  func testAnAmberNumberNamesItsWorstRep() throws {
    var live = Samples.restingRow()
    live.lastSet?.checks = [
      CheckSummary(key: "descent", label: "Descent", unit: "s", digits: 1, value: 1.0,
                   aim: CheckAim(max: nil, min: 0.8), missed: 1, measured: 5, worst: WorstRep(rep: 1, value: 0.6)),
      CheckSummary(key: "lean", label: "Forward lean", unit: "°", digits: 0, value: 40,
                   aim: CheckAim(max: 45, min: nil), missed: 2, measured: 5, worst: WorstRep(rep: 3, value: 52)),
    ]
    let last = try XCTUnwrap(CoachingDisplay(live).lastSet)
    XCTAssertEqual(last.numbers, [
      .init(id: "descent", label: "Descent", value: "1.0 s", aim: "aim 0.8 s+", missedRep: "rep 1: 0.6 s",
            met: false, spoken: "Descent 1.0 seconds, aim 0.8 seconds or more, rep 1 was 0.6 seconds"),
      .init(id: "lean", label: "Forward lean", value: "40°", aim: "aim 45° or less",
            missedRep: "rep 3: 52° · 2 missed", met: false,
            spoken: "Forward lean 40 degrees, aim 45 degrees or less, rep 3 was 52 degrees, 2 reps missed"),
    ])
  }

  /// A green tile names no rep, and neither does a miss from a core that sends no `worst` (before 2026-11-28).
  func testNoWorstRepWithoutAMissOrFromAnOlderCore() throws {
    var live = Samples.restingRow()
    live.lastSet?.checks[0].missed = 0
    live.lastSet?.checks[0].worst = nil
    live.lastSet?.checks[1].worst = nil
    let last = try XCTUnwrap(CoachingDisplay(live).lastSet)
    XCTAssertEqual(last.numbers.map(\.missedRep), [nil, nil])
    XCTAssertEqual(last.numbers.map(\.met), [true, false])
    XCTAssertEqual(last.numbers[1].spoken, "Torso rise 12 degrees, aim 6 degrees or less")
  }

  /// Decision 13: a number is amber when reps missed the check, green when none did, and dim without a reading: not
  /// by whether the median meets the aim.
  func testANumberIsAmberOnlyWhenRepsMissed() throws {
    var live = Samples.restingRow()
    live.lastSet?.reps = 1
    live.lastSet?.repsBySide = nil
    // The median is on the aim, but reps still missed it: amber.
    live.lastSet?.checks[0].value = 1.5
    live.lastSet?.checks[0].missed = 2
    // The median misses the aim, but no rep did: green.
    live.lastSet?.checks[1].value = 8
    live.lastSet?.checks[1].missed = 0
    var last = try XCTUnwrap(CoachingDisplay(live).lastSet)
    XCTAssertEqual(last.title, "Last set · set 3 · 1 rep")
    XCTAssertEqual(last.numbers.map(\.value), ["1.5 s", "8°"])
    XCTAssertEqual(last.numbers.map(\.met), [false, true])
    // No reading: dim, whatever the count.
    live.lastSet?.checks[0].value = nil
    live.lastSet?.checks[0].missed = 0
    last = try XCTUnwrap(CoachingDisplay(live).lastSet)
    XCTAssertEqual(last.numbers.first?.met, nil)
    XCTAssertEqual(last.numbers.first?.value, "—")
  }
}
