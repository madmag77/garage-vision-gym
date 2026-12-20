import XCTest

/// The snapshot decodes from core's JSON as core writes it (Workout.view + Core.view), field for field.
final class LiveStateTests: XCTestCase {
  /// A set in progress: squats, set 3 open with 6 reps, two saved sets, a notice, one camera.
  static let setInProgressJSON = #"""
  {
    "state": "set",
    "server_time": "2026-11-21T18:30:00.000Z",
    "session": {"id": "6f1c1f9e-0d7a-4a59-9a3e-1b2c3d4e5f60", "started_at": "2026-11-21T17:58:00.000Z"},
    "exercise": {"slug": "squat", "name": "Squat", "category": "barbell", "views": "3d", "per_side": false,
                 "block_id": "0b5e2a8c-6a54-4c0e-9a87-55d0c3f1a001"},
    "sets": [
      {"id": "s1", "position": 1, "weight_kg": 100.0, "weight_source": "auto", "reps": 8, "partial_reps": 0,
       "reps_by_side": null, "started_at": "2026-11-21T18:10:00.000Z", "ended_at": "2026-11-21T18:10:40.000Z",
       "open": false},
      {"id": "s2", "position": 2, "weight_kg": 100.0, "weight_source": "voice", "reps": 8, "partial_reps": 1,
       "reps_by_side": null, "started_at": "2026-11-21T18:20:00.000Z", "ended_at": "2026-11-21T18:20:42.500Z",
       "open": false},
      {"id": "s3", "position": 3, "weight_kg": 100.0, "weight_source": "auto", "reps": 6, "partial_reps": 0,
       "reps_by_side": null, "started_at": "2026-11-21T18:29:30.000Z", "ended_at": null, "open": true}
    ],
    "next": null,
    "last_session": {"started_at": "2026-11-20T18:00:00.000Z",
                     "sets": [{"position": 1, "weight_kg": 97.5, "reps": 8, "reps_by_side": null}]},
    "rest_since": null,
    "last_rep_t": 1795285799.25,
    "notice": {"text": "Not counted: too fast", "at": "2026-11-21T18:29:58.000Z"},
    "vision": {"connected": true, "mode": "active", "exercise": "squat",
               "cameras": {"side": {"status": "ok", "message": ""}}, "warning": null},
    "version": "3f2a9c1b7d4e",
    "db_ok": true,
    "db_problem": null
  }
  """#

  /// No workout: what core sends between workouts, from a core older than `db_problem`.
  static let idleJSON = #"""
  {"state": "idle", "server_time": "2026-11-21T19:00:00.000Z", "session": null, "exercise": null, "sets": [],
   "next": null, "last_session": null, "rest_since": null, "last_rep_t": null, "notice": null,
   "vision": {"connected": false, "mode": null, "exercise": null, "cameras": {}, "warning": null},
   "version": "0.1.0", "db_ok": true}
  """#

  /// Dumbbell rows between sets, with the exercise's coaching and set 3's summary (form feedback).
  static let restingRowJSON = #"""
  {"state": "active", "server_time": "2026-11-21T18:30:00.000Z",
   "session": {"id": "w1", "started_at": "2026-11-21T17:58:00.000Z"},
   "exercise": {"slug": "dumbbell_row", "name": "Dumbbell row", "category": "dumbbell", "views": "3d",
                "per_side": true, "block_id": "b2"},
   "sets": [], "next": {"position": 4, "weight_kg": 35.0, "weight_source": "auto"}, "last_session": null,
   "rest_since": "2026-11-21T18:28:12.000Z", "last_rep_t": null, "notice": null,
   "vision": {"connected": true, "mode": "active", "exercise": "dumbbell_row", "cameras": {}, "warning": null},
   "version": "v", "db_ok": true, "db_problem": null,
   "coaching": {"cues": ["Shoulders level: no twist at the top", "Eyes 1 m ahead, flat back"], "targets": {}},
   "last_set": {"position": 3, "weight_kg": 35.0, "reps": 13, "reps_by_side": {"left": 6, "right": 7},
                "checks": [
                  {"key": "lowering", "label": "Lowering", "unit": "s", "digits": 1, "value": 0.8, "aim": {"min": 1.5},
                   "missed": 13, "measured": 13, "worst": {"rep": 9, "value": 0.5}},
                  {"key": "torso_rise", "label": "Torso rise", "unit": "°", "digits": 0, "value": 12.0,
                   "aim": {"max": 6.0}, "missed": 11, "measured": 13, "worst": {"rep": 12, "value": 19.0}}],
                "good": false, "headline": "Lowered too fast on all 13 reps. Torso lifted on 11."}}
  """#

  /// The same snapshot from a core before form checks (2026-11-24): `last_set` had fixed fields and no `checks`, and
  /// `coaching.targets` named its two numbers.
  static let restingRowBeforeChecksJSON = #"""
  {"state": "active", "server_time": "2026-11-21T18:30:00.000Z",
   "session": {"id": "w1", "started_at": "2026-11-21T17:58:00.000Z"},
   "exercise": {"slug": "dumbbell_row", "name": "Dumbbell row", "category": "dumbbell", "views": "3d",
                "per_side": true, "block_id": "b2"},
   "sets": [], "next": {"position": 4, "weight_kg": 35.0, "weight_source": "auto"}, "last_session": null,
   "rest_since": "2026-11-21T18:28:12.000Z", "last_rep_t": null, "notice": null,
   "vision": {"connected": true, "mode": "active", "exercise": "dumbbell_row", "cameras": {}, "warning": null},
   "version": "v", "db_ok": true, "db_problem": null,
   "coaching": {"cues": ["Shoulders level: no twist at the top", "Eyes 1 m ahead, flat back"],
                "targets": {"min_lower_s": 1.5, "max_torso_rise_deg": 6.0}},
   "last_set": {"position": 3, "weight_kg": 35.0, "reps": 13, "reps_by_side": {"left": 6, "right": 7},
                "lower_s": 0.8, "torso_rise_deg": 12.0, "targets": {"min_lower_s": 1.5, "max_torso_rise_deg": 6.0},
                "rushed": 13, "twist": 11, "good": false,
                "headline": "Lowered too fast on all 13 reps. Torso lifted on 11."}}
  """#

  func testTheCoachingAndTheLastSetDecode() throws {
    let live = try JSONDecoder().decode(LiveState.self, from: Data(Self.restingRowJSON.utf8))
    XCTAssertEqual(live.coaching?.cues, ["Shoulders level: no twist at the top", "Eyes 1 m ahead, flat back"])
    XCTAssertEqual(live.coaching?.targets, [:])
    let last = try XCTUnwrap(live.lastSet)
    XCTAssertEqual(last.position, 3)
    XCTAssertEqual(last.weightKg, 35)
    XCTAssertEqual(last.repsBySide, Sides(left: 6, right: 7))
    XCTAssertEqual(last.checks.map(\.key), ["lowering", "torso_rise"])
    XCTAssertEqual(last.checks[0], CheckSummary(key: "lowering", label: "Lowering", unit: "s", digits: 1, value: 0.8,
                                                aim: CheckAim(max: nil, min: 1.5), missed: 13, measured: 13,
                                                worst: WorstRep(rep: 9, value: 0.5)))
    XCTAssertEqual(last.checks[0].aim.min, 1.5)
    XCTAssertEqual(last.checks[1].value, 12)
    XCTAssertEqual(last.checks[1].aim, CheckAim(max: 6, min: nil))
    XCTAssertEqual(last.checks[1].worst, WorstRep(rep: 12, value: 19))
    XCTAssertFalse(last.good)
    XCTAssertEqual(last.headline, "Lowered too fast on all 13 reps. Torso lifted on 11.")
  }

  /// A core before form checks sends `last_set` without `checks`: this app can't show it, so it reads as nil (the
  /// section hides) and the rest of the snapshot, the old `coaching.targets` included, still decodes.
  func testALastSetFromACoreBeforeFormChecksIsDropped() throws {
    let live = try JSONDecoder().decode(LiveState.self, from: Data(Self.restingRowBeforeChecksJSON.utf8))
    XCTAssertNil(live.lastSet)
    XCTAssertEqual(live.coaching?.cues.count, 2)
    XCTAssertEqual(live.coaching?.targets, ["min_lower_s": 1.5, "max_torso_rise_deg": 6])
    XCTAssertEqual(live.state, .active)
    XCTAssertEqual(live.exercise?.slug, "dumbbell_row")
    XCTAssertEqual(live.next?.position, 4)
  }

  /// A check with no reading, one whose aim this app does not know, and one from a core that sends no `worst` (before
  /// 2026-11-28) still decode.
  func testACheckWithoutAValueOrAKnownAimDecodes() throws {
    let json = #"""
    {"key": "k", "label": "K", "unit": "s", "digits": 1, "value": null, "aim": {}, "missed": 0, "measured": 0}
    """#
    let check = try JSONDecoder().decode(CheckSummary.self, from: Data(json.utf8))
    XCTAssertNil(check.value)
    XCTAssertEqual(check.aim, CheckAim(max: nil, min: nil))
    XCTAssertNil(check.worst)
  }

  func testACoreWithoutFormFeedbackOrWithNoneDecodesToNil() throws {
    let old = try JSONDecoder().decode(LiveState.self, from: Data(Self.setInProgressJSON.utf8))
    XCTAssertNil(old.coaching)
    XCTAssertNil(old.lastSet)
    let none = Self.restingRowJSON
      .replacingOccurrences(of: #""coaching": {"#, with: #""coaching": null, "unused": {"#)
      .replacingOccurrences(of: #""last_set": {"#, with: #""last_set": null, "unused2": {"#)
    let live = try JSONDecoder().decode(LiveState.self, from: Data(none.utf8))
    XCTAssertNil(live.coaching)
    XCTAssertNil(live.lastSet)
  }

  /// A section a newer or buggy core sends in a shape this app does not know must not cost the whole live state.
  func testAMalformedCoachingOrLastSetReadsAsNilAndTheRestStillDecodes() throws {
    let badLastSet = Self.restingRowJSON.replacingOccurrences(of: #""reps": 13,"#, with: #""reps": "thirteen","#)
    var live = try JSONDecoder().decode(LiveState.self, from: Data(badLastSet.utf8))
    XCTAssertNil(live.lastSet)
    XCTAssertEqual(live.coaching?.cues.count, 2)
    XCTAssertEqual(live.state, .active)
    XCTAssertEqual(live.exercise?.slug, "dumbbell_row")
    XCTAssertEqual(live.next?.position, 4)
    let badCoaching = Self.restingRowJSON.replacingOccurrences(of: #""cues": ["#, with: #""cues": 7, "x": ["#)
    live = try JSONDecoder().decode(LiveState.self, from: Data(badCoaching.utf8))
    XCTAssertNil(live.coaching)
    XCTAssertEqual(live.lastSet?.position, 3)
    XCTAssertEqual(live.exercise?.slug, "dumbbell_row")
  }

  func testTheTargetsAreKeyedByCheck() throws {
    let json = #"{"cues": [], "targets": {"lean_back": 12}}"#
    let coaching = try JSONDecoder().decode(CoachingView.self, from: Data(json.utf8))
    XCTAssertEqual(coaching.targets, ["lean_back": 12])
  }

  func testASetInProgressDecodesFieldForField() throws {
    let live = try JSONDecoder().decode(LiveState.self, from: Data(Self.setInProgressJSON.utf8))
    XCTAssertEqual(live.state, .set)
    XCTAssertEqual(live.serverTime, "2026-11-21T18:30:00.000Z")
    XCTAssertEqual(live.session, SessionRef(id: "6f1c1f9e-0d7a-4a59-9a3e-1b2c3d4e5f60",
                                            startedAt: "2026-11-21T17:58:00.000Z"))
    XCTAssertEqual(live.exercise?.slug, "squat")
    XCTAssertEqual(live.exercise?.category, "barbell")
    XCTAssertEqual(live.exercise?.perSide, false)
    XCTAssertEqual(live.exercise?.blockId, "0b5e2a8c-6a54-4c0e-9a87-55d0c3f1a001")
    XCTAssertEqual(live.sets.count, 3)
    XCTAssertEqual(live.sets[1].weightSource, "voice")
    XCTAssertEqual(live.sets[1].partialReps, 1)
    XCTAssertEqual(live.sets[1].endedAt, "2026-11-21T18:20:42.500Z")
    XCTAssertEqual(live.openSet?.id, "s3")
    XCTAssertEqual(live.openSet?.reps, 6)
    XCTAssertEqual(live.lastClosedSet?.id, "s2")
    XCTAssertNil(live.next)
    XCTAssertEqual(live.lastSession?.sets.first?.weightKg, 97.5)
    XCTAssertNil(live.restSince)
    XCTAssertEqual(live.lastRepT, 1795285799.25)
    XCTAssertEqual(live.notice, Notice(text: "Not counted: too fast", at: "2026-11-21T18:29:58.000Z"))
    XCTAssertEqual(live.vision.cameras["side"], CameraStatus(status: "ok", message: ""))
    XCTAssertEqual(live.version, "3f2a9c1b7d4e")
    XCTAssertTrue(live.dbOk)
    XCTAssertNil(live.dbProblem)
  }

  func testIdleDecodesWithoutDbProblem() throws {
    let live = try JSONDecoder().decode(LiveState.self, from: Data(Self.idleJSON.utf8))
    XCTAssertEqual(live.state, .idle)
    XCTAssertNil(live.session)
    XCTAssertNil(live.exercise)
    XCTAssertEqual(live.sets, [])
    XCTAssertNil(live.openSet)
    XCTAssertFalse(live.vision.connected)
    XCTAssertNil(live.dbProblem)
  }

  func testPerSideRepsDecode() throws {
    let json = #"""
    {"id": "c1", "position": 1, "weight_kg": null, "weight_source": "auto", "reps": 12, "partial_reps": 0,
     "reps_by_side": {"left": 6, "right": 6}, "started_at": "2026-11-21T18:00:00.000Z", "ended_at": null,
     "open": true}
    """#
    let set = try JSONDecoder().decode(SetView.self, from: Data(json.utf8))
    XCTAssertEqual(set.repsBySide, Sides(left: 6, right: 6))
    XCTAssertNil(set.weightKg)
  }

  func testAnUnknownStateDecodesInsteadOfFailingTheSnapshot() throws {
    let json = Self.idleJSON.replacingOccurrences(of: "\"state\": \"idle\"", with: "\"state\": \"paused\"")
    let live = try JSONDecoder().decode(LiveState.self, from: Data(json.utf8))
    XCTAssertEqual(live.state, .other("paused"))
    let data = try JSONEncoder().encode(live)
    XCTAssertEqual(try JSONDecoder().decode(LiveState.self, from: data).state, .other("paused"))
  }

  func testMissingKeysInSidesAndCameraDefault() throws {
    XCTAssertEqual(try JSONDecoder().decode(Sides.self, from: Data(#"{"left": 5}"#.utf8)), Sides(left: 5, right: 0))
    XCTAssertEqual(try JSONDecoder().decode(CameraStatus.self, from: Data(#"{"status": "ok"}"#.utf8)),
                   CameraStatus(status: "ok", message: ""))
  }

  func testAWholeKiloWeightDecodesFromAnInteger() throws {
    let json = #"""
    {"id": "w1", "position": 1, "weight_kg": 105, "weight_source": "voice", "reps": 5, "partial_reps": 0,
     "reps_by_side": null, "started_at": null, "ended_at": null, "open": false}
    """#
    let set = try JSONDecoder().decode(SetView.self, from: Data(json.utf8))
    XCTAssertEqual(set.weightKg, 105.0)
    let next = try JSONDecoder().decode(NextSet.self, from: Data(#"{"position": 2, "weight_kg": 105, "weight_source": "voice"}"#.utf8))
    XCTAssertEqual(next.weightKg, 105.0)
  }

  func testEncodingRoundTripsWithCoresFieldNames() throws {
    let live = try JSONDecoder().decode(LiveState.self, from: Data(Self.setInProgressJSON.utf8))
    let data = try JSONEncoder().encode(live)
    XCTAssertEqual(try JSONDecoder().decode(LiveState.self, from: data), live)
    let object = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    for key in ["state", "server_time", "session", "exercise", "sets", "last_session", "last_rep_t", "notice",
                "vision", "version", "db_ok"] {
      XCTAssertNotNil(object[key], key)
    }
  }

  func testTimestampsReadCoresFormat() {
    let start = Timestamp.date("2026-11-21T17:58:00.000Z")
    XCTAssertEqual(start, Date(timeIntervalSince1970: 1_795_283_880))
    XCTAssertEqual(Timestamp.date("2026-11-21T17:58:00Z"), start)
    XCTAssertNil(Timestamp.date("yesterday"))
    XCTAssertNil(Timestamp.date(nil))
    XCTAssertEqual(Timestamp.minutes(from: "2026-11-21T17:58:00.000Z", to: "2026-11-21T18:30:59.999Z"), 32)
    XCTAssertNil(Timestamp.minutes(from: nil, to: "2026-11-21T18:30:00.000Z"))
  }

  /// A farmer's walk set in progress and one saved, from a core with manual exercises (backend plan, API contract).
  static let manualJSON = #"""
  {"state": "set", "server_time": "2026-11-21T18:30:00.000Z",
   "session": {"id": "w1", "started_at": "2026-11-21T17:58:00.000Z"},
   "exercise": {"slug": "farmers_walk", "name": "Farmer's walk", "category": "dumbbell", "views": null,
                "per_side": false, "measure": "distance", "manual": true, "block_id": "b3"},
   "sets": [
     {"id": "m1", "position": 1, "weight_kg": 60.0, "weight_source": "watch", "reps": 0, "partial_reps": 0,
      "reps_by_side": null, "distance_m": 40.0, "duration_s": null, "started_at": "2026-11-21T18:21:00.000Z",
      "ended_at": "2026-11-21T18:21:45.000Z", "open": false},
     {"id": "m2", "position": 2, "weight_kg": 60.0, "weight_source": "auto", "reps": 0, "partial_reps": 0,
      "reps_by_side": null, "distance_m": null, "duration_s": null, "started_at": "2026-11-21T18:29:18.000Z",
      "ended_at": null, "open": true}],
   "next": null,
   "last_session": {"started_at": "2026-11-20T18:00:00.000Z",
                    "sets": [{"position": 1, "weight_kg": 60.0, "reps": 0, "reps_by_side": null,
                              "distance_m": 35.0, "duration_s": null}]},
   "rest_since": null, "last_rep_t": null, "notice": null,
   "vision": {"connected": true, "mode": "watching", "exercise": null, "cameras": {}, "warning": null},
   "version": "v", "db_ok": true, "db_problem": null, "coaching": null, "last_set": null}
  """#

  func testAManualExerciseAndItsSetsDecode() throws {
    let live = try JSONDecoder().decode(LiveState.self, from: Data(Self.manualJSON.utf8))
    XCTAssertEqual(live.exercise?.measure, .distance)
    XCTAssertEqual(live.exercise?.manual, true)
    XCTAssertNil(live.exercise?.views)
    XCTAssertEqual(live.sets[0].distanceM, 40)
    XCTAssertNil(live.sets[0].durationS)
    XCTAssertEqual(live.openSet?.startedAt, "2026-11-21T18:29:18.000Z")
    XCTAssertEqual(live.lastSession?.sets.first?.distanceM, 35)
  }

  func testACoreBeforeManualExercisesReadsAsCountedReps() throws {
    let live = try JSONDecoder().decode(LiveState.self, from: Data(Self.setInProgressJSON.utf8))
    XCTAssertEqual(live.exercise?.measure, .reps)
    XCTAssertEqual(live.exercise?.manual, false)
    XCTAssertEqual(live.exercise?.views, "3d")
    XCTAssertNil(live.sets[0].distanceM)
    XCTAssertNil(live.lastSession?.sets.first?.durationS)
  }

  func testAnUnknownMeasureReadsAsReps() throws {
    let json = #"{"slug": "x", "name": "X", "category": "barbell", "views": "3d", "per_side": false, "measure": "kg", "block_id": "b"}"#
    XCTAssertEqual(try JSONDecoder().decode(CurrentExercise.self, from: Data(json.utf8)).measure, .reps)
  }

  func testTheHeartRateAndEachSetsNumbersDecode() throws {
    let json = Self.setInProgressJSON
      .replacingOccurrences(of: #""db_problem": null"#,
                            with: #""db_problem": null, "heart_rate": {"bpm": 128, "at": "2026-11-21T18:29:58.000Z"}"#)
      .replacingOccurrences(of: #""reps_by_side": null, "started_at": "2026-11-21T18:10:00.000Z""#,
                            with: #""reps_by_side": null, "hr_start": 96, "hr_avg": 131, "hr_max": 152, "started_at": "2026-11-21T18:10:00.000Z""#)
    let live = try JSONDecoder().decode(LiveState.self, from: Data(json.utf8))
    XCTAssertEqual(live.heartRate, LiveHeartRate(bpm: 128, at: "2026-11-21T18:29:58.000Z"))
    XCTAssertEqual(live.sets[0].hrStart, 96)
    XCTAssertEqual(live.sets[0].hrAvg, 131)
    XCTAssertEqual(live.sets[0].hrMax, 152)
    XCTAssertNil(live.sets[1].hrAvg)
  }

  func testACoreWithoutHeartRateOrWithABadOneStillDecodes() throws {
    XCTAssertNil(try JSONDecoder().decode(LiveState.self, from: Data(Self.setInProgressJSON.utf8)).heartRate)
    let bad = Self.setInProgressJSON.replacingOccurrences(of: #""db_problem": null"#,
                                                          with: #""db_problem": null, "heart_rate": "fast""#)
    let live = try JSONDecoder().decode(LiveState.self, from: Data(bad.utf8))
    XCTAssertNil(live.heartRate)
    XCTAssertEqual(live.openSet?.id, "s3")
  }
}
