import ComposableArchitecture
import XCTest

/// The Watch's decisions (spec 2026-12-03): polling, catching up with the session, the Crown, the buttons, ending, and
/// what is kept for later when the gym can't be reached. The samples' workout `w1` started 32 minutes before `now`.
@MainActor
final class WatchFeatureTests: XCTestCase {
  private let pair = Credentials(server: URL(string: "http://gym-box.local:8090")!, token: "0123456789abcdef")
  private let now = Timestamp.date(Samples.serverTime)!
  private let saved = HealthWorkoutRef(provider: "apple_health", id: "00000000-0000-0000-0000-0000000000AA")
  /// What the dependencies were asked, in order.
  private let calls = LockIsolated<[String]>([])

  private var startedNow: String { "health start \(Int(now.timeIntervalSince1970))" }

  private func store(_ state: WatchFeature.State, clock: TestClock<Duration> = TestClock(), noCredentials: Bool = false,
                     _ setUp: @escaping (inout DependencyValues) -> Void = { _ in }) -> TestStoreOf<WatchFeature> {
    let stored = noCredentials ? nil : pair
    let calls = calls, saved = saved
    return TestStore(initialState: state) { WatchFeature() } withDependencies: { [now] in
      $0.credentialsClient.load = { stored }
      $0.continuousClock = clock
      $0.date = .constant(now)
      $0.watchLinkClient.updates = { AsyncStream { _ in } }
      $0.healthWorkouts.heartRates = { AsyncStream { _ in } }
      $0.outboxClient = OutboxClient(load: { Outbox() }, save: { box in
        calls.withValue { $0.append("outbox \(box.endSession ?? "-") \(box.healthWorkouts.keys.sorted())") }
      })
      $0.healthWorkouts.start = { at in calls.withValue { $0.append("health start \(Int(at.timeIntervalSince1970))") } }
      $0.healthWorkouts.finish = { _, session in
        calls.withValue { $0.append("health finish \(session ?? "-")") }
        return saved
      }
      $0.healthWorkouts.savedHeartRates = { _ in [] }
      $0.coreClient.linkHealthWorkout = { _, session, workout in
        calls.withValue { $0.append("PUT health \(session) \(workout.provider)/\(workout.id)") }
      }
      setUp(&$0)
    }
  }

  /// Connected, showing `view`; a Health workout in `workout`, owned by `owner`.
  private func launched(_ view: LiveState, workout: WatchFeature.State.Workout = .none,
                        owner: String? = nil) -> WatchFeature.State {
    var state = WatchFeature.State()
    state.connection = Connection(pair)
    state.current = view
    state.route = view.session == nil ? .idle : .session
    state.workout = workout
    state.workoutOwner = owner
    return state
  }

  private func ended(_ id: String = "w1") -> EndResult {
    EndResult(state: Samples.idle(), ended: EndedSession(id: id, startedAt: Samples.startedAt,
                                                         endedAt: Samples.serverTime, endedReason: "watch"))
  }

  // MARK: - launch and polling

  func testWithoutCredentialsItAsksForTheIPhone() async {
    let store = store(WatchFeature.State(), noCredentials: true)
    await store.send(.appLaunched) { $0.route = .noCredentials }
    await store.send(.pollTick)
    await store.skipInFlightEffects()
    XCTAssertEqual(calls.value, [])
  }

