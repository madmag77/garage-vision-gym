import ComposableArchitecture
import XCTest

/// The reducer: launching, the live connection, each button's request, setup and disconnect.
@MainActor
final class AppFeatureTests: XCTestCase {
  private let pair = Credentials(server: URL(string: "http://gym-box.local:8090")!, token: "0123456789abcdef")
  private var connection: Connection { Connection(pair) }
  /// Two seconds behind core's clock in the samples.
  private let phoneNow = Timestamp.date(Samples.serverTime)!.addingTimeInterval(-2)
  private let lastSummary = SessionSummary(id: "last", startedAt: "2026-11-20T18:00:00.000Z",
                                           endedAt: "2026-11-20T18:48:00.000Z", status: "ended",
                                           endedReason: "voice", exercises: ["squat"], sets: 4)
  private var lastInfo: LastSessionInfo { LastSessionInfo(lastSummary)! }

  /// Each call of `liveClient.events` hands out a fresh stream; the test feeds the latest one.
  private let streams = LockIsolated<[AsyncStream<LiveEvent>.Continuation]>([])
  /// The credentials each `liveClient.events` call was given.
  private let liveCredentials = LockIsolated<[Credentials]>([])

  private func feed(_ event: LiveEvent) { streams.value.last!.yield(event) }
  private func finishLive() { streams.value.forEach { $0.finish() } }

  /// A snapshot as core answers a request after the live one: a little later on core's clock.
  private nonisolated func answer(_ snapshot: LiveState, after seconds: Int = 1) -> LiveState {
    var later = snapshot
    later.serverTime = "2026-11-21T18:30:0\(seconds).000Z"
    return later
  }

  /// The resting sample with set 4's weight at `kg`.
  private nonisolated func resting(at kg: Double, after seconds: Int = 1) -> LiveState {
    var snapshot = answer(Samples.resting(), after: seconds)
    snapshot.next = NextSet(position: 4, weightKg: kg, weightSource: "dashboard")
    return snapshot
  }

  /// A store with stored credentials, a fixed phone clock, the test's live stream and a last session.
  private func store(_ state: AppState = AppState(), credentials: Credentials? = nil, noCredentials: Bool = false,
                     clock: TestClock<Duration> = TestClock(),
                     _ setUp: @escaping (inout DependencyValues) -> Void = { _ in }) -> TestStoreOf<AppFeature> {
    let stored = noCredentials ? nil : (credentials ?? pair)
    let streams = streams, liveCredentials = liveCredentials
    let summary = lastSummary
    return TestStore(initialState: state) { AppFeature() } withDependencies: { [phoneNow] in
      $0.credentialsClient.load = { stored }
      $0.liveClient.events = { credentials in
        liveCredentials.withValue { $0.append(credentials) }
        let (stream, continuation) = AsyncStream.makeStream(of: LiveEvent.self)
        streams.withValue { $0.append(continuation) }
        return stream
      }
      $0.coreClient.sessions = { _, _ in [summary] }
      $0.date = .constant(phoneNow)
      $0.continuousClock = clock
      setUp(&$0)
    }
  }

  /// A store already on the session screen with a live snapshot.
  private func connected(_ snapshot: LiveState, clock: TestClock<Duration> = TestClock(),
                         _ setUp: @escaping (inout DependencyValues) -> Void = { _ in }) -> TestStoreOf<AppFeature> {
    var state = AppState()
    state.route = .session
    state.connection = connection
    state.live = snapshot
    state.link = .live
    return store(state, clock: clock, setUp)
  }

  /// The scene goes to the background and comes back: the live connection is closed, then opened again.
  private func returnFromBackground(_ store: TestStoreOf<AppFeature>) async {
    await store.send(.sceneEnteredBackground) {
      $0.link = .offline
      $0.wasBackgrounded = true
    }
    await store.send(.sceneBecameActive) {
      $0.link = .connecting
      $0.wasBackgrounded = false
    }
  }

  // MARK: - launch

