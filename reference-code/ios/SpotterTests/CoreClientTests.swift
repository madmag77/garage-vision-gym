import ConcurrencyExtras
import XCTest

/// The REST client against a stub server: what each call sends, and how each of core's answers comes back.
final class CoreClientTests: XCTestCase {

  // MARK: - stub

  /// Answers every request with `Stub.answer` and records what was asked.
  final class Stub: URLProtocol {
    struct Answer {
      var status: Int
      var body: String
    }

    struct Seen {
      var method: String
      var url: URL
      var authorization: String?
      var contentType: String?
      var timeout: TimeInterval
      var body: [String: Any]?
    }

    private static let _answer = LockIsolated(Answer(status: 200, body: "{}"))
    private static let _failure = LockIsolated<URLError?>(nil)
    private static let _seen = LockIsolated<[Seen]>([])

    static var answer: Answer {
      get { _answer.value }
      set { _answer.setValue(newValue) }
    }

    /// When set, the request fails with this error instead (no answer).
    static var failure: URLError? {
      get { _failure.value }
      set { _failure.setValue(newValue) }
    }

    static var seen: [Seen] {
      get { _seen.value }
      set { _seen.setValue(newValue) }
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
      Stub._seen.withValue {
        $0.append(Seen(method: request.httpMethod ?? "?", url: request.url!,
                       authorization: request.value(forHTTPHeaderField: "Authorization"),
                       contentType: request.value(forHTTPHeaderField: "Content-Type"),
                       timeout: request.timeoutInterval, body: Self.jsonBody(of: request)))
      }
      if let failure = Stub.failure {
        client?.urlProtocol(self, didFailWithError: failure)
        return
      }
      let response = HTTPURLResponse(url: request.url!, statusCode: Stub.answer.status, httpVersion: "HTTP/1.1",
                                     headerFields: ["Content-Type": "application/json"])!
      client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
      client?.urlProtocol(self, didLoad: Data(Stub.answer.body.utf8))
      client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}

    /// URLSession hands a URLProtocol the body as a stream, not `httpBody`.
    static func jsonBody(of request: URLRequest) -> [String: Any]? {
      var data = request.httpBody ?? Data()
      if data.isEmpty, let stream = request.httpBodyStream {
        stream.open()
        defer { stream.close() }
        var buffer = [UInt8](repeating: 0, count: 4096)
        while stream.hasBytesAvailable {
          let n = stream.read(&buffer, maxLength: buffer.count)
          if n <= 0 { break }
          data.append(buffer, count: n)
        }
      }
      guard !data.isEmpty else { return nil }
      return try? JSONSerialization.jsonObject(with: data) as? [String: Any]
    }
  }

  private let credentials = Credentials(server: URL(string: "http://gym-box.local:8090")!, token: "t0k3n")
  private var client: CoreClient!

  override func setUp() {
    super.setUp()
    Stub.answer = Stub.Answer(status: 200, body: LiveStateTests.idleJSON)
    Stub.failure = nil
    Stub.seen = []
    client = CoreClient.live(session: CoreHTTP.makeSession(protocolClasses: [Stub.self]))
  }

  private func expectError(_ expected: CoreError, file: StaticString = #filePath, line: UInt = #line,
                           _ call: () async throws -> Void) async {
    do {
      try await call()
      XCTFail("expected \(expected)", file: file, line: line)
    } catch {
      XCTAssertEqual(error as? CoreError, expected, file: file, line: line)
    }
  }

  // MARK: - requests

  func testCurrentSendsTheBearerTokenWithAnEightSecondTimeout() async throws {
    let live = try await client.current(credentials)
    XCTAssertEqual(live.state, .idle)
    let seen = try XCTUnwrap(Stub.seen.first)
    XCTAssertEqual(seen.method, "GET")
    XCTAssertEqual(seen.url.absoluteString, "http://gym-box.local:8090/sessions/current")
    XCTAssertEqual(seen.authorization, "Bearer t0k3n")
    XCTAssertEqual(seen.timeout, 8)
  }

