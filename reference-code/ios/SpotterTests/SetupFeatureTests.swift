import ComposableArchitecture
import XCTest

@MainActor
final class SetupFeatureTests: XCTestCase {
  private let pair = Credentials(server: URL(string: "http://gym-box.local:8090")!, token: "0123456789abcdef")
  private let healthy = Health(ok: true, version: "3f2a9c1b7d4e")

  private func store(_ state: SetupFeature.State = SetupFeature.State(),
                     _ setUp: (inout DependencyValues) -> Void = { _ in }) -> TestStoreOf<SetupFeature> {
    TestStore(initialState: state) { SetupFeature() } withDependencies: { setUp(&$0) }
  }

  func testAPassingTestChecksHealthThenTheToken() async {
    let asked = LockIsolated<[String]>([])
    let store = store { [healthy] in
      $0.coreClient.health = { server in asked.withValue { $0.append("healthz \(server.absoluteString)") }; return healthy }
      $0.coreClient.current = { c in asked.withValue { $0.append("current \(c.token)") }; return Samples.idle() }
    }
    await store.send(.testTapped(pair)) { $0.status = .testing }
    await store.receive(.testFinished(nil)) { $0.status = .passed }
    XCTAssertEqual(asked.value, ["healthz http://gym-box.local:8090", "current 0123456789abcdef"])
  }

  func testAnUnreachableServer() async {
    let store = store { $0.coreClient.health = { _ in throw CoreError.unreachable } }
    await store.send(.testTapped(pair)) { $0.status = .testing }
    await store.receive(.testFinished(.notReachable)) { $0.status = .failed(.notReachable) }
  }

  func testSomethingThatIsNotAGymServer() async {
    let store = store { $0.coreClient.health = { _ in throw CoreError.malformed } }
    await store.send(.testTapped(pair)) { $0.status = .testing }
    await store.receive(.testFinished(.notGymServer)) { $0.status = .failed(.notGymServer) }
  }

  func testAHealthAnswerWithoutAVersionIsNotAGymServer() async {
    let store = store { $0.coreClient.health = { _ in Health(ok: true, version: "") } }
    await store.send(.testTapped(pair)) { $0.status = .testing }
    await store.receive(.testFinished(.notGymServer)) { $0.status = .failed(.notGymServer) }
  }

  func testAWrongToken() async {
    let store = store { [healthy] in
      $0.coreClient.health = { _ in healthy }
      $0.coreClient.current = { _ in throw CoreError.unauthorized }
    }
    await store.send(.testTapped(pair)) { $0.status = .testing }
    await store.receive(.testFinished(.wrongToken)) { $0.status = .failed(.wrongToken) }
  }

  func testSavingStoresThePairAndReportsOnlyItsLastFourCharacters() async {
    let saved = LockIsolated<Credentials?>(nil)
    let store = store(SetupFeature.State(status: .passed)) {
      $0.credentialsClient.save = { saved.setValue($0) }
    }
    await store.send(.saveTapped(pair)) { $0.status = .saving }
    await store.receive(.delegate(.saved(Connection(server: URL(string: "http://gym-box.local:8090")!,
                                                    tokenLast4: "cdef"))))
    XCTAssertEqual(saved.value, pair)
  }

  func testSetupOpenedWithAWrongTokenKeepsTheMessageUntilTheFieldsChange() async {
    let existing = Connection(pair)
    let store = store(SetupFeature.State(existing: existing, status: .failed(.wrongToken)))
    // Nothing but an edit clears it (the view sets the address as the field's starting value, so opening sends no edit).
    XCTAssertEqual(store.state.status, .failed(.wrongToken))
    await store.send(.fieldsChanged) { $0.status = .idle }
  }

  func testNothingIsSavedBeforeTheTestPasses() async {
    let untested = store()
    await untested.send(.saveTapped(pair))
    let failed = store(SetupFeature.State(status: .failed(.wrongToken)))
    await failed.send(.saveTapped(pair))
  }

  func testEditingAfterAPassedTestNeedsAnotherTest() async {
    let store = store(SetupFeature.State(status: .passed))
    await store.send(.fieldsChanged) { $0.status = .idle }
    await store.send(.saveTapped(pair))
  }

  func testAKeychainFailureIsShown() async {
    let store = store(SetupFeature.State(status: .passed)) {
      $0.credentialsClient.save = { _ in throw KeychainStore.Failure(status: -25308) }
    }
    await store.send(.saveTapped(pair)) { $0.status = .saving }
    await store.receive(.saveFailed) { $0.status = .failed(.notSaved) }
  }

  func testDisconnectClearsTheKeychain() async {
    let cleared = LockIsolated(false)
    let existing = Connection(server: URL(string: "http://gym-box.local:8090")!, tokenLast4: "cdef")
    let store = store(SetupFeature.State(existing: existing)) {
      $0.credentialsClient.clear = { cleared.setValue(true) }
    }
    await store.send(.disconnectTapped)
    await store.receive(.delegate(.disconnected))
    XCTAssertTrue(cleared.value)
  }

  func testDisconnectFailureIsShownAndStaysConnected() async {
    let existing = Connection(server: URL(string: "http://gym-box.local:8090")!, tokenLast4: "cdef")
    let store = store(SetupFeature.State(existing: existing)) {
      $0.credentialsClient.clear = { throw KeychainStore.Failure(status: -25244) }
    }
    await store.send(.disconnectTapped)
    await store.receive(.disconnectFailed) { $0.status = .failed(.notRemoved) }
    XCTAssertEqual(store.state.existing, existing)
    XCTAssertEqual(SetupFailure.notRemoved.message, "Couldn't remove the stored token")
  }

  func testFieldsChangedCancelsARunningTest() async {
    let store = store { $0.coreClient.health = { _ in try await Task.never() } }
    await store.send(.testTapped(pair)) { $0.status = .testing }
    await store.send(.fieldsChanged) { $0.status = .idle }
    await store.finish()
  }

  func testTappingTestTwiceFinishesOnce() async {
    let calls = LockIsolated(0)
    let store = store { [healthy] in
      $0.coreClient.health = { _ in
        calls.withValue { $0 += 1 }
        try await Task.sleep(for: .milliseconds(50))
        return healthy
      }
      $0.coreClient.current = { _ in Samples.idle() }
    }
    await store.send(.testTapped(pair)) { $0.status = .testing }
    await store.send(.testTapped(pair))
    await store.receive(.testFinished(nil)) { $0.status = .passed }
    await store.finish()
    XCTAssertEqual(calls.value, 2)
  }

  func testTestIsIgnoredWhileSaving() async {
    let store = store(SetupFeature.State(status: .saving))
    await store.send(.testTapped(pair))
  }

  func testDisconnectCancelsARunningTest() async {
    let store = store { $0.coreClient.health = { _ in try await Task.never() }
                        $0.credentialsClient.clear = {} }
    await store.send(.testTapped(pair)) { $0.status = .testing }
    await store.send(.disconnectTapped)
    await store.receive(.delegate(.disconnected))
    await store.finish()
  }

  func testClose() async {
    let store = store()
    await store.send(.closeTapped)
    await store.receive(.delegate(.closed))
  }
}
