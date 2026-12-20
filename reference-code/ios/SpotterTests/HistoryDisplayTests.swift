import XCTest

/// History's text (spec 2026-12-08 §3): a row per session, a session's sets by their measure, 🎥 for a clip.
final class HistoryDisplayTests: XCTestCase {
  private let gb = Locale(identifier: "en_GB")
  private let london = TimeZone(identifier: "Europe/London")!
  private let now = Timestamp.date(Samples.serverTime)!

  func testADayOfAnotherYearHasItsYear() {
    XCTAssertEqual(HistoryDisplay.day("2026-11-20T18:00:00.000Z", now: now, locale: gb, timeZone: london), "Fri 20 Nov")
    XCTAssertEqual(HistoryDisplay.day("2025-01-05T10:00:00.000Z", now: now, locale: gb, timeZone: london),
                   "Sun, 5 Jan 2025")
  }

  func testARowHasTheDayTheExercisesAndTheSetsAndTheLiveOneIsMarked() {
    let ended = SessionSummary(id: "a", startedAt: "2026-11-20T18:00:00.000Z", endedAt: "2026-11-20T18:48:00.000Z",
                               status: "ended", endedReason: "voice", exercises: ["squat", "farmers_walk"], sets: 7)
    XCTAssertEqual(HistoryDisplay.row(ended, now: now, locale: gb, timeZone: london),
                   HistoryDisplay.Row(id: "a", title: "Fri 20 Nov", subtitle: "Squats, Farmer's walk · 7 sets",
                                      live: false))
    let open = SessionSummary(id: "w1", startedAt: Samples.startedAt, endedAt: nil, status: "open", endedReason: nil,
                              exercises: [], sets: 0)
    XCTAssertEqual(HistoryDisplay.row(open, now: now, locale: gb, timeZone: london),
                   HistoryDisplay.Row(id: "w1", title: "Sat 21 Nov", subtitle: "0 sets", live: true))
  }

  func testASessionsSetsReadByMeasureWithAClipMark() {
    let detail = Samples.detail()
    XCTAssertEqual(detail.blocks.map(HistoryDisplay.title), ["Squats", "Farmer's walk", "Side plank"])
    XCTAssertEqual(HistoryDisplay.sets(detail.blocks[0]).map(\.text), ["8 reps · 100 kg", "7 reps · 100 kg"])
    XCTAssertEqual(HistoryDisplay.sets(detail.blocks[1]), [
      HistoryDisplay.SetLine(id: "m1", label: "Set 1", text: "40 m · 60 kg", clip: true),
      HistoryDisplay.SetLine(id: "m2", label: "Set 2", text: "35 m · 60 kg", clip: false),
    ])
    XCTAssertEqual(HistoryDisplay.sets(detail.blocks[2]).map(\.text), ["45 s"])
  }

  func testAnExerciseThisAppDoesNotKnowShowsCoresName() {
    let block = SessionDetail.Block(id: "b9", exerciseSlug: "kettlebell_swing", exerciseName: "Kettlebell swing",
                                    sets: [.init(id: "k1", position: 1, weightKg: 16, reps: 15)])
    XCTAssertEqual(HistoryDisplay.title(block), "Kettlebell swing")
    XCTAssertEqual(HistoryDisplay.sets(block).map(\.text), ["15 reps · 16 kg"])
  }

  func testABlockIsRelabelledOnlyToTheSameMeasureAndSides() {
    let detail = Samples.detail()
    XCTAssertEqual(HistoryDisplay.relabelOptions(detail.blocks[0]),
                   [.deadlift, .romanianDeadlift, .benchPress, .overheadPress, .chestFly, .deadBug, .dragonFlag,
                    .pullup])
    XCTAssertEqual(HistoryDisplay.relabelOptions(detail.blocks[1]), [])  // the only exercise in metres
  }
}