  func testLaunchingWithoutCredentialsShowsSetup() async {
    let store = store(noCredentials: true)
    await store.send(.appLaunched)
    await store.receive(.credentialsLoaded(nil)) {
      $0.route = .setup
      $0.setup = SetupFeature.State()
    }
  }

  func testLaunchingWithCredentialsConnectsAndShowsSnapshots() async {
    let store = store()
    await store.send(.appLaunched)
    await store.receive(.credentialsLoaded(connection)) {
      $0.route = .session
      $0.connection = self.connection
      $0.link = .connecting
    }
    await store.receive(.lastSessionLoaded(lastInfo)) { $0.lastSession = self.lastInfo }

    feed(.state(Samples.setInProgress()))
    await store.receive(.liveEvent(.state(Samples.setInProgress()))) {
      $0.live = Samples.setInProgress()
      $0.link = .live
      $0.clockOffset = 2
    }

    feed(.disconnected)
    await store.receive(.liveEvent(.disconnected)) { $0.link = .reconnecting }

    feed(.state(Samples.resting()))
    await store.receive(.liveEvent(.state(Samples.resting()))) {
      $0.live = Samples.resting()
      $0.link = .live
    }

    finishLive()
    await store.finish()
  }

  func testTheLastSessionReloadsWhenTheWorkoutEnds() async {
    let store = connected(Samples.resting())
    await store.send(.liveEvent(.state(Samples.idle()))) {
      $0.live = Samples.idle()
      $0.clockOffset = 2
    }
    await store.receive(.lastSessionLoaded(lastInfo)) { $0.lastSession = self.lastInfo }
  }

  func testASnapshotWithCoachingIsKeptAsCoreSentIt() async {
    let store = connected(Samples.resting())
    await store.send(.liveEvent(.state(Samples.restingRow()))) {
      $0.live = Samples.restingRow()
      $0.clockOffset = 2
    }
  }

  func testAWrongTokenOnTheLiveConnectionOpensSetup() async {
    let store = connected(Samples.resting())
    await returnFromBackground(store)
    await store.receive(.lastSessionLoaded(lastInfo)) { $0.lastSession = self.lastInfo }
    await store.send(.liveEvent(.unauthorized)) {
      $0.link = .offline
      $0.route = .setup
      $0.setup = SetupFeature.State(existing: self.connection, status: .failed(.wrongToken))
    }
    // The live effect was cancelled: the finished stream's end changes nothing, and `finish` returns.
    finishLive()
    await store.finish()
  }

  func testAWrongTokenOnTheLastSessionRequestOpensSetupToo() async {
    // The live socket's close code may read as 0; the REST request still tells.
    let store = connected(Samples.resting()) { $0.coreClient.sessions = { _, _ in throw CoreError.unauthorized } }
    await returnFromBackground(store)
    await store.receive(.commandUnauthorized) {
      $0.link = .offline
      $0.route = .setup
      $0.setup = SetupFeature.State(existing: self.connection, status: .failed(.wrongToken))
    }
    finishLive()
    await store.finish()
  }

  func testAWrongTokenOnAButtonOpensSetupToo() async {
    let store = connected(Samples.idle()) {
      $0.coreClient.start = { _ in throw CoreError.unauthorized }
    }
    await returnFromBackground(store)
    await store.receive(.lastSessionLoaded(lastInfo)) { $0.lastSession = self.lastInfo }
    await store.send(.startTapped)
    await store.receive(.commandUnauthorized) {
      $0.link = .offline
      $0.route = .setup
      $0.setup = SetupFeature.State(existing: self.connection, status: .failed(.wrongToken))
    }
    await store.finish()
  }

