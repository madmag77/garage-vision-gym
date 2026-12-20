import ComposableArchitecture
import XCTest

/// The Progress tab's reducer (spec 2026-12-18 §1): the calendar, a day's workout, the exercises and one's progress.
@MainActor
final class ProgressFeatureTests: XCTestCase {
  private let pair = Credentials(server: URL(string: "http://gym-box.local:8090")!, token: "0123456789abcdef")

  private func store(_ state: ProgressFeature.State = ProgressFeature.State(), clock: TestClock<Duration> = TestClock(),
                     _ setUp: @escaping (inout DependencyValues) -> Void = { _ in }) -> TestStoreOf<ProgressFeature> {
    let pair = pair
    return TestStore(initialState: state) { ProgressFeature() } withDependencies: {
      $0.credentialsClient.load = { pair }
      $0.continuousClock = clock
      $0.coreClient.trainingDays = { _ in Samples.trainingDays() }
      $0.coreClient.progressExercises = { _ in Samples.progressExercises() }
      $0.coreClient.muscleSets = { _ in Samples.muscleSets() }
      $0.coreClient.session = { _, _ in Samples.detail() }
      $0.coreClient.exerciseProgress = { _, slug in
        XCTAssertEqual(slug, "bench_press")
        return Samples.benchProgress()
      }
      setUp(&$0)
    }
  }

  func testItOpensOnTheCalendarAndLoadsEachPartWhenItIsShown() async {
    let store = store()
    await store.send(.appeared)
    await store.receive(.daysLoaded(Samples.trainingDays())) { $0.days = Samples.trainingDays() }
    await store.send(.partChosen(.exercises)) { $0.part = .exercises }
    await store.receive(.exercisesLoaded(Samples.progressExercises())) { $0.exercises = Samples.progressExercises() }
  }

  func testTheMusclesLoadAWeekIsChosenAndAMuscleOpensAndCloses() async {
    let store = store()
    await store.send(.partChosen(.muscles)) { $0.part = .muscles }
    await store.receive(.musclesLoaded(Samples.muscleSets())) { $0.muscles = Samples.muscleSets() }
    await store.send(.weekChosen(1)) { $0.weeksBack = 1 }
    await store.send(.weekChosen(0)) { $0.weeksBack = 0 }
    await store.send(.weekChosen(-1))  // no week after this one
    await store.send(.muscleTapped("chest")) { $0.openMuscle = "chest" }
    await store.send(.muscleTapped("triceps")) { $0.openMuscle = "triceps" }
    await store.send(.muscleTapped("triceps")) { $0.openMuscle = nil }
  }

  func testADaysWorkoutOpensAndClosingItLoadsTheDaysAgain() async {
    let store = store()
    await store.send(.dayTapped([TrainingDay(sessionId: "w1", startedAt: Samples.startedAt, sets: 5)]))
    await store.receive(.workout(.sessionTapped("w1"))) { $0.workout.opened = "w1" }
    await store.receive(.workout(.detailLoaded(Samples.detail()))) { $0.workout.detail = Samples.detail() }
    await store.send(.workout(.detailClosed)) {
      $0.workout.opened = nil
      $0.workout.detail = nil
    }
    await store.receive(.daysLoaded(Samples.trainingDays())) { $0.days = Samples.trainingDays() }
  }

  func testADayWithTwoWorkoutsAsksWhich() async {
    let both = Array(Samples.trainingDays().prefix(2))
    let store = store { $0.coreClient.session = { _, _ in throw CancellationError() } }
    await store.send(.dayTapped(both)) { $0.choosingDay = both }
    await store.send(.dayChoiceCancelled) { $0.choosingDay = [] }
    await store.send(.dayTapped(both)) { $0.choosingDay = both }
    await store.send(.workoutChosen("c")) { $0.choosingDay = [] }
    await store.receive(.workout(.sessionTapped("c"))) { $0.workout.opened = "c" }
  }

  func testAnExerciseShowsItsFirstMetricUntilAnotherIsTapped() async {
    let bench = Samples.progressExercises()[0]
    let store = store()
    await store.send(.exerciseTapped(bench)) { $0.opened = bench }
    XCTAssertNil(store.state.shownMetric)
    await store.send(.exerciseAppeared)
    await store.receive(.progressLoaded(Samples.benchProgress())) { $0.progress = Samples.benchProgress() }
    XCTAssertEqual(store.state.shownMetric, .weight)
    await store.send(.metricTapped(.volume)) { $0.metric = .volume }
    XCTAssertEqual(store.state.shownMetric, .volume)
    await store.send(.spanChosen(.all)) { $0.span = .all }
    await store.send(.exerciseClosed) {
      $0.opened = nil
      $0.progress = nil
    }
    await store.send(.progressLoaded(Samples.benchProgress()))  // late: dropped
  }

  func testAFailureIsShownForSixSecondsAndARefusedTokenGoesToTheApp() async {
    let clock = TestClock()
    let store = store(clock: clock) {
      $0.coreClient.trainingDays = { _ in throw CoreError.unreachable }
      $0.coreClient.progressExercises = { _ in throw CoreError.unauthorized }
    }
    await store.send(.appeared)
    await store.receive(.loadFailed("I can't reach the gym server.")) { $0.failure = "I can't reach the gym server." }
    await clock.advance(by: .seconds(6))
    await store.receive(.failureExpired) { $0.failure = nil }
    await store.send(.partChosen(.exercises)) { $0.part = .exercises }
    await store.receive(.delegate(.unauthorized))
    await store.send(.workout(.delegate(.unauthorized)))
    await store.receive(.delegate(.unauthorized))
  }
}