  func testTheSessionGivesUpAfterEightSeconds() {
    let configuration = CoreHTTP.makeSession().configuration
    XCTAssertEqual(configuration.timeoutIntervalForRequest, 8)
    XCTAssertEqual(configuration.timeoutIntervalForResource, 8)
    XCTAssertFalse(configuration.waitsForConnectivity)
    XCTAssertNil(configuration.urlCache)
    XCTAssertEqual(configuration.requestCachePolicy, .reloadIgnoringLocalCacheData)
    XCTAssertFalse(configuration.httpShouldSetCookies)
  }

  func testSiriRequestsSayTheyCameFromSiri() {
    // core logs it next to the exercise chosen: a wrong exercise from Siri is told from a tap
    let siri = CoreHTTP.makeSession(timeout: 4, via: "siri").configuration
    XCTAssertEqual(siri.httpAdditionalHeaders?["X-Spotter-Via"] as? String, "siri")
    XCTAssertNil(CoreHTTP.makeSession().configuration.httpAdditionalHeaders?["X-Spotter-Via"])
  }

  func testHealthSendsNoToken() async throws {
    Stub.answer = Stub.Answer(status: 200, body: #"{"ok": true, "version": "3f2a9c1b7d4e", "db": true, "vision": false, "state": "idle"}"#)
    let health = try await client.health(credentials.server)
    XCTAssertEqual(health, Health(ok: true, version: "3f2a9c1b7d4e"))
    XCTAssertEqual(Stub.seen.first?.url.absoluteString, "http://gym-box.local:8090/healthz")
    XCTAssertNil(Stub.seen.first?.authorization)
  }

  func testStartSaysWhetherItCreatedTheWorkout() async throws {
    Stub.answer = Stub.Answer(status: 201, body: LiveStateTests.setInProgressJSON)
    let created = try await client.start(credentials)
    XCTAssertTrue(created.created)
    XCTAssertEqual(Stub.seen.last?.method, "POST")
    XCTAssertEqual(Stub.seen.last?.url.path, "/sessions")

    Stub.answer = Stub.Answer(status: 200, body: LiveStateTests.setInProgressJSON)
    let found = try await client.start(credentials)
    XCTAssertFalse(found.created)
    XCTAssertEqual(found.state.session?.startedAt, "2026-11-21T17:58:00.000Z")
  }

  func testSelectExerciseSendsTheSlug() async throws {
    _ = try await client.selectExercise(credentials, .benchPress)
    XCTAssertEqual(Stub.seen.last?.url.path, "/sessions/current/exercise")
    XCTAssertEqual(Stub.seen.last?.body?["slug"] as? String, "bench_press")
  }

  func testSetWeightSendsKilosAndSource() async throws {
    _ = try await client.setWeight(credentials, 102.5, .voice)
    XCTAssertEqual(Stub.seen.last?.url.path, "/sessions/current/weight")
    XCTAssertEqual(Stub.seen.last?.body?["kg"] as? Double, 102.5)
    XCTAssertEqual(Stub.seen.last?.body?["source"] as? String, "voice")
  }

  func testEndSetPostsToTheSet() async throws {
    _ = try await client.endSet(credentials)
    XCTAssertEqual(Stub.seen.last?.method, "POST")
    XCTAssertEqual(Stub.seen.last?.url.path, "/sessions/current/set/end")
  }

  func testEndSessionSendsTheReasonAndReadsTheEndedSession() async throws {
    Stub.answer = Stub.Answer(status: 200, body: #"""
    {"state": "idle", "server_time": "2026-11-21T18:46:30.100Z", "session": null, "exercise": null, "sets": [],
     "next": null, "last_session": null, "rest_since": null, "last_rep_t": null, "notice": null,
     "vision": {"connected": true, "mode": "off", "exercise": null, "cameras": {}, "warning": null},
     "version": "0.1.0", "db_ok": true, "db_problem": null,
     "ended_session": {"id": "abc", "started_at": "2026-11-21T17:58:00.000Z", "ended_at": "2026-11-21T18:46:30.000Z",
                       "ended_reason": "voice"}}
    """#)
    let result = try await client.endSession(credentials, .voice)
    XCTAssertEqual(Stub.seen.last?.url.path, "/sessions/current/end")
    XCTAssertEqual(Stub.seen.last?.body?["reason"] as? String, "voice")
    XCTAssertEqual(result.state.state, .idle)
    XCTAssertEqual(result.ended, EndedSession(id: "abc", startedAt: "2026-11-21T17:58:00.000Z",
                                              endedAt: "2026-11-21T18:46:30.000Z", endedReason: "voice"))
  }

  func testSessionsAsksForTheLimit() async throws {
    Stub.answer = Stub.Answer(status: 200, body: #"[{"id": "abc", "started_at": "2026-11-20T18:00:00.000Z", "ended_at": "2026-11-20T18:48:00.000Z", "status": "ended", "ended_reason": "voice", "exercises": ["squat"], "sets": 4}]"#)
    let sessions = try await client.sessions(credentials, 1)
    XCTAssertEqual(Stub.seen.last?.url.absoluteString, "http://gym-box.local:8090/sessions?limit=1")
    XCTAssertEqual(sessions.first?.sets, 4)
    XCTAssertEqual(sessions.first?.endedAt, "2026-11-20T18:48:00.000Z")
  }

  func testSessionDetailCountsExercisesAndSets() async throws {
    Stub.answer = Stub.Answer(status: 200, body: #"""
    {"id": "abc", "started_at": "2026-11-21T17:58:00.000Z", "ended_at": "2026-11-21T18:46:00.000Z",
     "status": "ended", "ended_reason": "voice", "health_workout": null, "blocks": [
       {"id": "b1", "exercise_slug": "squat", "position": 1, "started_at": null, "ended_at": null,
        "exercise_name": "Squat", "per_side": false, "sets": [{"id": "s1"}, {"id": "s2"}]},
       {"id": "b2", "exercise_slug": "bench_press", "position": 2, "started_at": null, "ended_at": null,
        "exercise_name": "Bench press", "per_side": false, "sets": [{"id": "s3"}]},
       {"id": "b3", "exercise_slug": "squat", "position": 3, "started_at": null, "ended_at": null,
        "exercise_name": "Squat", "per_side": false, "sets": [{"id": "s4"}]}]}
    """#)
    let detail = try await client.session(credentials, "abc")
    XCTAssertEqual(Stub.seen.last?.url.path, "/sessions/abc")
    XCTAssertEqual(detail.exerciseCount, 2)
    XCTAssertEqual(detail.setCount, 4)
  }

  // MARK: - errors

  func testNoAnswerIsUnreachable() async {
    Stub.failure = URLError(.cannotConnectToHost)
    await expectError(.unreachable) { _ = try await self.client.current(self.credentials) }
    Stub.failure = URLError(.timedOut)
    await expectError(.unreachable) { _ = try await self.client.current(self.credentials) }
  }

  func testCancellationIsNotUnreachable() async {
    Stub.failure = URLError(.cancelled)
    do {
      _ = try await client.current(credentials)
      XCTFail("expected cancellation")
    } catch {
      XCTAssertTrue(error is CancellationError, "got \(error)")
    }
  }

  func testABodyThatCannotBeEncodedIsMalformedAndSendsNothing() async {
    await expectError(.malformed) { _ = try await self.client.setWeight(self.credentials, .nan, .voice) }
    XCTAssertTrue(Stub.seen.isEmpty)
  }

  func testAPostWithABodySaysItIsJSON() async throws {
    _ = try await client.setWeight(credentials, 60, .voice)
    XCTAssertEqual(Stub.seen.last?.contentType, "application/json")
  }

  func testAnHTMLBadGatewayIsRejectedWithoutDetail() async {
    Stub.answer = Stub.Answer(status: 502, body: "<html>bad gateway</html>")
    await expectError(.rejected(status: 502, detail: nil)) { _ = try await self.client.current(self.credentials) }
  }

  func testAnHTMLServiceUnavailableHasAnEmptyDetail() async {
    Stub.answer = Stub.Answer(status: 503, body: "<html>unavailable</html>")
    await expectError(.unavailable(detail: "")) { _ = try await self.client.current(self.credentials) }
  }

  func testAConflictWhoseDetailIsNotAStringHasAnEmptyDetail() async {
    Stub.answer = Stub.Answer(status: 409, body: #"{"detail": {"x": 1}}"#)
    await expectError(.conflict(detail: "")) { _ = try await self.client.endSet(self.credentials) }
  }

  func test401IsUnauthorized() async {
    Stub.answer = Stub.Answer(status: 401, body: #"{"detail": "missing or wrong bearer token"}"#)
    await expectError(.unauthorized) { _ = try await self.client.current(self.credentials) }
  }

  func test409CarriesCoresDetail() async {
    Stub.answer = Stub.Answer(status: 409, body: #"{"detail": "no workout in progress"}"#)
    await expectError(.conflict(detail: "no workout in progress")) { _ = try await self.client.endSet(self.credentials) }
  }

  func test503IsUnavailable() async {
    Stub.answer = Stub.Answer(status: 503, body: #"{"detail": "could not save", "db_problem": "offline"}"#)
    await expectError(.unavailable(detail: "could not save")) { _ = try await self.client.endSet(self.credentials) }
  }

  func testOtherRefusalsKeepAStringDetailOnly() async {
    Stub.answer = Stub.Answer(status: 422, body: #"{"detail": "unknown exercise lunge"}"#)
    await expectError(.rejected(status: 422, detail: "unknown exercise lunge")) {
      _ = try await self.client.selectExercise(self.credentials, .squat)
    }
    // FastAPI's own validation error: detail is a list.
    Stub.answer = Stub.Answer(status: 422, body: #"{"detail": [{"type": "less_than_equal", "loc": ["body", "kg"]}]}"#)
    await expectError(.rejected(status: 422, detail: nil)) {
      _ = try await self.client.setWeight(self.credentials, 600, .voice)
    }
  }

  func testASuccessThatIsNotCoresIsMalformed() async {
    Stub.answer = Stub.Answer(status: 200, body: "<html>router login</html>")
    await expectError(.malformed) { _ = try await self.client.health(self.credentials.server) }
  }

  // MARK: - the Watch

  func testTheWatchSetsWeightsAndEndsWorkoutsAsTheWatch() async throws {
    _ = try await client.setWeight(credentials, 105, .watch)
    XCTAssertEqual(Stub.seen.last?.body?["source"] as? String, "watch")
    Stub.answer = Stub.Answer(status: 200, body: #"""
    {"state": "idle", "server_time": "2026-11-21T18:46:30.100Z", "session": null, "exercise": null, "sets": [],
     "next": null, "last_session": null, "rest_since": null, "last_rep_t": null, "notice": null,
     "vision": {"connected": true, "mode": "off", "exercise": null, "cameras": {}, "warning": null},
     "version": "0.1.0", "db_ok": true, "db_problem": null,
     "ended_session": {"id": "abc", "started_at": "2026-11-21T17:58:00.000Z", "ended_at": "2026-11-21T18:46:30.000Z",
                       "ended_reason": "watch"}}
    """#)
    _ = try await client.endSession(credentials, .watch)
    XCTAssertEqual(Stub.seen.last?.body?["reason"] as? String, "watch")
  }

  private let workout = HealthWorkoutRef(provider: "apple_health", id: "00000000-0000-0000-0000-0000000000AA")

  func testLinkingTheHealthWorkoutPutsItsProviderAndId() async throws {
    Stub.answer = Stub.Answer(status: 200, body: #"""
    {"id": "abc", "health_workout": {"provider": "apple_health", "id": "00000000-0000-0000-0000-0000000000AA"}}
    """#)
    try await client.linkHealthWorkout(credentials, "abc", workout)
    XCTAssertEqual(Stub.seen.last?.method, "PUT")
    XCTAssertEqual(Stub.seen.last?.url.path, "/sessions/abc/health-workout")
    XCTAssertEqual(Stub.seen.last?.authorization, "Bearer t0k3n")
    XCTAssertEqual(Stub.seen.last?.body?["provider"] as? String, "apple_health")
    XCTAssertEqual(Stub.seen.last?.body?["id"] as? String, "00000000-0000-0000-0000-0000000000AA")
  }

  func testAHealthWorkoutCoreAlreadyHasAnotherOfIsAConflict() async {
    Stub.answer = Stub.Answer(status: 409, body: #"{"detail": "the session already has health workout x/y"}"#)
    do {
      try await client.linkHealthWorkout(credentials, "abc", workout)
      XCTFail("expected a conflict")
    } catch {
      XCTAssertEqual(error as? CoreError, .conflict(detail: "the session already has health workout x/y"))
    }
  }

  // MARK: - manual sets and corrections (spec 2026-12-08)

  /// GET /sessions/{id} as history.py writes it after the backend plan: one farmer's walk set, with a clip.
  static let walkDetailJSON = #"""
  {"id": "w1", "started_at": "2026-11-21T17:58:00.000Z", "ended_at": null, "status": "open", "ended_reason": null,
   "health_workout": null, "blocks": [
     {"id": "b3", "exercise_slug": "farmers_walk", "position": 1, "started_at": null, "ended_at": null,
      "exercise_name": "Farmer's walk", "per_side": false, "measure": "distance", "manual": true, "sets": [
        {"id": "m1", "position": 1, "weight_kg": 60.0, "weight_source": "watch", "reps": 0, "partial_reps": 0,
         "reps_by_side": null, "reps_edited": false, "distance_m": 40.0, "duration_s": null,
         "started_at": "2026-11-21T18:21:00.000Z", "ended_at": "2026-11-21T18:21:45.000Z", "rep_details": [],
         "recordings": [{"id": "r1", "camera": "side", "part": 1, "path": "w1/m1/side-1.mp4",
                         "t_start": null, "t_end": null, "deleted_at": null}]}]}]}
  """#

  func testStartSetPostsToTheSetsStart() async throws {
    _ = try await client.startSet(credentials)
    XCTAssertEqual(Stub.seen.last?.method, "POST")
    XCTAssertEqual(Stub.seen.last?.url.path, "/sessions/current/set/start")
  }

  func testPatchSetSendsOnlyWhatChangedAndReadsTheDetail() async throws {
    Stub.answer = Stub.Answer(status: 200, body: Self.walkDetailJSON)
    let detail = try await client.patchSet(credentials, "m1", SetChange(distanceM: 45))
    let seen = try XCTUnwrap(Stub.seen.last)
    XCTAssertEqual(seen.method, "PATCH")
    XCTAssertEqual(seen.url.path, "/sets/m1")
    XCTAssertEqual(seen.body?.keys.sorted(), ["distance_m"])
    XCTAssertEqual(seen.body?["distance_m"] as? Double, 45)
    XCTAssertTrue(detail.isLive)
    let block = try XCTUnwrap(detail.blocks.first)
    XCTAssertEqual(block.id, "b3")
    XCTAssertEqual(block.exerciseName, "Farmer's walk")
    XCTAssertEqual(block.measure, .distance)
    XCTAssertEqual(block.sets.first?.distanceM, 40)
    XCTAssertEqual(block.sets.first?.weightKg, 60)
    XCTAssertEqual(block.sets.first?.hasClip, true)
  }

  func testClearingTheWeightSendsNull() async throws {
    Stub.answer = Stub.Answer(status: 200, body: Self.walkDetailJSON)
    _ = try await client.patchSet(credentials, "m1", SetChange(clearsWeight: true))
    XCTAssertEqual(Stub.seen.last?.body?.keys.sorted(), ["weight_kg"])
    XCTAssertTrue(Stub.seen.last?.body?["weight_kg"] is NSNull)
  }

  func testPerSideRepsGoAsLeftAndRight() async throws {
    Stub.answer = Stub.Answer(status: 200, body: Self.walkDetailJSON)
    _ = try await client.patchSet(credentials, "r1", SetChange(repsBySide: Sides(left: 7, right: 6), weightKg: 35))
    XCTAssertEqual(Stub.seen.last?.body?["reps_by_side"] as? [String: Int], ["left": 7, "right": 6])
    XCTAssertEqual(Stub.seen.last?.body?["weight_kg"] as? Double, 35)
  }

  func testDeleteSetSendsNoBody() async throws {
    Stub.answer = Stub.Answer(status: 200, body: Self.walkDetailJSON)
    _ = try await client.deleteSet(credentials, "m2")
    XCTAssertEqual(Stub.seen.last?.method, "DELETE")
    XCTAssertEqual(Stub.seen.last?.url.path, "/sets/m2")
    XCTAssertNil(Stub.seen.last?.body)
  }

  func testAddSetPostsTheExerciseAndItsMeasuresNumber() async throws {
    Stub.answer = Stub.Answer(status: 200, body: Self.walkDetailJSON)
    _ = try await client.addSet(credentials, "w1", NewSet(exercise: "side_plank", durationS: 45))
    XCTAssertEqual(Stub.seen.last?.method, "POST")
    XCTAssertEqual(Stub.seen.last?.url.path, "/sessions/w1/sets")
    XCTAssertEqual(Stub.seen.last?.body?.keys.sorted(), ["duration_s", "exercise"])
    XCTAssertEqual(Stub.seen.last?.body?["exercise"] as? String, "side_plank")
  }

  func testRelabelPatchesTheBlock() async throws {
    Stub.answer = Stub.Answer(status: 200, body: Self.walkDetailJSON)
    _ = try await client.relabelBlock(credentials, "b1", .deadlift)
    XCTAssertEqual(Stub.seen.last?.method, "PATCH")
    XCTAssertEqual(Stub.seen.last?.url.path, "/exercise_blocks/b1")
    XCTAssertEqual(Stub.seen.last?.body?["exercise"] as? String, "deadlift")
  }

  func testChangingTheSetInProgressIsAConflict() async {
    Stub.answer = Stub.Answer(status: 409,
                              body: #"{"detail": "Finish the set first: the set in progress can't be changed"}"#)
    await expectError(.conflict(detail: "Finish the set first: the set in progress can't be changed")) {
      _ = try await client.deleteSet(credentials, "m2")
    }
  }

  func testAHeartRateReadingPostsItsBeatsAndTime() async throws {
    Stub.answer = Stub.Answer(status: 204, body: "")
    try await client.sendHeartRate(credentials, 128, Date(timeIntervalSince1970: 1_795_285_799.5))
    XCTAssertEqual(Stub.seen.last?.method, "POST")
    XCTAssertEqual(Stub.seen.last?.url.path, "/sessions/current/heart-rate")
    XCTAssertEqual(Stub.seen.last?.authorization, "Bearer t0k3n")
    XCTAssertEqual(Stub.seen.last?.body?["bpm"] as? Int, 128)
    XCTAssertEqual(Stub.seen.last?.body?["t"] as? Double, 1_795_285_799.5)
  }

  func testASavedWorkoutsHeartRateIsPutToItsSession() async throws {
    Stub.answer = Stub.Answer(status: 200, body: "{}")
    try await client.sendHeartRates(credentials, "abc", [HeartRateSample(bpm: 128, t: 1_795_285_799.5)])
    XCTAssertEqual(Stub.seen.last?.method, "PUT")
    XCTAssertEqual(Stub.seen.last?.url.path, "/sessions/abc/heart-rate")
    let readings = Stub.seen.last?.body?["readings"] as? [[String: Any]]
    XCTAssertEqual(readings?.first?["bpm"] as? Int, 128)
    XCTAssertEqual(readings?.first?["t"] as? Double, 1_795_285_799.5)
  }

  func testProgressDecodesAndLeavesOutAMetricItDoesNotKnow() async throws {
    Stub.answer = Stub.Answer(status: 200, body: #"""
    {"slug": "pullup", "name": "Pull-up", "category": "bodyweight", "per_side": false, "measure": "reps", "sessions": 2,
     "last_at": "2026-11-20T18:05:00.000Z", "metrics": ["reps", "weight_kg", "mood"],
     "points": [{"session_id": "a", "at": "2026-09-30T18:00:00.000Z", "reps": 6, "weight_kg": 25, "mood": 3},
                {"session_id": "b", "at": "2026-11-20T18:05:00.000Z", "reps": 12, "weight_kg": null}],
     "records": [{"metric": "reps", "value": 12, "session_id": "b", "at": "2026-11-20T18:05:00.000Z",
                  "weight_kg": null, "reps": 12},
                 {"metric": "mood", "value": 3, "session_id": "a", "at": "x", "weight_kg": null, "reps": null}]}
    """#)
    let progress = try await client.exerciseProgress(credentials, "pullup")
    XCTAssertEqual(Stub.seen.last?.url.path, "/progress/exercises/pullup")
    XCTAssertEqual(progress.metrics, [.reps, .weight])
    XCTAssertEqual(progress.points.map(\.values), [[.reps: 6, .weight: 25], [.reps: 12]])
    XCTAssertEqual(progress.records.map(\.metric), [.reps])
  }

  func testTheMusclesSetsAndAnExercisesGuideDecode() async throws {
    Stub.answer = Stub.Answer(status: 200, body: #"""
    {"exercises": {"dip": {"name": "Dip", "primary": ["triceps"], "secondary": ["chest"]}},
     "workouts": [{"session_id": "a", "started_at": "2026-11-20T18:05:00.000Z", "sets": {"dip": 3}}]}
    """#)
    let sets = try await client.muscleSets(credentials)
    XCTAssertEqual(Stub.seen.last?.url.path, "/progress/muscles")
    XCTAssertEqual(sets.exercises["dip"], .init(name: "Dip", primary: ["triceps"], secondary: ["chest"]))
    XCTAssertEqual(sets.workouts, [.init(sessionId: "a", startedAt: "2026-11-20T18:05:00.000Z", sets: ["dip": 3])])
    Stub.answer = Stub.Answer(status: 200, body: #"""
    {"slug": "dip", "name": "Dip", "category": "bodyweight", "metrics": [], "points": [], "records": [],
     "primary": ["triceps"], "secondary": ["chest"], "cues": ["Lean forward"], "guide": ["Lower.", "Press."]}
    """#)
    let dip = try await client.exerciseProgress(credentials, "dip")
    XCTAssertEqual([dip.primary, dip.secondary, dip.cues, dip.guide],
                   [["triceps"], ["chest"], ["Lean forward"], ["Lower.", "Press."]])
  }

  func testTheDaysAndTheExercisesDecode() async throws {
    Stub.answer = Stub.Answer(status: 200,
                              body: #"[{"session_id": "a", "started_at": "2026-11-20T18:05:00.000Z", "sets": 7}]"#)
    let days = try await client.trainingDays(credentials)
    XCTAssertEqual(days, [TrainingDay(sessionId: "a", startedAt: "2026-11-20T18:05:00.000Z", sets: 7)])
    XCTAssertEqual(Stub.seen.last?.url.path, "/progress/days")
    Stub.answer = Stub.Answer(status: 200, body: #"""
    [{"slug": "squat", "name": "Squat", "category": "barbell", "per_side": false, "measure": "reps", "sessions": 43,
      "last_at": "2026-11-20T18:05:00.000Z"}]
    """#)
    let exercises = try await client.progressExercises(credentials)
    XCTAssertEqual(exercises, [ProgressExercise(slug: "squat", name: "Squat", category: "barbell", sessions: 43,
                                                lastAt: "2026-11-20T18:05:00.000Z")])
    XCTAssertEqual(Stub.seen.last?.url.path, "/progress/exercises")
  }

  func testASessionsSetsCarryTheirHeartRate() async throws {
    let set = #"""
    "position": 1, "weight_kg": 100.0, "weight_source": "auto", "reps": 8, "partial_reps": 0, "reps_by_side": null,
    "reps_edited": false, "started_at": "2026-11-21T18:10:00.000Z", "ended_at": "2026-11-21T18:10:40.000Z",
    "distance_m": null, "duration_s": null, "rep_details": [], "recordings": []
    """#
    Stub.answer = Stub.Answer(status: 200, body: #"""
    {"id": "abc", "started_at": "2026-11-21T17:58:00.000Z", "ended_at": "2026-11-21T18:46:00.000Z",
     "status": "ended", "ended_reason": "watch", "health_workout": null,
     "blocks": [{"id": "b1", "exercise_slug": "squat", "position": 1, "started_at": "2026-11-21T18:00:00.000Z",
                 "ended_at": "2026-11-21T18:20:00.000Z", "exercise_name": "Squat", "per_side": false,
                 "measure": "reps", "manual": false,
                 "sets": [{"id": "s1", \#(set), "hr_start": 96, "hr_avg": 142, "hr_max": 158},
                          {"id": "s2", \#(set), "hr_start": null, "hr_avg": null, "hr_max": null}]}]}
    """#)
    let detail = try await client.session(credentials, "abc")
    let sets = try XCTUnwrap(detail.blocks.first?.sets)
    XCTAssertEqual(sets.map(\.heartRateLine), ["♥ 142 · max 158", nil])
    XCTAssertEqual(sets.first?.hrStart, 96)
  }
}