  func testComingBackToTheForegroundAlwaysReconnects() async {
    let store = connected(Samples.resting())
    // Even a link that claims to be live is reconnected: it may be a socket the system froze in the background.
    await returnFromBackground(store)
    await store.receive(.lastSessionLoaded(lastInfo)) { $0.lastSession = self.lastInfo }

    feed(.state(Samples.resting()))
    await store.receive(.liveEvent(.state(Samples.resting()))) {
      $0.link = .live
      $0.clockOffset = 2
    }

    // And again: the new connection replaces the running one.
    await returnFromBackground(store)
    await store.receive(.lastSessionLoaded(lastInfo))
    XCTAssertEqual(streams.value.count, 2)
    // Only the second connection delivers.
    feed(.state(Samples.setInProgress()))
    await store.receive(.liveEvent(.state(Samples.setInProgress()))) {
      $0.live = Samples.setInProgress()
      $0.link = .live
    }
    XCTAssertEqual(liveCredentials.value, [pair, pair])
    finishLive()
    await store.finish()
  }

  func testComingBackToTheForegroundWhileConnectingKeepsTheRunningConnection() async {
    let store = store()
    await store.send(.appLaunched)
    await store.receive(.credentialsLoaded(connection)) {
      $0.route = .session
      $0.connection = self.connection
      $0.link = .connecting
    }
    await store.receive(.lastSessionLoaded(lastInfo)) { $0.lastSession = self.lastInfo }
    // The scene's first .active arrives right after the launch: no second connection.
    await store.send(.sceneBecameActive)
    XCTAssertEqual(streams.value.count, 1)
    finishLive()
    await store.finish()
  }

  func testBecomingActiveWithoutHavingBeenInTheBackgroundKeepsTheConnection() async {
    // Control Center and Notification Center only make the scene inactive.
    let store = connected(Samples.resting())
    await store.send(.sceneBecameActive)
    XCTAssertEqual(streams.value.count, 0)
  }

  func testReturningFromTheBackgroundWhileConnectingClearsTheFlagWithoutReconnecting() async {
    var state = AppState()
    state.route = .session
    state.connection = connection
    state.link = .connecting
    state.wasBackgrounded = true
    let store = store(state)
    await store.send(.sceneBecameActive) { $0.wasBackgrounded = false }
    XCTAssertEqual(streams.value.count, 0)
  }

  func testLaunchingAgainAfterTheRouteLeftLaunchingDoesNothing() async {
    var state = AppState()
    state.route = .session
    state.connection = connection
    state.live = Samples.idle()
    state.link = .live
    let store = store(state)
    await store.send(.appLaunched)
    XCTAssertEqual(streams.value.count, 0)
  }

  func testComingBackToTheForegroundDoesNothingOutsideTheSessionScreen() async {
    var state = AppState()
    state.route = .setup
    state.setup = SetupFeature.State()
    let onSetup = store(state)
    await onSetup.send(.sceneBecameActive)

    var bare = AppState()
    bare.route = .session
    let noConnection = store(bare)
    await noConnection.send(.sceneBecameActive)
  }

  func testGoingToTheBackgroundClosesTheLiveConnectionAndStopsClaimingLive() async {
    let store = connected(Samples.resting())
    await returnFromBackground(store)
    await store.receive(.lastSessionLoaded(lastInfo)) { $0.lastSession = self.lastInfo }
    feed(.state(Samples.resting()))
    await store.receive(.liveEvent(.state(Samples.resting()))) {
      $0.link = .live
      $0.clockOffset = 2
    }

    await store.send(.sceneEnteredBackground) {
      $0.link = .offline
      $0.wasBackgrounded = true
    }
    // The effect is gone: nothing more arrives, and the last snapshot stays for the next foreground.
    feed(.state(Samples.setInProgress()))
    await store.finish()
    XCTAssertEqual(store.state.live, Samples.resting())
  }

  // MARK: - buttons

  func testStartWorkout() async {
    let store = connected(Samples.idle()) {
      $0.coreClient.start = { credentials in
        XCTAssertEqual(credentials, self.pair)
        return StartResult(state: self.answer(Samples.watching()), created: true)
      }
    }
    await store.send(.startTapped)
    await store.receive(.commandSucceeded(answer(Samples.watching()))) { $0.live = self.answer(Samples.watching()) }
  }

