import ComposableArchitecture
import XCTest

/// The History tab's reducer (spec 2026-12-08 §3): the list, a session's detail, and the corrections.
@MainActor
final class HistoryFeatureTests: XCTestCase {
  private let pair = Credentials(server: URL(string: "http://gym-box.local:8090")!, token: "0123456789abcdef")
  private let list = [
    SessionSummary(id: "w1", startedAt: Samples.startedAt, endedAt: nil, status: "open", endedReason: nil,
                   exercises: ["squat", "farmers_walk"], sets: 4),
    SessionSummary(id: "a", startedAt: "2026-11-20T18:00:00.000Z", endedAt: "2026-11-20T18:48:00.000Z",
                   status: "ended", endedReason: "voice", exercises: ["squat"], sets: 4),
  ]

  private func store(_ state: HistoryFeature.State = HistoryFeature.State(), clock: TestClock<Duration> = TestClock(),
                     _ setUp: @escaping (inout DependencyValues) -> Void = { _ in }) -> TestStoreOf<HistoryFeature> {
    let pair = pair
    return TestStore(initialState: state) { HistoryFeature() } withDependencies: {
      $0.credentialsClient.load = { pair }
      $0.continuousClock = clock
      setUp(&$0)
    }
  }

  // MARK: - list and detail

  func testTheListIsCoresNewestFirst() async {
    let list = list
    let store = store {
      $0.coreClient.sessions = { _, limit in
        XCTAssertEqual(limit, 30)
        return list
      }
    }
    await store.send(.appeared) { $0.loading = true }
    await store.receive(.sessionsLoaded(list)) {
      $0.loading = false
      $0.sessions = list
    }
  }

  func testTappingASessionShowsItsDetail() async {
    let store = store {
      $0.coreClient.session = { _, id in
        XCTAssertEqual(id, "w1")
        return Samples.detail()
      }
    }
    await store.send(.sessionTapped("w1")) { $0.opened = "w1" }
    await store.receive(.detailLoaded(Samples.detail())) { $0.detail = Samples.detail() }
    await store.send(.detailClosed) {
      $0.opened = nil
      $0.detail = nil
    }
  }

  func testALateDetailOfAnotherSessionIsDropped() async {
    var state = HistoryFeature.State()
    state.opened = "a"
    let store = store(state)
    await store.send(.detailLoaded(Samples.detail()))
  }

  func testAFailedLoadSaysWhyForSixSeconds() async {
    let clock = TestClock()
    let store = store(clock: clock) { $0.coreClient.sessions = { _, _ in throw CoreError.unreachable } }
    await store.send(.appeared) { $0.loading = true }
    await store.receive(.loadFailed("I can't reach the gym server.")) {
      $0.loading = false
      $0.failure = "I can't reach the gym server."
    }
    await clock.advance(by: .seconds(6))
    await store.receive(.failureExpired) { $0.failure = nil }
  }

  func testAWrongTokenIsTheAppsToHandle() async {
    let store = store { $0.coreClient.sessions = { _, _ in throw CoreError.unauthorized } }
    await store.send(.appeared) { $0.loading = true }
    await store.receive(.delegate(.unauthorized))
  }

  // MARK: - corrections

  private func opened() -> HistoryFeature.State {
    var state = HistoryFeature.State()
    state.opened = "w1"
    state.detail = Samples.detail()
    return state
  }

  func testChangingASetSendsWhatChangedAndShowsTheAnswer() async {
    let sent = LockIsolated<[SetChange]>([])
    var edited = Samples.detail()
    edited.blocks[1].sets[0].distanceM = 45
    let answer = edited
    let store = store(opened()) {
      $0.coreClient.patchSet = { _, id, change in
        XCTAssertEqual(id, "m1")
        sent.withValue { $0.append(change) }
        return answer
      }
    }
    let walks = Samples.detail().blocks[1]
    let editor = SetEditor(set: walks.sets[0], in: walks)
    await store.send(.setTapped(blockId: "b3", setId: "m1")) { $0.editor = editor }
    var values = editor.values
    values.metres = 45
    await store.send(.editorChanged(values)) { $0.editor?.values = values }
    await store.send(.editorSaveTapped) { $0.saving = true }
    await store.receive(.edited(answer)) {
      $0.saving = false
      $0.editor = nil
      $0.detail = answer
    }
    XCTAssertEqual(sent.value, [SetChange(distanceM: 45)])
  }