  func testItPollsAtOnceThenEveryThreeSeconds() async {
    let clock = TestClock()
    let store = store(WatchFeature.State(), clock: clock) { $0.coreClient.current = { _ in Samples.idle() } }
    await store.send(.appLaunched) { $0.connection = Connection(self.pair) }
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.idle())) {
      $0.refreshing = false
      $0.current = Samples.idle()
      $0.route = .idle
    }
    await clock.advance(by: .milliseconds(2900))
    await store.send(.messageExpired)  // fails if a poll arrived before 3 s
    await clock.advance(by: .milliseconds(100))
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.idle())) { $0.refreshing = false }
    await store.skipInFlightEffects()
  }

  func testWithTheWristDownItPollsEveryFifteenSeconds() async {
    let clock = TestClock()
    let store = store(launched(Samples.idle()), clock: clock) { $0.coreClient.current = { _ in Samples.idle() } }
    await store.send(.scenePhaseChanged(active: false)) { $0.active = false }
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.idle())) { $0.refreshing = false }
    await clock.advance(by: .milliseconds(14900))
    await store.send(.messageExpired)  // fails if a poll arrived before 15 s
    await clock.advance(by: .milliseconds(100))
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.idle())) { $0.refreshing = false }
    await store.skipInFlightEffects()
  }

  // MARK: - the Health workout follows the session

  func testAnOpenSessionWithNoWorkoutStartsOne() async {
    let store = store(launched(Samples.idle())) { $0.coreClient.current = { _ in Samples.watching() } }
    await store.send(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.watching())) {
      $0.refreshing = false
      $0.current = Samples.watching()
      $0.route = .session
      $0.workout = .starting
      $0.workoutOwner = "w1"
    }
    await store.receive(.workoutStarted(since: now)) { $0.workout = .running(since: self.now) }
    XCTAssertEqual(calls.value, [startedNow])
  }

  func testASessionStartedUpToFiveMinutesAgoDatesTheWorkoutFromIt() async {
    var recent = Samples.watching()
    recent.session?.startedAt = "2026-11-21T18:26:00.000Z"
    let started = Timestamp.date("2026-11-21T18:26:00.000Z")!
    let store = store(launched(Samples.idle()))
    await store.send(.refreshed(recent)) {
      $0.current = recent
      $0.route = .session
      $0.workout = .starting
      $0.workoutOwner = "w1"
    }
    await store.receive(.workoutStarted(since: started)) { $0.workout = .running(since: started) }

    var older = Samples.watching()
    older.session?.startedAt = "2026-11-21T18:24:00.000Z"
    let late = self.store(launched(Samples.idle()))
    await late.send(.refreshed(older)) {
      $0.current = older
      $0.route = .session
      $0.workout = .starting
      $0.workoutOwner = "w1"
    }
    await late.receive(.workoutStarted(since: now)) { $0.workout = .running(since: self.now) }
  }

  /// The phone launches the app in the background after a voice start, and it may be suspended before any answer:
  /// the workout starts at once, the refresh goes out alongside it (neither waits for the other), and its answer then
  /// names the workout's session. Core's answer is held for 1 s here, so the order below is fixed.
  func testAPhoneLaunchStartsTheWorkoutAtOnceThenRefreshes() async {
    let clock = TestClock()
    let store = store(launched(Samples.idle()), clock: clock) {
      $0.coreClient.current = { _ in
        try await clock.sleep(for: .seconds(1))
        return Samples.watching()
      }
    }
    await store.send(.workoutRequested) { $0.workout = .starting }
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.workoutStarted(since: now)) { $0.workout = .running(since: self.now) }
    await clock.advance(by: .seconds(1))
    await store.receive(.refreshed(Samples.watching())) {
      $0.refreshing = false
      $0.current = Samples.watching()
      $0.route = .session
      $0.workoutOwner = "w1"
    }
    XCTAssertEqual(calls.value, [startedNow])
  }

  func testAPhoneLaunchWhileTheGymIsAwayKeepsTheWorkoutAndJoinsTheSessionLater() async {
    let clock = TestClock()
    let reachable = LockIsolated(false)
    let store = store(launched(Samples.idle()), clock: clock) {
      $0.coreClient.current = { _ in
        try await clock.sleep(for: .seconds(1))
        guard reachable.value else { throw CoreError.unreachable }
        return Samples.watching()
      }
    }
    await store.send(.workoutRequested) { $0.workout = .starting }
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.workoutStarted(since: now)) { $0.workout = .running(since: self.now) }
    await clock.advance(by: .seconds(1))
    await store.receive(.refreshFailed(.unreachable)) {
      $0.refreshing = false
      $0.reachable = false
    }
    reachable.setValue(true)
    await store.send(.pollTick) { $0.refreshing = true }
    await clock.advance(by: .seconds(1))
    await store.receive(.refreshed(Samples.watching())) {
      $0.refreshing = false
      $0.reachable = true
      $0.current = Samples.watching()
      $0.route = .session
      $0.workoutOwner = "w1"
    }
    XCTAssertEqual(calls.value, [startedNow])
  }

  func testARefreshWhileTheWorkoutStartsStartsNoOther() async {
    let unknown = store(launched(Samples.idle(), workout: .starting))
    await unknown.send(.refreshed(Samples.watching())) {
      $0.current = Samples.watching()
      $0.route = .session
      $0.workoutOwner = "w1"
    }
    let known = store(launched(Samples.watching(), workout: .starting, owner: "w1"))
    await known.send(.refreshed(Samples.watching()))
    XCTAssertEqual(calls.value, [])
  }

  /// End confirmed while the workout was still starting (e.g. offline, during the first permission prompt): the
  /// workout ends as soon as it runs, and is saved for its session.
  func testAWorkoutWhoseSessionEndedWhileItStartedEndsOnceItRuns() async {
    var seen = launched(Samples.idle(), workout: .starting, owner: "w1")
    seen.endedSession = "w1"
    let store = store(seen)
    await store.send(.workoutStarted(since: now)) { $0.workout = .ending }
    await store.receive(.workoutSaved(sessionId: "w1", workout: saved)) {
      $0.workout = .none
      $0.workoutOwner = nil
      $0.outbox.healthWorkouts = ["w1": self.saved]
      $0.linkingHealth = true
    }
    await store.receive(.healthWorkoutStored(sessionId: "w1")) { $0.outbox.healthWorkouts = [:] }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    XCTAssertEqual(calls.value, ["health finish w1", #"outbox - ["w1"]"#, "PUT health w1 \(saved.provider)/\(saved.id)",
                                 "outbox - []"])

    calls.setValue([])
    var deferred = launched(Samples.watching(), workout: .starting, owner: "w1")
    deferred.route = .idle
    deferred.outbox.endSession = "w1"
    let offline = self.store(deferred)
    await offline.send(.workoutStarted(since: now)) { $0.workout = .ending }
    await offline.receive(.workoutSaved(sessionId: "w1", workout: saved)) {
      $0.workout = .none
      $0.workoutOwner = nil
      $0.outbox.healthWorkouts = ["w1": self.saved]
      $0.linkingHealth = true
    }
    await offline.receive(.healthWorkoutStored(sessionId: "w1")) { $0.outbox.healthWorkouts = [:] }
    await offline.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    XCTAssertEqual(calls.value, ["health finish w1", #"outbox w1 ["w1"]"#,
                                 "PUT health w1 \(saved.provider)/\(saved.id)", "outbox w1 []"])

    calls.setValue([])
    let open = self.store(launched(Samples.watching(), workout: .starting, owner: "w1"))
    await open.send(.workoutStarted(since: now)) { $0.workout = .running(since: self.now) }
    XCTAssertEqual(calls.value, [])
  }

  func testASessionEndedElsewhereEndsAndSavesTheWorkout() async {
    let store = store(launched(Samples.watching(), workout: .running(since: now), owner: "w1"))
    await store.send(.refreshed(Samples.idle())) {
      $0.current = Samples.idle()
      $0.route = .idle
      $0.workout = .ending
      $0.endedSession = "w1"
    }
    await store.receive(.workoutSaved(sessionId: "w1", workout: saved)) {
      $0.workout = .none
      $0.workoutOwner = nil
      $0.outbox.healthWorkouts = ["w1": self.saved]
      $0.linkingHealth = true
    }
    await store.receive(.healthWorkoutStored(sessionId: "w1")) { $0.outbox.healthWorkouts = [:] }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    XCTAssertEqual(calls.value, ["health finish w1", #"outbox - ["w1"]"#, "PUT health w1 \(saved.provider)/\(saved.id)",
                                 "outbox - []"])
  }

  func testHealthDeniedSaysSoAndAsksAgainOnlyWhenTheAppIsOpened() async {
    let store = store(launched(Samples.idle())) {
      $0.healthWorkouts.start = { _ in throw HealthWorkoutError.denied }
      $0.coreClient.current = { _ in Samples.watching() }
    }
    await store.send(.refreshed(Samples.watching())) {
      $0.current = Samples.watching()
      $0.route = .session
      $0.workout = .starting
      $0.workoutOwner = "w1"
    }
    await store.receive(.workoutStartFailed(sessionId: "w1")) {
      $0.workout = .none
      $0.workoutOwner = nil
      $0.workoutFailedFor = "w1"
      $0.healthProblem = "Health access is off: the workout won't be saved"
    }
    await store.send(.refreshed(Samples.watching()))
    await store.send(.scenePhaseChanged(active: false)) { $0.active = false }
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.watching())) { $0.refreshing = false }
    await store.send(.scenePhaseChanged(active: true)) {
      $0.active = true
      $0.workoutFailedFor = nil
    }
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.watching())) {
      $0.refreshing = false
      $0.workout = .starting
      $0.workoutOwner = "w1"
    }
    await store.receive(.workoutStartFailed(sessionId: "w1")) {
      $0.workout = .none
      $0.workoutOwner = nil
      $0.workoutFailedFor = "w1"
    }
    await store.skipInFlightEffects()
  }

  // MARK: - Start

  /// Start starts the Health workout and sends POST /sessions side by side: neither waits for the other (spec
  /// §Starting). The one held for 1 s here answers second, so each order is checked.
  func testStartOpensOrJoinsTheSessionAndStartsTheWorkout() async {
    for (created, healthFirst) in [(true, true), (false, true), (true, false)] {
      calls.setValue([])
      let calls = calls
      let clock = TestClock()
      let answer = StartResult(state: Samples.watching(), created: created)
      let store = store(launched(Samples.idle()), clock: clock) {
        $0.coreClient.start = { _ in
          if healthFirst { try await clock.sleep(for: .seconds(1)) }
          calls.withValue { $0.append("POST sessions") }
          return answer
        }
        $0.healthWorkouts.start = { at in
          if !healthFirst { try await clock.sleep(for: .seconds(1)) }
          calls.withValue { $0.append("health start \(Int(at.timeIntervalSince1970))") }
        }
      }
      await store.send(.startTapped) { $0.workout = .starting }
      if healthFirst {
        await store.receive(.workoutStarted(since: now)) { $0.workout = .running(since: self.now) }
        await clock.advance(by: .seconds(1))
        await store.receive(.startAnswered(answer)) {
          $0.current = Samples.watching()
          $0.route = .session
          $0.workoutOwner = "w1"
        }
        XCTAssertEqual(calls.value, [startedNow, "POST sessions"])
      } else {
        await store.receive(.startAnswered(answer)) {
          $0.current = Samples.watching()
          $0.route = .session
          $0.workoutOwner = "w1"
        }
        await clock.advance(by: .seconds(1))
        await store.receive(.workoutStarted(since: now)) { $0.workout = .running(since: self.now) }
        XCTAssertEqual(calls.value, ["POST sessions", startedNow])
      }
    }
  }

  func testStartWhileTheGymIsAwayStillStartsTheWorkoutAndJoinsTheSessionLater() async {
    let clock = TestClock()
    let store = store(launched(Samples.idle()), clock: clock) {
      $0.coreClient.start = { _ in
        try await clock.sleep(for: .seconds(1))
        throw CoreError.unreachable
      }
      $0.coreClient.current = { _ in Samples.watching() }
    }
    await store.send(.startTapped) { $0.workout = .starting }
    await store.receive(.workoutStarted(since: now)) { $0.workout = .running(since: self.now) }
    await clock.advance(by: .seconds(1))
    await store.receive(.commandFailed(.unreachable)) {
      $0.reachable = false
      $0.message = "Couldn't reach the gym"
    }
    await store.send(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.watching())) {
      $0.refreshing = false
      $0.reachable = true
      $0.current = Samples.watching()
      $0.route = .session
      $0.workoutOwner = "w1"
    }
    XCTAssertEqual(calls.value, [startedNow])
    await store.skipInFlightEffects()
  }

  // MARK: - a Start the gym didn't answer

  func testAStartTheGymDidntAnswerIsSentAgainWithTheNextAnswer() async {
    let calls = calls
    let answer = StartResult(state: Samples.watching(), created: true)
    let store = store(launched(Samples.idle(), workout: .running(since: now))) {
      $0.coreClient.start = { _ in
        calls.withValue { $0.append("POST sessions") }
        return answer
      }
    }
    XCTAssertTrue(store.state.waitingForGym)
    await store.send(.refreshed(Samples.idle())) { $0.resendingStart = true }
    await store.receive(.startAnswered(answer)) {
      $0.resendingStart = false
      $0.current = Samples.watching()
      $0.route = .session
      $0.workoutOwner = "w1"
    }
    XCTAssertFalse(store.state.waitingForGym)
    XCTAssertEqual(calls.value, ["POST sessions"])
  }

  func testOnlyOneStartIsSentAtATime() async {
    let clock = TestClock()
    let calls = calls
    let answer = StartResult(state: Samples.watching(), created: false)
    let store = store(launched(Samples.idle(), workout: .running(since: now)), clock: clock) {
      $0.coreClient.start = { _ in
        calls.withValue { $0.append("POST sessions") }
        try await clock.sleep(for: .seconds(1))
        return answer
      }
    }
    await store.send(.refreshed(Samples.idle())) { $0.resendingStart = true }
    await store.send(.refreshed(Samples.idle()))
    await clock.advance(by: .seconds(1))
    await store.receive(.startAnswered(answer)) {
      $0.resendingStart = false
      $0.current = Samples.watching()
      $0.route = .session
      $0.workoutOwner = "w1"
    }
    XCTAssertEqual(calls.value, ["POST sessions"])
  }

  func testAResendWithNoAnswerWaitsQuietlyForTheNextAnswer() async {
    let calls = calls
    let reachable = LockIsolated(false)
    let answer = StartResult(state: Samples.watching(), created: true)
    let store = store(launched(Samples.idle(), workout: .running(since: now))) {
      $0.coreClient.start = { _ in
        calls.withValue { $0.append("POST sessions") }
        guard reachable.value else { throw CoreError.unreachable }
        return answer
      }
    }
    await store.send(.refreshed(Samples.idle())) { $0.resendingStart = true }
    await store.receive(.startResendFailed(.unreachable)) {
      $0.resendingStart = false
      $0.reachable = false
    }
    reachable.setValue(true)
    await store.send(.refreshed(Samples.idle())) {
      $0.reachable = true
      $0.resendingStart = true
    }
    await store.receive(.startAnswered(answer)) {
      $0.resendingStart = false
      $0.current = Samples.watching()
      $0.route = .session
      $0.workoutOwner = "w1"
    }
    XCTAssertEqual(calls.value, ["POST sessions", "POST sessions"])
  }

  func testARefusalForGoodStopsTheResendsUntilTheWorkoutEnds() async {
    let clock = TestClock()
    let calls = calls
    let store = store(launched(Samples.idle(), workout: .running(since: now)), clock: clock) {
      $0.coreClient.start = { _ in
        calls.withValue { $0.append("POST sessions") }
        throw CoreError.rejected(status: 422, detail: nil)
      }
    }
    await store.send(.refreshed(Samples.idle())) { $0.resendingStart = true }
    await store.receive(.startResendFailed(.rejected(status: 422, detail: nil))) {
      $0.resendingStart = false
      $0.startRefused = true
      $0.message = "The gym refused the start"
    }
    await store.send(.refreshed(Samples.idle()))
    XCTAssertTrue(store.state.waitingForGym)
    await store.send(.localEndTapped) { $0.workout = .ending }
    await store.receive(.workoutSaved(sessionId: nil, workout: saved)) {
      $0.workout = .none
      $0.startRefused = false
    }
    await clock.advance(by: .seconds(3))
    await store.receive(.messageExpired) { $0.message = nil }
    XCTAssertEqual(calls.value, ["POST sessions", "health finish -"])
  }

  func testA401OnAResendAsksToReconnect() async {
    let store = store(launched(Samples.idle(), workout: .running(since: now))) {
      $0.coreClient.start = { _ in throw CoreError.unauthorized }
    }
    await store.send(.refreshed(Samples.idle())) { $0.resendingStart = true }
    await store.receive(.startResendFailed(.unauthorized)) {
      $0.resendingStart = false
      $0.route = .reconnect
    }
    XCTAssertTrue(store.state.canEndWorkoutLocally)
  }

  func testEndingTheWorkoutWhileAStartIsResentDropsTheAnswer() async {
    let clock = TestClock()
    let calls = calls
    let store = store(launched(Samples.idle(), workout: .running(since: now)), clock: clock) {
      $0.coreClient.start = { _ in
        try await clock.sleep(for: .seconds(1))
        return StartResult(state: Samples.watching(), created: true)
      }
    }
    await store.send(.refreshed(Samples.idle())) { $0.resendingStart = true }
    await store.send(.localEndTapped) {
      $0.resendingStart = false
      $0.workout = .ending
    }
    await store.receive(.workoutSaved(sessionId: nil, workout: saved)) { $0.workout = .none }
    await clock.advance(by: .seconds(2))
    XCTAssertEqual(calls.value, ["health finish -"])
  }

  func testNoStartIsSentWithoutAWorkoutWaitingForTheGym() async {
    // No workout, a workout ending, or one a session owns: no POST /sessions.
    for workout in [WatchFeature.State.Workout.none, .ending] {
      let store = store(launched(Samples.idle(), workout: workout)) {
        $0.coreClient.start = { _ in XCTFail("POST sessions"); throw CoreError.unreachable }
      }
      XCTAssertFalse(store.state.waitingForGym)
      await store.send(.refreshed(Samples.idle()))
    }
    let owned = store(launched(Samples.watching(), workout: .running(since: now), owner: "w1"))
    XCTAssertFalse(owned.state.waitingForGym)
  }

  // MARK: - the Crown and the buttons

  func testTheCrownStepsTwoAndAHalfOnABarbellAndOneOnDumbbells() async {
    let squat = store(launched(Samples.resting(), workout: .running(since: now), owner: "w1"))  // set 4 at 102.5
    await squat.send(.crownTurned(104.9)) { $0.pendingWeight = 105 }
    await squat.send(.crownTurned(103.6)) { $0.pendingWeight = nil }  // within half a step of 102.5
    await squat.send(.crownTurned(600)) { $0.pendingWeight = 500 }
    await squat.send(.crownTurned(-4)) { $0.pendingWeight = 0 }
    await squat.skipInFlightEffects()

    let row = store(launched(Samples.restingRow(), workout: .running(since: now), owner: "w1"))  // set 4 at 35
    await row.send(.crownTurned(36.2)) { $0.pendingWeight = 36 }
    await row.send(.crownTurned(33.9)) { $0.pendingWeight = 34 }
    await row.skipInFlightEffects()
  }

  func testAnUnknownWeightStartsAtTheBarOrTenKilos() async {
    let squat = store(launched(Samples.active(nextKg: nil), workout: .running(since: now), owner: "w1"))
    await squat.send(.crownTurned(22.5)) { $0.pendingWeight = 20 }
    await squat.send(.crownTurned(22.5)) { $0.pendingWeight = 22.5 }
    await squat.skipInFlightEffects()

    var unknownRow = Samples.restingRow()
    unknownRow.next?.weightKg = nil
    let row = store(launched(unknownRow, workout: .running(since: now), owner: "w1"))
    await row.send(.crownTurned(11)) { $0.pendingWeight = 10 }
    await row.skipInFlightEffects()
  }

  func testTheCrownDoesNothingBeforeAnExerciseIsChosen() async {
    let store = store(launched(Samples.watching(), workout: .running(since: now), owner: "w1"))
    await store.send(.crownTurned(30))
  }

  func testSetSendsTheWeightAsTheWatchAndClearsIt() async {
    let calls = calls
    var answer = Samples.resting()
    answer.next = NextSet(position: 4, weightKg: 105, weightSource: "watch")
    let store = store(launched(Samples.resting(), workout: .running(since: now), owner: "w1")) {
      $0.coreClient.setWeight = { _, kg, source in
        calls.withValue { $0.append("POST weight \(Kilos.text(kg)) \(source.rawValue)") }
        return answer
      }
    }
    await store.send(.crownTurned(105)) { $0.pendingWeight = 105 }
    await store.send(.setWeightTapped) { $0.pendingWeight = nil }
    await store.receive(.commandAnswered(answer)) { $0.current = answer }
    XCTAssertEqual(calls.value, ["POST weight 105 watch"])
  }

  func testAnUnsentWeightIsDroppedTenSecondsAfterTheLastTurn() async {
    let clock = TestClock()
    let store = store(launched(Samples.resting(), workout: .running(since: now), owner: "w1"), clock: clock)
    await store.send(.crownTurned(105)) { $0.pendingWeight = 105 }
    await clock.advance(by: .seconds(9))
    await store.send(.crownTurned(107.5)) { $0.pendingWeight = 107.5 }
    await clock.advance(by: .seconds(9))
    await clock.advance(by: .seconds(1))
    await store.receive(.pendingExpired) { $0.pendingWeight = nil }
  }

  func testAnotherExerciseDropsAPendingWeight() async {
    let store = store(launched(Samples.resting(), workout: .running(since: now), owner: "w1"))
    await store.send(.crownTurned(105)) { $0.pendingWeight = 105 }
    await store.send(.refreshed(Samples.restingRow())) {
      $0.current = Samples.restingRow()
      $0.pendingWeight = nil
    }
    // Its 10 s timer is cancelled too: nothing is left running.
  }

  func testEndSetAndAnExerciseGoToCore() async {
    let calls = calls
    let store = store(launched(Samples.setInProgress(), workout: .running(since: now), owner: "w1")) {
      $0.coreClient.endSet = { _ in
        calls.withValue { $0.append("POST set/end") }
        return Samples.resting()
      }
      $0.coreClient.selectExercise = { _, exercise in
        calls.withValue { $0.append("POST exercise \(exercise.rawValue)") }
        return Samples.restingRow()
      }
    }
    await store.send(.endSetTapped)
    await store.receive(.commandAnswered(Samples.resting())) { $0.current = Samples.resting() }
    await store.send(.endSetTapped)  // no set open now: nothing is sent
    await store.send(.exerciseTapped(.dumbbellRow))
    await store.receive(.commandAnswered(Samples.restingRow())) { $0.current = Samples.restingRow() }
    XCTAssertEqual(calls.value, ["POST set/end", "POST exercise dumbbell_row"])
  }

  // MARK: - End workout

  func testEndWorkoutEndsTheSessionThenSavesTheWorkout() async {
    let calls = calls
    let end = ended()
    let store = store(launched(Samples.resting(), workout: .running(since: now), owner: "w1")) {
      $0.coreClient.endSession = { _, reason in
        calls.withValue { $0.append("POST end \(reason.rawValue)") }
        return end
      }
    }
    await store.send(.endWorkoutTapped) { $0.confirmingEnd = true }
    await store.send(.endWorkoutCancelled) { $0.confirmingEnd = false }
    await store.send(.endWorkoutTapped) { $0.confirmingEnd = true }
    await store.send(.endWorkoutConfirmed) { $0.confirmingEnd = false }
    await store.receive(.sessionEnded(end, at: now)) {
      $0.current = Samples.idle()
      $0.route = .idle
      $0.workout = .ending
      $0.endedSession = "w1"
    }
    await store.receive(.workoutSaved(sessionId: "w1", workout: saved)) {
      $0.workout = .none
      $0.workoutOwner = nil
      $0.outbox.healthWorkouts = ["w1": self.saved]
      $0.linkingHealth = true
    }
    await store.receive(.healthWorkoutStored(sessionId: "w1")) { $0.outbox.healthWorkouts = [:] }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    XCTAssertEqual(Array(calls.value.prefix(2)), ["POST end watch", "health finish w1"])
  }

  /// A refresh in flight when End is confirmed must not bring the session back and start a second workout for it.
  func testALateAnswerAfterEndWorkoutChangesNothing() async {
    let clock = TestClock()
    let end = ended()
    let store = store(launched(Samples.resting(), workout: .running(since: now), owner: "w1"), clock: clock) {
      $0.coreClient.current = { _ in
        try await clock.sleep(for: .seconds(1))
        return Samples.resting()
      }
      $0.coreClient.endSession = { _, _ in end }
    }
    await store.send(.pollTick) { $0.refreshing = true }
    await store.send(.endWorkoutTapped) { $0.confirmingEnd = true }
    await store.send(.endWorkoutConfirmed) {
      $0.confirmingEnd = false
      $0.refreshing = false
    }
    await store.receive(.sessionEnded(end, at: now)) {
      $0.current = Samples.idle()
      $0.route = .idle
      $0.workout = .ending
      $0.endedSession = "w1"
    }
    await store.receive(.workoutSaved(sessionId: "w1", workout: saved)) {
      $0.workout = .none
      $0.workoutOwner = nil
      $0.outbox.healthWorkouts = ["w1": self.saved]
      $0.linkingHealth = true
    }
    await store.receive(.healthWorkoutStored(sessionId: "w1")) { $0.outbox.healthWorkouts = [:] }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    await clock.advance(by: .seconds(1))  // the GET was cancelled: no answer arrives

    // An answer older than the end, still showing w1 open: the Watch keeps it as over.
    await store.send(.refreshed(Samples.resting())) { $0.current = Samples.resting() }
    XCTAssertFalse(calls.value.contains(startedNow))
  }

  func testAnEndIsDatedFromTheTapNotFromCoresAnswer() async {
    for reachable in [true, false] {
      calls.setValue([])
      let calls = calls, now = now, saved = saved
      let clock = LockIsolated(now)
      let end = ended()
      let store = store(launched(Samples.resting(), workout: .running(since: now), owner: "w1")) {
        $0.date = DateGenerator { clock.value }
        $0.coreClient.endSession = { _, _ in
          clock.setValue(now.addingTimeInterval(8))  // core took 8 s
          guard reachable else { throw CoreError.unreachable }
          return end
        }
        $0.healthWorkouts.finish = { at, _ in
          calls.withValue { $0.append("health finish +\(Int(at.timeIntervalSince(now)))s") }
          return saved
        }
      }
      await store.send(.endWorkoutTapped) { $0.confirmingEnd = true }
      await store.send(.endWorkoutConfirmed) { $0.confirmingEnd = false }
      if reachable {
        await store.receive(.sessionEnded(end, at: now)) {
          $0.current = Samples.idle()
          $0.route = .idle
          $0.workout = .ending
          $0.endedSession = "w1"
          $0.clockOffset = -8  // core's answer is dated at the tap; the Watch's clock moved on 8 s
        }
      } else {
        await store.receive(.endDeferred(sessionId: "w1", at: now)) {
          $0.reachable = false
          $0.outbox.endSession = "w1"
          $0.endedSession = "w1"
          $0.message = "Ended on the Watch. The gym is told when it's back."
          $0.route = .idle
          $0.workout = .ending
        }
      }
      await store.receive(.workoutSaved(sessionId: "w1", workout: saved)) {
        $0.workout = .none
        $0.workoutOwner = nil
        $0.outbox.healthWorkouts = ["w1": saved]
        $0.linkingHealth = true
      }
      await store.receive(.healthWorkoutStored(sessionId: "w1")) { $0.outbox.healthWorkouts = [:] }
      await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
      XCTAssertTrue(calls.value.contains("health finish +0s"), "\(calls.value)")
      await store.skipInFlightEffects(strict: false)
    }
  }

  func testEndWorkoutWhenCoreCantSaveEndsLocallyAndKeepsTheEnd() async {
    let store = store(launched(Samples.resting(), workout: .running(since: now), owner: "w1")) {
      $0.coreClient.endSession = { _, _ in throw CoreError.unavailable(detail: "The database is offline") }
    }
    await store.send(.endWorkoutTapped) { $0.confirmingEnd = true }
    await store.send(.endWorkoutConfirmed) { $0.confirmingEnd = false }
    await store.receive(.endDeferred(sessionId: "w1", at: now)) {
      $0.reachable = false
      $0.outbox.endSession = "w1"
      $0.endedSession = "w1"
      $0.message = "Ended on the Watch. The gym is told when it's back."
      $0.route = .idle
      $0.workout = .ending
    }
    await store.receive(.workoutSaved(sessionId: "w1", workout: saved)) {
      $0.workout = .none
      $0.workoutOwner = nil
      $0.outbox.healthWorkouts = ["w1": self.saved]
      $0.linkingHealth = true
    }
    await store.receive(.healthWorkoutStored(sessionId: "w1")) { $0.outbox.healthWorkouts = [:] }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    XCTAssertEqual(Array(calls.value.prefix(2)), [#"outbox w1 []"#, "health finish w1"])
    await store.skipInFlightEffects()
  }

  /// A workout kept in the outbox, then an answer from core: what is sent for it, and whether it is kept.
  private func linking(_ setUp: @escaping (inout DependencyValues) -> Void) async -> [String: HealthWorkoutRef] {
    var state = launched(Samples.idle())
    state.outbox.healthWorkouts = ["w1": saved]
    let store = store(state, setUp)
    store.exhaustivity = .off
    await store.send(.refreshed(Samples.idle()))
    await store.receive(.linkHealthWorkoutsFinished)
    return store.state.outbox.healthWorkouts
  }

  /// The whole series goes before the reference (progress spec §2), without what core would refuse.
  func testASavedWorkoutsHeartRateGoesWithItsReference() async {
    let calls = calls, now = now
    let kept = await linking {
      $0.healthWorkouts.savedHeartRates = { _ in
        [HeartRate(bpm: 96, at: now), HeartRate(bpm: 0, at: now), HeartRate(bpm: 142, at: now + 5)]
      }
      $0.coreClient.sendHeartRates = { _, session, readings in
        calls.withValue { $0.append("PUT heart \(session) \(readings.map(\.bpm))") }
      }
    }
    XCTAssertEqual(kept, [:])
    XCTAssertEqual(calls.value, ["PUT heart w1 [96, 142]", "PUT health w1 \(saved.provider)/\(saved.id)", "outbox - []"])
  }

  func testAHeartRateThatCannotBeSentNowKeepsTheWorkoutForLater() async {
    let now = now
    let kept = await linking {
      $0.healthWorkouts.savedHeartRates = { _ in [HeartRate(bpm: 96, at: now)] }
      $0.coreClient.sendHeartRates = { _, _, _ in throw CoreError.unreachable }
    }
    XCTAssertEqual(kept, ["w1": saved])
    XCTAssertEqual(calls.value, [])
  }

  func testAHeartRateThatIsRefusedOrUnreadableDoesNotHoldUpTheReference() async {
    let now = now
    let refused = await linking {
      $0.healthWorkouts.savedHeartRates = { _ in [HeartRate(bpm: 96, at: now)] }
      $0.coreClient.sendHeartRates = { _, _, _ in throw CoreError.rejected(status: 404, detail: nil) }
    }
    let unreadable = await linking { $0.healthWorkouts.savedHeartRates = { _ in throw HealthWorkoutError.denied } }
    XCTAssertEqual([refused, unreadable], [[:], [:]])
  }

  func testAnEndWhileTheGymIsUnreachableIsKeptAndSentLater() async {
    let clock = TestClock()
    let calls = calls
    let reachable = LockIsolated(false)
    let end = ended()
    let store = store(launched(Samples.resting(), workout: .running(since: now), owner: "w1"), clock: clock) {
      $0.coreClient.endSession = { _, reason in
        guard reachable.value else { throw CoreError.unreachable }
        calls.withValue { $0.append("POST end \(reason.rawValue)") }
        return end
      }
      $0.coreClient.linkHealthWorkout = { _, session, _ in
        guard reachable.value else { throw CoreError.unreachable }
        try await clock.sleep(for: .seconds(1))
        calls.withValue { $0.append("PUT health \(session)") }
      }
    }
    await store.send(.endWorkoutTapped) { $0.confirmingEnd = true }
    await store.send(.endWorkoutConfirmed) { $0.confirmingEnd = false }
    await store.receive(.endDeferred(sessionId: "w1", at: now)) {
      $0.reachable = false
      $0.outbox.endSession = "w1"
      $0.endedSession = "w1"
      $0.message = "Ended on the Watch. The gym is told when it's back."
      $0.route = .idle
      $0.workout = .ending
    }
    await store.receive(.workoutSaved(sessionId: "w1", workout: saved)) {
      $0.workout = .none
      $0.workoutOwner = nil
      $0.outbox.healthWorkouts = ["w1": self.saved]
      $0.linkingHealth = true
    }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }  // unreachable: kept
    // Core still has the session open while the gym is away: the Watch neither sends nor restarts anything.
    await store.send(.refreshFailed(.unreachable))

    reachable.setValue(true)
    await store.send(.refreshed(Samples.resting())) {
      $0.reachable = true
      $0.sendingEnd = true
      $0.linkingHealth = true
    }
    // The end and the PUT go out together; the PUT is held 1 s here, so the order below is the test's, not a rule.
    await store.receive(.deferredEndAnswered(Samples.idle())) {
      $0.sendingEnd = false
      $0.outbox.endSession = nil
      $0.current = Samples.idle()
    }
    await clock.advance(by: .seconds(1))
    await store.receive(.healthWorkoutStored(sessionId: "w1")) { $0.outbox.healthWorkouts = [:] }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    XCTAssertEqual(calls.value, [#"outbox w1 []"#, "health finish w1", #"outbox w1 ["w1"]"#, "POST end watch",
                                 #"outbox - ["w1"]"#, "PUT health w1", "outbox - []"])
    await store.skipInFlightEffects()
  }

  /// A kept end's POST and a workout's finish in the same answer go out side by side: the finish never waits for
  /// the POST (held 1 s here).
  func testAKeptEndBeingSentDoesNotHoldUpTheWorkoutsFinish() async {
    let clock = TestClock()
    var state = launched(Samples.watching(), workout: .running(since: now), owner: "w0")
    state.route = .idle
    state.outbox.endSession = "w1"
    let end = ended()
    let store = store(state, clock: clock) {
      $0.coreClient.endSession = { _, _ in
        try await clock.sleep(for: .seconds(1))
        return end
      }
    }
    await store.send(.refreshed(Samples.watching())) {
      $0.sendingEnd = true
      $0.endedSession = "w0"
      $0.workout = .ending
    }
    await store.receive(.workoutSaved(sessionId: "w0", workout: saved)) {
      $0.workout = .none
      $0.workoutOwner = nil
      $0.outbox.healthWorkouts = ["w0": self.saved]
      $0.linkingHealth = true
    }
    await store.receive(.healthWorkoutStored(sessionId: "w0")) { $0.outbox.healthWorkouts = [:] }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    await clock.advance(by: .seconds(1))
    await store.receive(.deferredEndAnswered(Samples.idle())) {
      $0.sendingEnd = false
      $0.outbox.endSession = nil
      $0.current = Samples.idle()
    }
  }

  func testAnOfflineEndOfASessionCoreAlreadyClosedIsForgotten() async {
    var state = launched(Samples.resting())
    state.outbox.endSession = "w1"
    state.route = .idle
    let store = store(state)
    await store.send(.refreshed(Samples.idle())) {
      $0.current = Samples.idle()
      $0.outbox.endSession = nil
    }
    XCTAssertEqual(calls.value, ["outbox - []"])
  }

  /// The local end ends and saves the health workout only; with no session owning it, nothing else changes (no end
  /// is queued for core, no session is marked over).
  func testAWorkoutNoSessionOwnsIsEndedFromTheIdlePage() async {
    let store = store(launched(Samples.idle(), workout: .running(since: now)))
    await store.send(.localEndTapped) { $0.workout = .ending }
    await store.receive(.workoutSaved(sessionId: nil, workout: saved)) { $0.workout = .none }
    XCTAssertEqual(calls.value, ["health finish -"])
  }

  /// After a 401 the workout can still be ended on the Watch. Only the health workout ends: core isn't told (its
  /// timeout or a voice end closes the session), and the Watch treats the session as over from then on.
  func testAfterA401TheWorkoutCanStillBeEndedOnTheWatch() async {
    let calls = calls
    let authorized = LockIsolated(false)
    let store = store(launched(Samples.resting(), workout: .running(since: now), owner: "w1")) {
      $0.coreClient.linkHealthWorkout = { _, session, _ in
        guard authorized.value else { throw CoreError.unauthorized }
        calls.withValue { $0.append("PUT health \(session)") }
      }
      $0.coreClient.current = { _ in Samples.resting() }  // core still has w1 open
      $0.credentialsClient.save = { _ in }
    }
    XCTAssertFalse(store.state.canEndWorkoutLocally)
    await store.send(.localEndTapped)  // the session's End workout page is the way while core answers
    await store.send(.refreshFailed(.unauthorized)) { $0.route = .reconnect }
    XCTAssertTrue(store.state.canEndWorkoutLocally)
    await store.send(.localEndTapped) {
      $0.endedSession = "w1"
      $0.workout = .ending
    }
    await store.receive(.workoutSaved(sessionId: "w1", workout: saved)) {
      $0.workout = .none
      $0.workoutOwner = nil
      $0.outbox.healthWorkouts = ["w1": self.saved]
      $0.linkingHealth = true
    }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }  // 401: kept

    // New credentials: core still shows w1 open, but it is over for the Watch: idle, no new workout, no end sent.
    let fresh = Credentials(server: pair.server, token: "fedcba9876543210")
    authorized.setValue(true)
    await store.send(.phoneLink(.set(fresh))) {
      $0.connection = Connection(fresh)
      $0.route = .launching
    }
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.resting())) {
      $0.refreshing = false
      $0.route = .idle
      $0.linkingHealth = true
    }
    await store.receive(.healthWorkoutStored(sessionId: "w1")) { $0.outbox.healthWorkouts = [:] }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    XCTAssertEqual(calls.value, ["health finish w1", #"outbox - ["w1"]"#, "PUT health w1", "outbox - []"])
    await store.skipInFlightEffects()
  }

  /// After Forget the local end is the same: the health workout ends and is saved, its reference kept; core isn't
  /// told, and the session is over for the Watch.
  func testAfterForgetTheWorkoutCanStillBeEndedOnTheWatch() async {
    let keychain = LockIsolated<Credentials?>(pair)
    let store = store(launched(Samples.resting(), workout: .running(since: now), owner: "w1")) {
      $0.credentialsClient.load = { keychain.value }
      $0.credentialsClient.clear = { keychain.setValue(nil) }
      $0.credentialsClient.save = { keychain.setValue($0) }
      $0.coreClient.current = { _ in Samples.resting() }  // core still has w1 open
    }
    await store.send(.phoneLink(.forget)) {
      $0.connection = nil
      $0.current = nil
      $0.route = .noCredentials
    }
    XCTAssertTrue(store.state.canEndWorkoutLocally)
    await store.send(.localEndTapped) {
      $0.endedSession = "w1"
      $0.workout = .ending
    }
    await store.receive(.workoutSaved(sessionId: "w1", workout: saved)) {
      $0.workout = .none
      $0.workoutOwner = nil
      $0.outbox.healthWorkouts = ["w1": self.saved]
      $0.linkingHealth = true
    }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }  // no credentials: kept
    XCTAssertFalse(store.state.canEndWorkoutLocally)

    // Connected again: core still shows w1 open, but it is over for the Watch: idle, no new workout, no end sent.
    await store.send(.phoneLink(.set(pair))) {
      $0.connection = Connection(self.pair)
      $0.route = .launching
    }
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.resting())) {
      $0.refreshing = false
      $0.current = Samples.resting()
      $0.route = .idle
      $0.linkingHealth = true
    }
    await store.receive(.healthWorkoutStored(sessionId: "w1")) { $0.outbox.healthWorkouts = [:] }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    XCTAssertEqual(calls.value, ["health finish w1", #"outbox - ["w1"]"#,
                                 "PUT health w1 \(saved.provider)/\(saved.id)", "outbox - []"])
    await store.skipInFlightEffects()
  }

  func testAfterARelaunchTheKeptEndAndWorkoutAreSentWithTheFirstAnswer() async {
    let calls = calls
    let end = ended()
    let kept = Outbox(endSession: "w1", healthWorkouts: ["w1": saved])
    let clock = TestClock()
    let store = store(WatchFeature.State(), clock: clock) {
      $0.outboxClient.load = { kept }
      $0.coreClient.current = { _ in Samples.resting() }
      $0.coreClient.endSession = { _, reason in
        calls.withValue { $0.append("POST end \(reason.rawValue)") }
        return end
      }
      $0.coreClient.linkHealthWorkout = { _, session, workout in
        try await clock.sleep(for: .milliseconds(500))  // held, so the order below is fixed (they run together)
        calls.withValue { $0.append("PUT health \(session) \(workout.provider)/\(workout.id)") }
      }
    }
    await store.send(.appLaunched) {
      $0.connection = Connection(self.pair)
      $0.outbox = kept
    }
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.resting())) {
      $0.refreshing = false
      $0.current = Samples.resting()
      $0.route = .idle
      $0.sendingEnd = true
      $0.linkingHealth = true
    }
    await store.receive(.deferredEndAnswered(Samples.idle())) {
      $0.sendingEnd = false
      $0.outbox.endSession = nil
      $0.current = Samples.idle()
    }
    await clock.advance(by: .milliseconds(500))
    await store.receive(.healthWorkoutStored(sessionId: "w1")) { $0.outbox.healthWorkouts = [:] }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    XCTAssertEqual(calls.value, ["POST end watch", #"outbox - ["w1"]"#,
                                 "PUT health w1 \(saved.provider)/\(saved.id)", "outbox - []"])
    await store.skipInFlightEffects()
  }

  // MARK: - errors

  func testAWrongTokenAsksToReconnectUntilNewCredentialsArrive() async {
    let clock = TestClock()
    let keychain = LockIsolated<[Credentials]>([])
    let store = store(launched(Samples.idle()), clock: clock) {
      $0.coreClient.current = { _ in throw CoreError.unauthorized }
      $0.credentialsClient.save = { c in keychain.withValue { $0.append(c) } }
    }
    await store.send(.scenePhaseChanged(active: false)) { $0.active = false }
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshFailed(.unauthorized)) {
      $0.refreshing = false
      $0.route = .reconnect
    }
    await clock.advance(by: .seconds(60))
    let fresh = Credentials(server: pair.server, token: "fedcba9876543210")
    store.dependencies.coreClient.current = { _ in Samples.idle() }
    await store.send(.phoneLink(.set(fresh))) {
      $0.connection = Connection(fresh)
      $0.route = .launching
    }
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.idle())) {
      $0.refreshing = false
      $0.route = .idle
    }
    XCTAssertEqual(keychain.value, [fresh])
    await store.skipInFlightEffects()
  }

  func testForgetClearsTheKeychainAndStops() async {
    let clock = TestClock()
    let cleared = LockIsolated(0)
    let store = store(launched(Samples.resting(), workout: .running(since: now), owner: "w1"), clock: clock) {
      $0.coreClient.current = { _ in Samples.resting() }
      $0.credentialsClient.clear = { cleared.withValue { $0 += 1 } }
    }
    await store.send(.scenePhaseChanged(active: false)) { $0.active = false }
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.resting())) { $0.refreshing = false }
    await store.send(.phoneLink(.forget)) {
      $0.connection = nil
      $0.current = nil
      $0.route = .noCredentials
    }
    await clock.advance(by: .seconds(60))  // no poll arrives, and nothing is left running when the test ends
    XCTAssertEqual(cleared.value, 1)
  }

  /// A command still in flight when the credentials go (Forget, 401) must not bring the session pages back.
  func testACommandAnswerAfterForgetOrA401IsDropped() async {
    let clock = TestClock()
    let setUp: (inout DependencyValues) -> Void = {
      $0.coreClient.endSet = { _ in
        try await clock.sleep(for: .seconds(1))
        return Samples.resting()
      }
      $0.credentialsClient.clear = {}
    }
    let forgotten = store(launched(Samples.setInProgress(), workout: .running(since: now), owner: "w1"), clock: clock,
                          setUp)
    await forgotten.send(.endSetTapped)
    await forgotten.send(.phoneLink(.forget)) {
      $0.connection = nil
      $0.current = nil
      $0.route = .noCredentials
    }
    await clock.advance(by: .seconds(1))

    let refused = store(launched(Samples.setInProgress(), workout: .running(since: now), owner: "w1"), clock: clock,
                        setUp)
    await refused.send(.endSetTapped)
    await refused.send(.refreshFailed(.unauthorized)) { $0.route = .reconnect }
    await clock.advance(by: .seconds(1))
  }

  func testAConflictShowsCoresWordsAndRefreshesAtOnce() async {
    let store = store(launched(Samples.setInProgress(), workout: .running(since: now), owner: "w1")) {
      $0.coreClient.endSet = { _ in throw CoreError.conflict(detail: "no set in progress") }
      $0.coreClient.current = { _ in Samples.resting() }
    }
    await store.send(.endSetTapped)
    await store.receive(.commandFailed(.conflict(detail: "no set in progress"))) { $0.message = "no set in progress" }
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.resting())) {
      $0.refreshing = false
      $0.current = Samples.resting()
    }
    await store.skipInFlightEffects()
  }

  func testAnUnreachableGymIsSaidAndNotRetried() async {
    let clock = TestClock()
    let store = store(launched(Samples.setInProgress(), workout: .running(since: now), owner: "w1"), clock: clock) {
      $0.coreClient.endSet = { _ in throw CoreError.unreachable }
    }
    await store.send(.endSetTapped)
    await store.receive(.commandFailed(.unreachable)) {
      $0.reachable = false
      $0.message = "Couldn't reach the gym"
    }
    await clock.advance(by: .seconds(3))
    await store.receive(.messageExpired) { $0.message = nil }
  }

  func testComingBackSendsTheHealthWorkoutsCoreMissedAndDropsRefusedOnes() async {
    var state = launched(Samples.idle())
    state.outbox.healthWorkouts = ["w0": saved, "w9": saved]
    let store = store(state) {
      $0.coreClient.linkHealthWorkout = { _, session, _ in
        if session == "w9" { throw CoreError.rejected(status: 404, detail: "no such session") }
      }
    }
    await store.send(.refreshFailed(.unreachable)) { $0.reachable = false }
    await store.send(.refreshed(Samples.idle())) {
      $0.reachable = true
      $0.linkingHealth = true
    }
    await store.receive(.healthWorkoutStored(sessionId: "w0")) { $0.outbox.healthWorkouts = ["w9": self.saved] }
    await store.receive(.healthWorkoutRefused(sessionId: "w9")) { $0.outbox.healthWorkouts = [:] }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
  }

  /// A health start can sit on a permission prompt: a kept reference goes to core without waiting for it.
  func testAKeptHealthWorkoutIsSentWithoutWaitingForAHealthStart() async {
    let clock = TestClock()
    let calls = calls
    var state = launched(Samples.idle())
    state.outbox.healthWorkouts = ["w0": saved]
    let store = store(state, clock: clock) {
      $0.healthWorkouts.start = { _ in
        try await clock.sleep(for: .seconds(1))
        calls.withValue { $0.append("health started") }
      }
    }
    await store.send(.refreshed(Samples.watching())) {
      $0.current = Samples.watching()
      $0.route = .session
      $0.workout = .starting
      $0.workoutOwner = "w1"
      $0.linkingHealth = true
    }
    await store.receive(.healthWorkoutStored(sessionId: "w0")) { $0.outbox.healthWorkouts = [:] }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    await clock.advance(by: .seconds(1))
    await store.receive(.workoutStarted(since: now)) { $0.workout = .running(since: self.now) }
    XCTAssertEqual(calls.value, ["PUT health w0 \(saved.provider)/\(saved.id)", "outbox - []", "health started"])
  }

  func testAServerErrorOnTheHealthWorkoutKeepsItForLater() async {
    var state = launched(Samples.idle())
    state.outbox.healthWorkouts = ["w0": saved]
    let store = store(state) {
      $0.coreClient.linkHealthWorkout = { _, _, _ in throw CoreError.rejected(status: 500, detail: nil) }
    }
    await store.send(.refreshed(Samples.idle())) { $0.linkingHealth = true }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    XCTAssertEqual(calls.value, [])
  }

  /// Every answer while a reference is kept sends it, not only a return from unreachable; one send at a time.
  func testAKeptHealthWorkoutIsSentWithTheNextAnswerOnce() async {
    let clock = TestClock()
    let calls = calls
    var state = launched(Samples.idle())
    state.outbox.healthWorkouts = ["w0": saved]
    let store = store(state, clock: clock) {
      $0.coreClient.linkHealthWorkout = { _, session, _ in
        try await clock.sleep(for: .seconds(1))
        calls.withValue { $0.append("PUT health \(session)") }
      }
    }
    await store.send(.refreshed(Samples.idle())) { $0.linkingHealth = true }
    await store.send(.refreshed(Samples.idle()))  // already sending: no second PUT
    await clock.advance(by: .seconds(1))
    await store.receive(.healthWorkoutStored(sessionId: "w0")) { $0.outbox.healthWorkouts = [:] }
    await store.receive(.linkHealthWorkoutsFinished) { $0.linkingHealth = false }
    XCTAssertEqual(calls.value, ["PUT health w0", "outbox - []"])
  }

  // MARK: - manual exercises (spec 2026-12-08 §2)

  func testStartSetStartsAManualSet() async {
    let calls = calls
    let store = store(launched(Samples.walkResting(), workout: .running(since: now), owner: "w1")) {
      $0.coreClient.startSet = { _ in
        calls.withValue { $0.append("POST set/start") }
        return Samples.walkInProgress()
      }
    }
    await store.send(.startSetTapped)
    await store.receive(.commandAnswered(Samples.walkInProgress())) { $0.current = Samples.walkInProgress() }
    XCTAssertEqual(calls.value, ["POST set/start"])
  }

  func testADialledWeightIsSetBeforeTheSetStarts() async {
    let calls = calls
    let store = store(launched(Samples.walkResting(), workout: .running(since: now), owner: "w1")) {
      $0.coreClient.setWeight = { _, kg, source in
        calls.withValue { $0.append("POST weight \(Kilos.text(kg)) \(source.rawValue)") }
        return Samples.walkResting()
      }
      $0.coreClient.startSet = { _ in
        calls.withValue { $0.append("POST set/start") }
        return Samples.walkInProgress()
      }
    }
    await store.send(.crownTurned(62)) { $0.pendingWeight = 62 }
    await store.send(.startSetTapped) { $0.pendingWeight = nil }
    await store.receive(.commandAnswered(Samples.walkInProgress())) { $0.current = Samples.walkInProgress() }
    XCTAssertEqual(calls.value, ["POST weight 62 watch", "POST set/start"])
  }

  func testStartSetIsOnlyForAManualExerciseBetweenSets() async {
    let squat = store(launched(Samples.resting(), workout: .running(since: now), owner: "w1"))
    await squat.send(.startSetTapped)
    let walking = store(launched(Samples.walkInProgress(), workout: .running(since: now), owner: "w1"))
    await walking.send(.startSetTapped)
    XCTAssertEqual(calls.value, [])
  }

  func testEndingAManualSetShowsItsNumberInThePicker() async {
    let store = store(launched(Samples.walkInProgress(), workout: .running(since: now), owner: "w1")) {
      $0.coreClient.endSet = { _ in Samples.walkSaved() }
    }
    await store.send(.endSetTapped)
    await store.receive(.manualSetEnded(Samples.walkSaved(), setId: "m2")) {
      $0.current = Samples.walkSaved()
      $0.entry = ManualEntry(setId: "m2", position: 2, measure: .distance, saved: 40)
    }
  }

  func testTheCrownSetsTheNumberAndDoneSendsTheChangeThenRefreshes() async {
    let sent = LockIsolated<[SetChange]>([])
    var state = launched(Samples.walkSaved(), workout: .running(since: now), owner: "w1")
    state.entry = ManualEntry(setId: "m2", position: 2, measure: .distance, saved: 40)
    let store = store(state) {
      $0.coreClient.patchSet = { _, id, change in
        XCTAssertEqual(id, "m2")
        sent.withValue { $0.append(change) }
        return SessionDetail(id: "w1", startedAt: nil, endedAt: nil, blocks: [])
      }
      $0.coreClient.current = { _ in Samples.walkSaved() }
    }
    await store.send(.entryTurned(46)) { $0.entry?.value = 45 }
    await store.send(.entryTurned(52.4)) { $0.entry?.value = 50 }
    await store.send(.entryDone) { $0.entry = nil }
    await store.receive(.entrySaved)
    await store.receive(.pollTick) { $0.refreshing = true }
    await store.receive(.refreshed(Samples.walkSaved())) { $0.refreshing = false }
    XCTAssertEqual(sent.value, [SetChange(distanceM: 50)])
  }

  func testDoneWithTheNumberCoreSavedSendsNothing() async {
    var state = launched(Samples.walkSaved(), workout: .running(since: now), owner: "w1")
    state.entry = ManualEntry(setId: "m2", position: 2, measure: .distance, saved: 40)
    let store = store(state)
    await store.send(.entryTurned(41)) // within the step: still 40
    await store.send(.entryDone) { $0.entry = nil }
  }

  func testThePickerGoesWhenTheSessionEnds() async {
    var state = launched(Samples.walkSaved())
    state.entry = ManualEntry(setId: "m2", position: 2, measure: .distance, saved: 40)
    let store = store(state)
    await store.send(.refreshed(Samples.idle())) {
      $0.current = Samples.idle()
      $0.route = .idle
      $0.entry = nil
    }
  }

  func testABodyweightWeightIsAddedOneKiloAtATimeFromNothing() async {
    let store = store(launched(Samples.pullupReady(), workout: .running(since: now), owner: "w1"))
    await store.send(.crownTurned(1.2)) { $0.pendingWeight = 1 }
    await store.send(.crownTurned(2)) { $0.pendingWeight = 2 }
    await store.skipInFlightEffects()
  }
}