  func testEndSet() async {
    let asked = LockIsolated(0)
    let store = connected(Samples.setInProgress()) {
      $0.coreClient.endSet = { _ in asked.withValue { $0 += 1 }; return self.answer(Samples.resting()) }
    }
    await store.send(.endSetTapped)
    await store.receive(.commandSucceeded(answer(Samples.resting()))) { $0.live = self.answer(Samples.resting()) }
    XCTAssertEqual(asked.value, 1)
  }

  func testPlusAddsTwoAndAHalfKilosToTheNextSet() async {
    let sent = LockIsolated<[String]>([])
    let store = connected(Samples.resting()) {
      $0.coreClient.setWeight = { credentials, kg, source in
        XCTAssertEqual(credentials, self.pair)
        sent.withValue { $0.append("\(Kilos.text(kg)) \(source.rawValue)") }
        return self.resting(at: kg, after: kg == 105 ? 1 : 2)
      }
    }
    await store.send(.weightStepTapped(AppFeature.weightStep)) {
      $0.pendingWeightKg = 105
      $0.sendingWeightKg = 105
    }
    await store.receive(.weightAnswered(resting(at: 105), target: 105)) {
      $0.live = self.resting(at: 105)
      $0.pendingWeightKg = nil
      $0.sendingWeightKg = nil
    }
    await store.send(.weightStepTapped(-AppFeature.weightStep)) {
      $0.pendingWeightKg = 102.5
      $0.sendingWeightKg = 102.5
    }
    await store.receive(.weightAnswered(resting(at: 102.5, after: 2), target: 102.5)) {
      $0.live = self.resting(at: 102.5, after: 2)
      $0.pendingWeightKg = nil
      $0.sendingWeightKg = nil
    }
    XCTAssertEqual(sent.value, ["105 dashboard", "102.5 dashboard"])
  }

  func testTheStepsAreTheDashboards() {
    XCTAssertEqual(AppFeature.weightSteps, [-2.5, -1, 1, 2.5])
  }

  func testOneKiloStepsChangeTheNextSetByOneKilo() async {
    let sent = LockIsolated<[String]>([])
    let store = connected(Samples.resting()) {
      $0.coreClient.setWeight = { _, kg, source in
        sent.withValue { $0.append("\(Kilos.text(kg)) \(source.rawValue)") }
        return self.resting(at: kg, after: kg == 103.5 ? 1 : 2)
      }
    }
    await store.send(.weightStepTapped(1)) {
      $0.pendingWeightKg = 103.5
      $0.sendingWeightKg = 103.5
    }
    await store.receive(.weightAnswered(resting(at: 103.5), target: 103.5)) {
      $0.live = self.resting(at: 103.5)
      $0.pendingWeightKg = nil
      $0.sendingWeightKg = nil
    }
    await store.send(.weightStepTapped(-1)) {
      $0.pendingWeightKg = 102.5
      $0.sendingWeightKg = 102.5
    }
    await store.receive(.weightAnswered(resting(at: 102.5, after: 2), target: 102.5)) {
      $0.live = self.resting(at: 102.5, after: 2)
      $0.pendingWeightKg = nil
      $0.sendingWeightKg = nil
    }
    XCTAssertEqual(sent.value, ["103.5 dashboard", "102.5 dashboard"])
  }

