import ComposableArchitecture
import XCTest

/// Heart rate on the Watch (spec 2026-12-08-heart-rate-design.md §1): "♥ 128" while the reading is at most 30 s old,
/// and the readings sent to core at most one every 5 s, the newest first, only while the health workout runs for
/// core's session; a failed send is dropped.
@MainActor
final class WatchHeartRateTests: XCTestCase {
  private let pair = Credentials(server: URL(string: "http://gym-box.local:8090")!, token: "0123456789abcdef")
  private let now = Timestamp.date(Samples.serverTime)!
  /// What went to core: "bpm@seconds after now".
  private let sent = LockIsolated<[String]>([])

  private func reading(_ bpm: Int, after seconds: TimeInterval = 0) -> HeartRate {
    HeartRate(bpm: bpm, at: now.addingTimeInterval(seconds))
  }

  /// Connected and showing `view` (squats resting in session w1), the health workout in `workout`, owned by the
  /// view's session.
  private func store(clock: TestClock<Duration>, workout: WatchFeature.State.Workout? = nil,
                     view: LiveState = Samples.resting(),
                     _ setUp: @escaping (inout DependencyValues) -> Void = { _ in }) -> TestStoreOf<WatchFeature> {
    var state = WatchFeature.State()
    state.connection = Connection(pair)
    state.current = view
    state.route = view.session == nil ? .idle : .session
    state.workout = workout ?? .running(since: now)
    state.workoutOwner = view.session?.id
    let pair = pair, sent = sent, now = now
    return TestStore(initialState: state) { WatchFeature() } withDependencies: {
      $0.credentialsClient.load = { pair }
      $0.continuousClock = clock
      $0.date = .constant(now)
      $0.coreClient.sendHeartRate = { _, bpm, at in
        sent.withValue { $0.append("\(bpm)@\(Int(at.timeIntervalSince(now)))") }
      }
      setUp(&$0)
    }
  }

  func testAReadingIsShownAndSentAtOnce() async {
    let clock = TestClock()
    let store = store(clock: clock)
    await store.send(.heartRateRead(reading(128))) {
      $0.heartRate = self.reading(128)
      $0.heartRateCooling = true
    }
    await clock.advance(by: .seconds(5))
    await store.receive(.heartRateCooled) { $0.heartRateCooling = false }
    XCTAssertEqual(sent.value, ["128@0"])
    await store.skipInFlightEffects()  // the 30 s display timer
  }

  func testWithinFiveSecondsReadingsWaitAndOnlyTheNewestIsSent() async {
    let clock = TestClock()
    let store = store(clock: clock)
    await store.send(.heartRateRead(reading(120))) {
      $0.heartRate = self.reading(120)
      $0.heartRateCooling = true
    }
    await clock.advance(by: .seconds(1))
    await store.send(.heartRateRead(reading(124, after: 1))) {
      $0.heartRate = self.reading(124, after: 1)
      $0.heartRateUnsent = self.reading(124, after: 1)
    }
    await clock.advance(by: .seconds(2))
    await store.send(.heartRateRead(reading(126, after: 3))) {
      $0.heartRate = self.reading(126, after: 3)
      $0.heartRateUnsent = self.reading(126, after: 3)
    }
    await clock.advance(by: .seconds(2))  // 5 s after the first send: the newest goes, and a new cool-down starts
    await store.receive(.heartRateCooled) { $0.heartRateUnsent = nil }
    await clock.advance(by: .seconds(5))
    await store.receive(.heartRateCooled) { $0.heartRateCooling = false }
    XCTAssertEqual(sent.value, ["120@0", "126@3"])  // 124 never went: 126 replaced it
    await store.skipInFlightEffects()
  }

  func testTheReadingIsHiddenWhenItIsThirtySecondsOld() async {
    let clock = TestClock()
    let store = store(clock: clock)
    await store.send(.heartRateRead(reading(128))) {
      $0.heartRate = self.reading(128)
      $0.heartRateCooling = true
    }
    await clock.advance(by: .seconds(5))
    await store.receive(.heartRateCooled) { $0.heartRateCooling = false }
    await clock.advance(by: .seconds(25))
    await store.receive(.heartRateExpired) { $0.heartRate = nil }
  }

  func testAReadingAlreadyOlderThanThirtySecondsIsNotShownButIsSent() async {
    let clock = TestClock()
    let store = store(clock: clock)
    await store.send(.heartRateRead(reading(110, after: -40))) { $0.heartRateCooling = true }
    await clock.advance(by: .seconds(5))
    await store.receive(.heartRateCooled) { $0.heartRateCooling = false }
    XCTAssertEqual(sent.value, ["110@-40"])  // core keeps it for the set it fell in
  }

  func testNothingIsSentWithoutARunningWorkoutForCoresSession() async {
    let clock = TestClock()
    let starting = store(clock: clock, workout: .starting)
    await starting.send(.heartRateRead(reading(100))) { $0.heartRate = self.reading(100) }
    await starting.skipInFlightEffects()
    let noSession = store(clock: clock, view: Samples.idle())
    await noSession.send(.heartRateRead(reading(101))) { $0.heartRate = self.reading(101) }
    await noSession.skipInFlightEffects()
    XCTAssertEqual(sent.value, [])
  }

  func testAFailedSendIsDroppedNotRetriedNorQueued() async {
    let clock = TestClock()
    let tries = LockIsolated(0)
    let store = store(clock: clock) {
      $0.coreClient.sendHeartRate = { _, _, _ in
        tries.withValue { $0 += 1 }
        throw CoreError.unreachable
      }
    }
    await store.send(.heartRateRead(reading(128))) {
      $0.heartRate = self.reading(128)
      $0.heartRateCooling = true
    }
    await clock.advance(by: .seconds(5))
    await store.receive(.heartRateCooled) { $0.heartRateCooling = false }  // nothing left to send
    XCTAssertEqual(tries.value, 1)
    XCTAssertEqual(store.state.outbox, Outbox())
    XCTAssertTrue(store.state.reachable)  // a lost reading says nothing about the gym
    await store.skipInFlightEffects()
  }

  func testTheAppListensToTheHealthWorkoutsReadingsFromLaunch() async {
    let clock = TestClock()
    let (readings, feed) = AsyncStream.makeStream(of: HeartRate.self)
    let now = now
    let store = TestStore(initialState: WatchFeature.State()) { WatchFeature() } withDependencies: {
      $0.credentialsClient.load = { nil }
      $0.continuousClock = clock
      $0.date = .constant(now)
      $0.watchLinkClient.updates = { AsyncStream { _ in } }
      $0.outboxClient = OutboxClient(load: { Outbox() }, save: { _ in })
      $0.healthWorkouts.heartRates = { readings }
    }
    await store.send(.appLaunched) { $0.route = .noCredentials }
    feed.yield(reading(97))
    await store.receive(.heartRateRead(reading(97))) { $0.heartRate = self.reading(97) }
    await store.skipInFlightEffects()
  }
}