  func testSavingAnUnchangedSetSendsNothing() async {
    let store = store(opened())
    let squats = Samples.detail().blocks[0]
    await store.send(.setTapped(blockId: "b1", setId: "s1")) { $0.editor = SetEditor(set: squats.sets[0], in: squats) }
    await store.send(.editorSaveTapped) { $0.editor = nil }
  }

  func testDeletingASetAsksFirst() async {
    var after = Samples.detail()
    after.blocks[1].sets.removeLast()
    let answer = after
    let store = store(opened()) {
      $0.coreClient.deleteSet = { _, id in
        XCTAssertEqual(id, "m2")
        return answer
      }
    }
    await store.send(.deleteSwiped(setId: "m2")) { $0.confirmingDelete = "m2" }
    await store.send(.deleteCancelled) { $0.confirmingDelete = nil }
    await store.send(.deleteSwiped(setId: "m2")) { $0.confirmingDelete = "m2" }
    await store.send(.deleteConfirmed) {
      $0.confirmingDelete = nil
      $0.saving = true
    }
    await store.receive(.edited(answer)) {
      $0.saving = false
      $0.detail = answer
    }
  }

  func testTheSetInProgressSaysFinishTheSetFirst() async {
    let clock = TestClock()
    let store = store(opened(), clock: clock) {
      $0.coreClient.deleteSet = { _, _ in
        throw CoreError.conflict(detail: "Finish the set first: the set in progress can't be changed")
      }
    }
    await store.send(.deleteSwiped(setId: "m2")) { $0.confirmingDelete = "m2" }
    await store.send(.deleteConfirmed) {
      $0.confirmingDelete = nil
      $0.saving = true
    }
    await store.receive(.editFailed("Finish the set first.")) {
      $0.saving = false
      $0.failure = "Finish the set first."
    }
    await clock.advance(by: .seconds(6))
    await store.receive(.failureExpired) { $0.failure = nil }
  }

  func testAddingASetUnderABlockAndAnExerciseAtTheEnd() async {
    let added = LockIsolated<[NewSet]>([])
    let store = store(opened()) {
      $0.coreClient.addSet = { _, session, set in
        XCTAssertEqual(session, "w1")
        added.withValue { $0.append(set) }
        return Samples.detail()
      }
    }
    let walks = Samples.detail().blocks[1]
    await store.send(.addSetTapped(blockId: "b3")) { $0.editor = SetEditor(adding: .farmersWalk, after: walks.sets.last) }
    await store.send(.editorSaveTapped) { $0.saving = true }
    await store.receive(.edited(Samples.detail())) {
      $0.saving = false
      $0.editor = nil
    }
    await store.send(.addExerciseTapped) { $0.choosingExercise = true }
    await store.send(.addExerciseChosen(.pullup)) {
      $0.choosingExercise = false
      $0.editor = SetEditor(adding: .pullup, after: nil)
    }
    var values = SetEditor(adding: .pullup, after: nil).values
    values.reps = 8
    values.weightKg = 10
    await store.send(.editorChanged(values)) { $0.editor?.values = values }
    await store.send(.editorSaveTapped) { $0.saving = true }
    await store.receive(.edited(Samples.detail())) {
      $0.saving = false
      $0.editor = nil
    }
    XCTAssertEqual(added.value, [NewSet(exercise: "farmers_walk", weightKg: 60, distanceM: 35),
                                 NewSet(exercise: "pullup", weightKg: 10, reps: 8)])
  }

  func testRelabellingABlock() async {
    var relabelled = Samples.detail()
    relabelled.blocks[0].exerciseSlug = "deadlift"
    let answer = relabelled
    let store = store(opened()) {
      $0.coreClient.relabelBlock = { _, id, exercise in
        XCTAssertEqual(id, "b1")
        XCTAssertEqual(exercise, .deadlift)
        return answer
      }
    }
    await store.send(.exerciseNameTapped(blockId: "b1")) { $0.relabeling = "b1" }
    await store.send(.relabelChosen(.deadlift)) {
      $0.relabeling = nil
      $0.saving = true
    }
    await store.receive(.edited(answer)) {
      $0.saving = false
      $0.detail = answer
    }
  }
}