  func testTwoFastTapsStepFromTheLastWeightAskedForAndGoOneAtATime() async {
    let clock = TestClock()
    let sent = LockIsolated<[Double]>([])
    var start = Samples.resting()
    start.next = NextSet(position: 4, weightKg: 100, weightSource: "auto")
    let store = connected(start, clock: clock) {
      $0.coreClient.setWeight = { _, kg, _ in
        // Core takes a second to answer.
        try await clock.sleep(for: .seconds(1))
        sent.withValue { $0.append(kg) }
        return self.resting(at: kg, after: kg == 105 ? 3 : 2)
      }
    }
    await store.send(.weightStepTapped(AppFeature.weightStep)) {
      $0.pendingWeightKg = 102.5
      $0.sendingWeightKg = 102.5
    }
    // The second tap comes before any answer: it steps from 102.5, and waits for the first request.
    await store.send(.weightStepTapped(AppFeature.weightStep)) { $0.pendingWeightKg = 105 }
    await clock.advance(by: .seconds(1))
    let first = resting(at: 102.5, after: 2)
    await store.receive(.weightAnswered(first, target: 102.5)) {
      $0.live = first
      $0.sendingWeightKg = 105
    }
    await clock.advance(by: .seconds(1))
    let second = resting(at: 105, after: 3)
    await store.receive(.weightAnswered(second, target: 105)) {
      $0.live = second
      $0.pendingWeightKg = nil
      $0.sendingWeightKg = nil
    }
    XCTAssertEqual(sent.value, [102.5, 105])
    XCTAssertEqual(store.state.live?.next?.weightKg, 105)
  }

  func testAFailedWeightRequestClearsThePendingWeight() async {
    let clock = TestClock()
    let store = connected(Samples.resting(), clock: clock) {
      $0.coreClient.setWeight = { _, _, _ in throw CoreError.unreachable }
    }
    await store.send(.weightStepTapped(AppFeature.weightStep)) {
      $0.pendingWeightKg = 105
      $0.sendingWeightKg = 105
    }
    await store.receive(.weightFailed(Say.unreachable)) {
      $0.pendingWeightKg = nil
      $0.sendingWeightKg = nil
      $0.failure = Say.unreachable
    }
    await clock.advance(by: .seconds(6))
    await store.receive(.failureExpired) { $0.failure = nil }
  }

  func testMinusChangesTheOpenSet() async {
    let sent = LockIsolated<[Double]>([])
    let store = connected(Samples.setInProgress()) {
      $0.coreClient.setWeight = { _, kg, _ in sent.withValue { $0.append(kg) }; return self.answer(Samples.setInProgress()) }
    }
    await store.send(.weightStepTapped(-AppFeature.weightStep)) {
      $0.pendingWeightKg = 97.5
      $0.sendingWeightKg = 97.5
    }
    await store.receive(.weightAnswered(answer(Samples.setInProgress()), target: 97.5)) {
      $0.live = self.answer(Samples.setInProgress())
      $0.pendingWeightKg = nil
      $0.sendingWeightKg = nil
    }
    XCTAssertEqual(sent.value, [97.5])
  }

  func testWeightButtonsDoNothingWithoutAnExercise() async {
    let store = connected(Samples.watching())
    await store.send(.weightStepTapped(AppFeature.weightStep))
  }

  func testChangeExercise() async {
    let chosen = LockIsolated<[Exercise]>([])
    let store = connected(Samples.resting()) {
      $0.coreClient.selectExercise = { _, exercise in
        chosen.withValue { $0.append(exercise) }
        return self.answer(Samples.active())
      }
    }
    await store.send(.changeExerciseTapped) { $0.choosingExercise = true }
    await store.send(.exerciseChosen(.benchPress)) { $0.choosingExercise = false }
    await store.receive(.commandSucceeded(answer(Samples.active()))) { $0.live = self.answer(Samples.active()) }
    XCTAssertEqual(chosen.value, [.benchPress])

    await store.send(.changeExerciseTapped) { $0.choosingExercise = true }
    await store.send(.exercisePickerDismissed) { $0.choosingExercise = false }
  }

  func testEndWorkoutAsksFirstThenEndsWithReasonApp() async {
    let reasons = LockIsolated<[EndReason]>([])
    let sessionLoads = LockIsolated(0)
    let ended = EndResult(state: answer(Samples.idle()), ended: EndedSession(
      id: "abc", startedAt: Samples.startedAt, endedAt: Samples.serverTime, endedReason: "app"))
    let store = connected(Samples.resting()) {
      $0.coreClient.endSession = { credentials, reason in
        XCTAssertEqual(credentials, self.pair)
        reasons.withValue { $0.append(reason) }
        return ended
      }
      $0.coreClient.sessions = { credentials, limit in
        XCTAssertEqual(credentials, self.pair)
        XCTAssertEqual(limit, 1)
        sessionLoads.withValue { $0 += 1 }
        return [self.lastSummary]
      }
    }
    await store.send(.endWorkoutTapped) { $0.confirmingEnd = true }
    await store.send(.endWorkoutCancelled) { $0.confirmingEnd = false }
    XCTAssertEqual(reasons.value, [])

    await store.send(.endWorkoutTapped) { $0.confirmingEnd = true }
    await store.send(.endWorkoutConfirmed) { $0.confirmingEnd = false }
    await store.receive(.endWorkoutSucceeded(answer(Samples.idle()))) { $0.live = self.answer(Samples.idle()) }
    await store.receive(.lastSessionLoaded(lastInfo)) { $0.lastSession = self.lastInfo }
    XCTAssertEqual(reasons.value, [.app])
    // One fetch, not two.
    XCTAssertEqual(sessionLoads.value, 1)
  }

  func testEndWorkoutFailingShowsAnErrorAndDoesNotReloadTheLastSession() async {
    let clock = TestClock()
    let sessionLoads = LockIsolated(0)
    let store = connected(Samples.resting(), clock: clock) {
      $0.coreClient.endSession = { _, _ in throw CoreError.unreachable }
      $0.coreClient.sessions = { _, _ in sessionLoads.withValue { $0 += 1 }; return [] }
    }
    await store.send(.endWorkoutConfirmed)
    await store.receive(.commandFailed(Say.unreachable)) { $0.failure = Say.unreachable }
    XCTAssertEqual(sessionLoads.value, 0)
    await clock.advance(by: .seconds(6))
    await store.receive(.failureExpired) { $0.failure = nil }
  }

  func testASecondFailureRestartsTheSixSecondTimer() async {
    let clock = TestClock()
    let store = connected(Samples.setInProgress(), clock: clock) {
      $0.coreClient.endSet = { _ in throw CoreError.unreachable }
    }
    await store.send(.endSetTapped)
    await store.receive(.commandFailed(Say.unreachable)) { $0.failure = Say.unreachable }
    await clock.advance(by: .seconds(5))
    await store.send(.endSetTapped)
    await store.receive(.commandFailed(Say.unreachable))
    await clock.advance(by: .seconds(5))
    // 10 s after the first failure, but only 5 after the second: still shown.
    XCTAssertEqual(store.state.failure, Say.unreachable)
    await clock.advance(by: .seconds(1))
    await store.receive(.failureExpired) { $0.failure = nil }
  }

  func testAFailedButtonSaysWhyForSixSeconds() async {
    let clock = TestClock()
    let store = connected(Samples.setInProgress(), clock: clock) {
      $0.coreClient.endSet = { _ in throw CoreError.unreachable }
    }
    await store.send(.endSetTapped)
    await store.receive(.commandFailed("I can't reach the gym server.")) {
      $0.failure = "I can't reach the gym server."
    }
    await clock.advance(by: .seconds(6))
    await store.receive(.failureExpired) { $0.failure = nil }
  }

  func testAButtonWithoutCredentialsSaysSo() async {
    var state = AppState()
    state.route = .session
    state.live = Samples.idle()
    let clock = TestClock()
    let store = store(state, noCredentials: true, clock: clock)
    await store.send(.startTapped)
    await store.receive(.commandFailed(Say.notConnected)) { $0.failure = Say.notConnected }
    await clock.advance(by: .seconds(6))
    await store.receive(.failureExpired) { $0.failure = nil }
  }

  func testAnAnswerOlderThanTheLiveSnapshotIsIgnored() async {
    var newer = Samples.resting()
    newer.serverTime = "2026-11-21T18:30:05.000Z"
    let store = connected(newer)
    await store.send(.commandSucceeded(Samples.setInProgress()))
  }

  func testATieGoesToTheLiveSnapshotWhileLive() async {
    let store = connected(Samples.resting())
    // Same timestamp as the live snapshot, different content.
    await store.send(.commandSucceeded(Samples.setInProgress()))
  }

  func testAnAnswerIsShownWhenTheLinkIsNotLive() async {
    let store = connected(Samples.resting())
    await store.send(.liveEvent(.disconnected)) { $0.link = .reconnecting }
    await store.send(.commandSucceeded(Samples.setInProgress())) { $0.live = Samples.setInProgress() }
  }

  // MARK: - setup

  func testSavingSetupConnects() async {
    var state = AppState()
    state.route = .setup
    state.setup = SetupFeature.State(status: .passed)
    let store = store(state) { $0.credentialsClient.save = { _ in } }
    await store.send(.setup(.saveTapped(pair))) { $0.setup?.status = .saving }
    await store.receive(.setup(.delegate(.saved(connection)))) {
      $0.setup = nil
      $0.route = .session
      $0.connection = self.connection
      $0.link = .connecting
    }
    await store.receive(.lastSessionLoaded(lastInfo)) { $0.lastSession = self.lastInfo }
    XCTAssertEqual(liveCredentials.value, [pair])
    finishLive()
    await store.finish()
  }

  func testClosingSetupWhileNotLiveReconnects() async {
    var state = AppState()
    state.route = .session
    state.connection = connection
    state.live = Samples.resting()
    state.link = .offline
    let store = store(state)
    await store.send(.settingsTapped) {
      $0.route = .setup
      $0.setup = SetupFeature.State(existing: self.connection)
    }
    await store.send(.setup(.closeTapped))
    await store.receive(.setup(.delegate(.closed))) {
      $0.route = .session
      $0.setup = nil
      $0.link = .connecting
    }
    await store.receive(.lastSessionLoaded(lastInfo)) { $0.lastSession = self.lastInfo }
    XCTAssertEqual(liveCredentials.value, [pair])
    finishLive()
    await store.finish()
  }

  func testTheGearOpensSetupAndCloseReturns() async {
    let store = connected(Samples.resting())
    await store.send(.settingsTapped) {
      $0.route = .setup
      $0.setup = SetupFeature.State(existing: self.connection)
    }
    await store.send(.setup(.closeTapped))
    await store.receive(.setup(.delegate(.closed))) {
      $0.route = .session
      $0.setup = nil
    }
  }

  func testDisconnectForgetsEverythingAndShowsSetup() async {
    let cleared = LockIsolated(false)
    var state = AppState()
    state.route = .session
    state.connection = connection
    state.live = Samples.resting()
    state.link = .live
    state.lastSession = lastInfo
    let store = store(state) { $0.credentialsClient.clear = { cleared.setValue(true) } }
    // A live connection is running while setup is open over the session screen.
    await returnFromBackground(store)
    await store.receive(.lastSessionLoaded(lastInfo))
    await store.send(.settingsTapped) {
      $0.route = .setup
      $0.setup = SetupFeature.State(existing: self.connection)
    }
    await store.send(.setup(.disconnectTapped))
    await store.receive(.setup(.delegate(.disconnected))) {
      $0.connection = nil
      $0.live = nil
      $0.link = .offline
      $0.lastSession = nil
      $0.setup = SetupFeature.State()
    }
    XCTAssertTrue(cleared.value)
    // The live effect was cancelled: `finish` returns without finishing the stream.
    await store.finish()
  }

  // MARK: - manual sets (spec 2026-12-08 §2)

  private func onSession(_ snapshot: LiveState, sheet: ManualSheet?) -> AppState {
    var state = AppState()
    state.route = .session
    state.connection = connection
    state.live = snapshot
    state.link = .live
    state.manualSheet = sheet
    return state
  }

  func testStartSetOpensTheSheetAndStartsTheSet() async {
    let store = connected(Samples.walkResting()) {
      $0.coreClient.startSet = { _ in self.answer(Samples.walkInProgress()) }
    }
    await store.send(.startSetTapped) { $0.manualSheet = .set }
    await store.receive(.commandSucceeded(answer(Samples.walkInProgress()))) {
      $0.live = self.answer(Samples.walkInProgress())
    }
  }

  func testEndingAManualSetShowsTheNumberCoreSaved() async {
    let store = connected(Samples.walkInProgress()) {
      $0.coreClient.endSet = { _ in self.answer(Samples.walkSaved()) }
    }
    await store.send(.endSetTapped)
    await store.receive(.manualSetEnded(answer(Samples.walkSaved()), setId: "m2")) {
      $0.live = self.answer(Samples.walkSaved())
      $0.manualSheet = .entry(ManualEntry(setId: "m2", position: 2, measure: .distance, saved: 40))
    }
  }

  func testTheButtonsStepTheNumberAndDoneSendsTheChange() async {
    let sent = LockIsolated<[SetChange]>([])
    let entry = ManualEntry(setId: "m2", position: 2, measure: .distance, saved: 40)
    let store = store(onSession(Samples.walkSaved(), sheet: .entry(entry))) {
      $0.coreClient.patchSet = { _, id, change in
        XCTAssertEqual(id, "m2")
        sent.withValue { $0.append(change) }
        return SessionDetail(id: "w1", startedAt: nil, endedAt: nil, blocks: [])
      }
    }
    await store.send(.entryStepped(5)) {
      $0.manualSheet = .entry(ManualEntry(setId: "m2", position: 2, measure: .distance, saved: 40, value: 45))
    }
    await store.send(.entryStepped(-10)) {
      $0.manualSheet = .entry(ManualEntry(setId: "m2", position: 2, measure: .distance, saved: 40, value: 35))
    }
    await store.send(.entryDone) { $0.manualSheet = nil }
    await store.receive(.entrySaved)
    XCTAssertEqual(sent.value, [SetChange(distanceM: 35)])
  }

  func testDoneWithoutAChangeAndClosingTheSheetSendNothing() async {
    let entry = ManualEntry(setId: "m2", position: 2, measure: .distance, saved: 40)
    let done = store(onSession(Samples.walkSaved(), sheet: .entry(entry)))
    await done.send(.entryDone) { $0.manualSheet = nil }
    let closed = store(onSession(Samples.walkSaved(), sheet: .entry(entry)))
    await closed.send(.manualSheetDismissed) { $0.manualSheet = nil }
  }

  func testAnotherExerciseClosesTheStartSheet() async {
    let store = store(onSession(Samples.walkInProgress(), sheet: .set))
    await store.send(.liveEvent(.state(Samples.resting()))) {
      $0.live = Samples.resting()
      $0.clockOffset = 2
      $0.manualSheet = nil
    }
  }

  // MARK: - History

  func testAWrongTokenInHistoryOpensSetup() async {
    let store = connected(Samples.resting()) { $0.coreClient.sessions = { _, _ in throw CoreError.unauthorized } }
    await store.send(.history(.appeared)) { $0.history.loading = true }
    await store.receive(.history(.delegate(.unauthorized))) {
      $0.history = HistoryFeature.State()
      $0.link = .offline
      $0.route = .setup
      $0.setup = SetupFeature.State(existing: self.connection, status: .failed(.wrongToken))
    }
  }

  // MARK: - Progress

  func testAWrongTokenInProgressOpensSetup() async {
    let store = connected(Samples.resting()) { $0.coreClient.trainingDays = { _ in throw CoreError.unauthorized } }
    await store.send(.tabChosen(.progress)) { $0.tab = .progress }
    await store.send(.progress(.appeared))
    await store.receive(.progress(.delegate(.unauthorized))) {
      $0.link = .offline
      $0.route = .setup
      $0.setup = SetupFeature.State(existing: self.connection, status: .failed(.wrongToken))
    }
  }
}
