import ComposableArchitecture
import XCTest

/// Each Siri command: the requests it makes and the sentence it answers, for success and every error row.
final class IntentRunnerTests: XCTestCase {
  private let credentials = Credentials(server: URL(string: "http://gym-box.local:8090")!, token: "t0k3n")

  /// A runner with stored credentials, over a core that fails every call not set up in `configure`, and the log of
  /// the calls it made.
  private func runner(credentials: Credentials? = nil, hasCredentials: Bool = true,
                      _ configure: (inout CoreClient, LockIsolated<[String]>) -> Void) -> (IntentRunner, LockIsolated<[String]>) {
    let calls = LockIsolated<[String]>([])
    var core = CoreClient()
    configure(&core, calls)
    let stored = hasCredentials ? (credentials ?? self.credentials) : nil
    return (IntentRunner(credentials: { stored }, core: core), calls)
  }

  private func current(_ live: LiveState, _ calls: LockIsolated<[String]>) -> @Sendable (Credentials) async throws -> LiveState {
    { _ in calls.withValue { $0.append("GET current") }; return live }
  }

  // MARK: - start

  func testStartSaysWorkoutStarted() async throws {
    let (runner, calls) = runner { core, calls in
      core.start = { c in
        XCTAssertEqual(c.token, "t0k3n")
        calls.withValue { $0.append("POST sessions") }
        return StartResult(state: Samples.watching(), created: true)
      }
    }
    let sentence = try await runner.startWorkout()
    XCTAssertEqual(sentence, "Workout started.")
    XCTAssertEqual(calls.value, ["POST sessions"])
  }

  func testStartWhenOneIsRunningSaysHowLongItHasRun() async throws {
    let (runner, _) = runner { core, _ in
      core.start = { _ in StartResult(state: Samples.watching(), created: false) }
    }
    let sentence = try await runner.startWorkout()
    XCTAssertEqual(sentence, "Your workout is already running, 32 minutes in.")
  }

  func testStartWithoutCredentialsSendsYouToTheApp() async throws {
    let (runner, calls) = runner(hasCredentials: false) { _, _ in }
    let sentence = try await runner.startWorkout()
    XCTAssertEqual(sentence, "Spotter isn't connected. Open the app to set it up.")
    XCTAssertEqual(calls.value, [])
  }

  func testAStartAlsoStartsTheWatchWorkout() async throws {
    for created in [true, false] {
      let (made, calls) = runner { core, calls in
        core.start = { _ in
          calls.withValue { $0.append("POST sessions") }
          return StartResult(state: Samples.watching(), created: created)
        }
      }
      var runner = made
      runner.startWatchWorkout = { calls.withValue { $0.append("watch") } }
      _ = try await runner.startWorkout()
      XCTAssertEqual(calls.value, ["POST sessions", "watch"])
    }
  }

  func testAFailedStartLeavesTheWatchAlone() async throws {
    let (made, calls) = runner { core, _ in core.start = { _ in throw CoreError.unreachable } }
    var runner = made
    runner.startWatchWorkout = { calls.withValue { $0.append("watch") } }
    _ = try await runner.startWorkout()
    XCTAssertEqual(calls.value, [])
  }

  // MARK: - exercise

  func testExerciseSaysTheNextSetAndWeight() async throws {
    let (runner, calls) = runner { core, calls in
      core.current = current(Samples.watching(), calls)
      core.selectExercise = { _, exercise in
        calls.withValue { $0.append("POST exercise \(exercise.rawValue)") }
        return Samples.active(nextKg: 100)
      }
    }
    let sentence = try await runner.chooseExercise(.squat)
    XCTAssertEqual(sentence, "Squats. Set 1 at 100 kilos.")
    XCTAssertEqual(calls.value, ["GET current", "POST exercise squat"])
  }

  func testExerciseWithoutAWeightSaysJustTheName() async throws {
    let (runner, _) = runner { core, calls in
      core.current = current(Samples.watching(), calls)
      core.selectExercise = { _, _ in Samples.active(nextKg: nil) }
    }
    let sentence = try await runner.chooseExercise(.benchPress)
    XCTAssertEqual(sentence, "Bench press.")
  }

  func testExerciseWithNoWorkoutChangesNothing() async throws {
    let (runner, calls) = runner { core, calls in
      core.current = current(Samples.idle(), calls)
    }
    let sentence = try await runner.chooseExercise(.squat)
    XCTAssertEqual(sentence, "No workout is running. Say 'Spotter start a workout' first.")
    XCTAssertEqual(calls.value, ["GET current"])
  }

  // MARK: - end set

  func testEndSetSaysTheSavedSet() async throws {
    let (runner, calls) = runner { core, calls in
      core.current = current(Samples.setInProgress(reps: 8), calls)
      core.endSet = { _ in
        calls.withValue { $0.append("POST set/end") }
        var after = Samples.resting()
        after.sets[2] = SetView(id: "s3", position: 3, weightKg: 100, weightSource: "auto", reps: 8, partialReps: 0,
                                repsBySide: nil, startedAt: nil, endedAt: nil, open: false)
        return after
      }
    }
    let sentence = try await runner.endSet()
    XCTAssertEqual(sentence, "Set 3 saved: 8 reps at 100 kilos.")
    XCTAssertEqual(calls.value, ["GET current", "POST set/end"])
  }

  func testEndSetWithoutAWeight() async throws {
    let (runner, _) = runner { core, calls in
      var open = Samples.setInProgress(reps: 1)
      open.sets[2].weightKg = nil
      core.current = current(open, calls)
      core.endSet = { _ in
        var after = Samples.active()
        after.sets = [Samples.savedSet(1), Samples.savedSet(2), Samples.savedSet(3, kg: nil, reps: 1)]
        return after
      }
    }
    let sentence = try await runner.endSet()
    XCTAssertEqual(sentence, "Set 3 saved: 1 rep.")
  }

  func testEndSetWithNoSetOpenCallsNothingElse() async throws {
    let (runner, calls) = runner { core, calls in
      core.current = current(Samples.resting(), calls)
    }
    let sentence = try await runner.endSet()
    XCTAssertEqual(sentence, "No set is in progress.")
    XCTAssertEqual(calls.value, ["GET current"])
  }

  func testEndSetOfASetWithNoFullRepsSaysItWasNotSaved() async throws {
    let (runner, _) = runner { core, calls in
      core.current = current(Samples.setInProgress(reps: 0), calls)
      core.endSet = { _ in
        var after = Samples.active()
        after.sets = [Samples.savedSet(1), Samples.savedSet(2)]
        return after
      }
    }
    let sentence = try await runner.endSet()
    XCTAssertEqual(sentence, "Set 3 had no full reps, so it wasn't saved.")
  }

  // MARK: - weight

  func testWeightForTheNextSet() async throws {
    let (runner, calls) = runner { core, calls in
      core.current = current(Samples.resting(), calls)
      core.setWeight = { _, kg, source in
        calls.withValue { $0.append("POST weight \(Kilos.text(kg)) \(source.rawValue)") }
        return Samples.resting()
      }
    }
    let sentence = try await runner.setWeight(102.5)
    XCTAssertEqual(sentence, "102.5 kilos for set 4.")
    XCTAssertEqual(calls.value, ["GET current", "POST weight 102.5 voice"])
  }

  func testWeightForTheOpenSet() async throws {
    let (runner, _) = runner { core, calls in
      core.current = current(Samples.setInProgress(), calls)
      core.setWeight = { _, _, _ in Samples.setInProgress() }
    }
    let sentence = try await runner.setWeight(105)
    XCTAssertEqual(sentence, "105 kilos for set 3.")
  }

  func testAWeightOutOfRangeIsRefusedWithoutCallingCore() async throws {
    let (runner, calls) = runner { core, calls in
      core.current = current(Samples.resting(), calls)
    }
    let sentence = try await runner.setWeight(600)
    XCTAssertEqual(sentence, "That weight is out of range.")
    XCTAssertEqual(calls.value, ["GET current"])
  }

  func testCoresRangeErrorIsSpokenAsOutOfRange() async throws {
    let (runner, _) = runner { core, calls in
      core.current = current(Samples.resting(), calls)
      core.setWeight = { _, _, _ in throw CoreError.rejected(status: 422, detail: nil) }
    }
    let sentence = try await runner.setWeight(100)
    XCTAssertEqual(sentence, "That weight is out of range.")
  }

  func testAWeightBeforeAnExerciseSpeaksCoresConflict() async throws {
    let (runner, _) = runner { core, calls in
      core.current = current(Samples.watching(), calls)
      core.setWeight = { _, _, _ in
        throw CoreError.conflict(detail: "choose an exercise first: a weight belongs to an exercise's set")
      }
    }
    let sentence = try await runner.setWeight(100)
    XCTAssertEqual(sentence, "Choose an exercise first: a weight belongs to an exercise's set.")
  }

  // MARK: - done

  func testDoneCountsExercisesSetsAndMinutes() async throws {
    let (runner, calls) = runner { core, calls in
      core.current = current(Samples.resting(), calls)
      core.endSession = { _, reason in
        calls.withValue { $0.append("POST end \(reason.rawValue)") }
        return EndResult(state: Samples.idle(), ended: EndedSession(
          id: "abc", startedAt: "2026-11-21T17:58:00.000Z", endedAt: "2026-11-21T18:46:30.000Z", endedReason: "voice"))
      }
      core.session = { _, id in
        calls.withValue { $0.append("GET session \(id)") }
        return SessionDetail(id: id, startedAt: nil, endedAt: nil, blocks: [
          .init(exerciseSlug: "squat", sets: [.init(id: "1"), .init(id: "2"), .init(id: "3")]),
          .init(exerciseSlug: "bench_press", sets: [.init(id: "4"), .init(id: "5")]),
        ])
      }
    }
    let sentence = try await runner.endWorkout()
    XCTAssertEqual(sentence, "Workout done: 2 exercises, 5 sets, 48 minutes.")
    XCTAssertEqual(calls.value, ["GET current", "POST end voice", "GET session abc"])
  }

  func testDoneWhenTheCountsCannotBeReadSaysTheMinutesOnly() async throws {
    let (runner, _) = runner { core, calls in
      core.current = current(Samples.resting(), calls)
      core.endSession = { _, _ in
        EndResult(state: Samples.idle(), ended: EndedSession(
          id: "abc", startedAt: "2026-11-21T17:58:00.000Z", endedAt: "2026-11-21T18:46:30.000Z", endedReason: "voice"))
      }
      core.session = { _, _ in throw CoreError.unreachable }
    }
    let sentence = try await runner.endWorkout()
    XCTAssertEqual(sentence, "Workout done after 48 minutes.")
  }

  func testDoneWithNoWorkout() async throws {
    let (runner, calls) = runner { core, calls in
      core.current = current(Samples.idle(), calls)
    }
    let sentence = try await runner.endWorkout()
    XCTAssertEqual(sentence, "No workout is running. Say 'Spotter start a workout' first.")
    XCTAssertEqual(calls.value, ["GET current"])
  }

  // MARK: - the error table

  private func sentence(whenCurrentThrows error: Error) async throws -> String {
    let (runner, _) = runner { core, _ in core.current = { _ in throw error } }
    return try await runner.endSet()
  }

  func testUnreachable() async throws {
    let sentence = try await sentence(whenCurrentThrows: CoreError.unreachable)
    XCTAssertEqual(sentence, "I can't reach the gym server.")
  }

  func testWrongToken() async throws {
    let sentence = try await sentence(whenCurrentThrows: CoreError.unauthorized)
    XCTAssertEqual(sentence, "Spotter isn't connected. Open the app to set it up.")
  }

  func testNoCredentialsForACommandThatNeedsAWorkout() async throws {
    let (runner, calls) = runner(hasCredentials: false) { _, _ in }
    let sentence = try await runner.endSet()
    XCTAssertEqual(sentence, "Spotter isn't connected. Open the app to set it up.")
    XCTAssertEqual(calls.value, [])
  }

  func testDatabaseProblem() async throws {
    let sentence = try await sentence(whenCurrentThrows: CoreError.unavailable(detail: "could not save"))
    XCTAssertEqual(sentence, "The gym server has a problem right now.")
  }

  func testOtherErrorsSpeakAShortDetail() async throws {
    let short = try await sentence(whenCurrentThrows: CoreError.rejected(status: 500, detail: "could not save the set"))
    XCTAssertEqual(short, "Could not save the set.")
    let long = try await sentence(whenCurrentThrows: CoreError.rejected(status: 500, detail: String(repeating: "x", count: 121)))
    XCTAssertEqual(long, "That didn't work.")
    let none = try await sentence(whenCurrentThrows: CoreError.rejected(status: 422, detail: nil))
    XCTAssertEqual(none, "That didn't work.")
    let garbled = try await sentence(whenCurrentThrows: CoreError.malformed)
    XCTAssertEqual(garbled, "That didn't work.")
  }

  func testAConflictAfterThePreCheckIsSpokenAsCoresDetail() async throws {
    let (runner, _) = runner { core, calls in
      core.current = current(Samples.setInProgress(), calls)
      core.endSet = { _ in throw CoreError.conflict(detail: "no workout in progress") }
    }
    let sentence = try await runner.endSet()
    XCTAssertEqual(sentence, "No workout in progress.")
  }

  // MARK: - time budget, plurals and edges

  func testDoneGivesTheCountsAtMostTheTimeout() async throws {
    var (runner, _) = runner { core, calls in
      core.current = current(Samples.resting(), calls)
      core.endSession = { _, _ in
        EndResult(state: Samples.idle(), ended: EndedSession(
          id: "abc", startedAt: "2026-11-21T17:58:00.000Z", endedAt: "2026-11-21T18:46:30.000Z", endedReason: "voice"))
      }
      core.session = { _, _ in
        try await Task.sleep(for: .seconds(3600))  // never returns, but gives way when cancelled
        throw CoreError.unreachable
      }
    }
    runner.countsTimeout = .milliseconds(50)
    let sentence = try await runner.endWorkout()
    XCTAssertEqual(sentence, "Workout done after 48 minutes.")
  }

  func testAnOuterCancellationDuringTheCountsStillRethrows() async {
    var (runner, _) = runner { core, calls in
      core.current = current(Samples.resting(), calls)
      core.endSession = { _, _ in
        EndResult(state: Samples.idle(), ended: EndedSession(
          id: "abc", startedAt: "2026-11-21T17:58:00.000Z", endedAt: "2026-11-21T18:46:30.000Z", endedReason: "voice"))
      }
      core.session = { _, _ in
        try await Task.sleep(for: .seconds(3600))
        throw CoreError.unreachable
      }
    }
    runner.countsTimeout = .seconds(3600)
    let task = Task { try await runner.endWorkout() }
    try? await Task.sleep(for: .milliseconds(100))
    task.cancel()
    do {
      let said = try await task.value
      XCTFail("spoke \(said)")
    } catch {
      XCTAssertTrue(error is CancellationError, "\(error)")
    }
  }

  func testAlreadyRunningFromTheStartOrWithNoMinutes() async throws {
    var justStarted = Samples.watching()
    justStarted.serverTime = "2026-11-21T17:58:30.000Z"
    let (a, _) = runner { core, _ in core.start = { _ in StartResult(state: justStarted, created: false) } }
    let zero = try await a.startWorkout()
    XCTAssertEqual(zero, "Your workout is already running; it just started.")
    let (b, _) = runner { core, _ in core.start = { _ in StartResult(state: Samples.idle(), created: false) } }
    let unknown = try await b.startWorkout()
    XCTAssertEqual(unknown, "Your workout is already running; it just started.")
    var oneMinute = Samples.watching()
    oneMinute.serverTime = "2026-11-21T17:59:10.000Z"
    let (c, _) = runner { core, _ in core.start = { _ in StartResult(state: oneMinute, created: false) } }
    let one = try await c.startWorkout()
    XCTAssertEqual(one, "Your workout is already running, 1 minute in.")
  }

  func testDoneSingularsAndEmptyBlocksNotCounted() async throws {
    let (runner, _) = runner { core, calls in
      core.current = current(Samples.resting(), calls)
      core.endSession = { _, _ in
        EndResult(state: Samples.idle(), ended: EndedSession(
          id: "abc", startedAt: "2026-11-21T18:00:00.000Z", endedAt: "2026-11-21T18:01:20.000Z", endedReason: "voice"))
      }
      core.session = { _, id in
        SessionDetail(id: id, startedAt: nil, endedAt: nil, blocks: [
          .init(exerciseSlug: "squat", sets: [.init(id: "1")]),
          .init(exerciseSlug: "curl", sets: []),
        ])
      }
    }
    let sentence = try await runner.endWorkout()
    XCTAssertEqual(sentence, "Workout done: 1 exercise, 1 set, 1 minute.")
  }

  func testWeightBoundsAndOneKilo() async throws {
    for kg in [0.0, 500, 1] {
      let (runner, calls) = runner { core, calls in
        core.current = current(Samples.resting(), calls)
        core.setWeight = { _, _, _ in Samples.resting() }
      }
      let sentence = try await runner.setWeight(kg)
      XCTAssertEqual(sentence, kg == 1 ? "1 kilo for set 4." : "\(Kilos.text(kg)) kilos for set 4.")
      XCTAssertEqual(calls.value, ["GET current"])
    }
    for kg in [-1.0, .nan] {
      let (runner, calls) = runner { core, calls in core.current = current(Samples.resting(), calls) }
      let sentence = try await runner.setWeight(kg)
      XCTAssertEqual(sentence, "That weight is out of range.")
      XCTAssertEqual(calls.value, ["GET current"])
    }
  }

  func testExerciseAtOneKilo() async throws {
    let (runner, _) = runner { core, calls in
      core.current = current(Samples.watching(), calls)
      core.selectExercise = { _, _ in Samples.active(nextKg: 1) }
    }
    let sentence = try await runner.chooseExercise(.squat)
    XCTAssertEqual(sentence, "Squats. Set 1 at 1 kilo.")
    XCTAssertEqual(Say.setSaved(position: 2, reps: 5, kg: 1), "Set 2 saved: 5 reps at 1 kilo.")
  }

  func testDetailLengthPunctuationAndBlank() async throws {
    let exact = String(repeating: "x", count: 119) + "y"
    let spoken = try await sentence(whenCurrentThrows: CoreError.rejected(status: 500, detail: exact))
    XCTAssertEqual(spoken, "X" + String(repeating: "x", count: 118) + "y.")
    let stop = try await sentence(whenCurrentThrows: CoreError.conflict(detail: "already done."))
    XCTAssertEqual(stop, "Already done.")
    let question = try await sentence(whenCurrentThrows: CoreError.conflict(detail: "which set?"))
    XCTAssertEqual(question, "Which set?")
    let blank = try await sentence(whenCurrentThrows: CoreError.conflict(detail: "  \n "))
    XCTAssertEqual(blank, "That didn't work.")
  }

  // MARK: - cancellation

  private func assertCancelled(_ error: Error, _ command: (IntentRunner) async throws -> String,
                               _ configure: (inout CoreClient, LockIsolated<[String]>) -> Void,
                               file: StaticString = #filePath, line: UInt = #line) async {
    let (runner, _) = runner(configure)
    do {
      let said = try await command(runner)
      XCTFail("spoke \(said)", file: file, line: line)
    } catch {
      XCTAssertTrue(error is CancellationError, "\(error)", file: file, line: line)
    }
  }

  func testCancellationIsRethrownNotSpoken() async {
    for error in [CancellationError() as Error, URLError(.cancelled)] {
      // On the first call.
      await assertCancelled(error, { try await $0.startWorkout() }) { core, _ in core.start = { _ in throw error } }
      await assertCancelled(error, { try await $0.endSet() }) { core, _ in core.current = { _ in throw error } }
      // On the call after the pre-check.
      await assertCancelled(error, { try await $0.chooseExercise(.squat) }) { core, calls in
        core.current = current(Samples.watching(), calls)
        core.selectExercise = { _, _ in throw error }
      }
      await assertCancelled(error, { try await $0.endSet() }) { core, calls in
        core.current = current(Samples.setInProgress(), calls)
        core.endSet = { _ in throw error }
      }
      await assertCancelled(error, { try await $0.setWeight(100) }) { core, calls in
        core.current = current(Samples.resting(), calls)
        core.setWeight = { _, _, _ in throw error }
      }
      await assertCancelled(error, { try await $0.endWorkout() }) { core, calls in
        core.current = current(Samples.resting(), calls)
        core.endSession = { _, _ in throw error }
      }
      // On the counts, after the workout has ended: not "Workout done, M minutes."
      await assertCancelled(error, { try await $0.endWorkout() }) { core, calls in
        core.current = current(Samples.resting(), calls)
        core.endSession = { _, _ in
          EndResult(state: Samples.idle(), ended: EndedSession(
            id: "abc", startedAt: "2026-11-21T17:58:00.000Z", endedAt: "2026-11-21T18:46:30.000Z", endedReason: "voice"))
        }
        core.session = { _, _ in throw error }
      }
    }
  }

  // MARK: - start set (manual exercises, spec 2026-12-08 §2)

  func testStartSetStartsAManualSet() async throws {
    let (runner, calls) = runner { core, calls in
      core.current = current(Samples.walkResting(), calls)
      core.startSet = { _ in
        calls.withValue { $0.append("POST set/start") }
        return Samples.walkInProgress()
      }
    }
    let sentence = try await runner.startSet()
    XCTAssertEqual(sentence, "Farmer's walk, set 2 started.")
    XCTAssertEqual(calls.value, ["GET current", "POST set/start"])
  }

  func testStartSetForACountedExerciseCallsNothingElse() async throws {
    let (runner, calls) = runner { core, calls in core.current = current(Samples.resting(), calls) }
    let sentence = try await runner.startSet()
    XCTAssertEqual(sentence, "No need: the set starts with your first rep.")
    XCTAssertEqual(calls.value, ["GET current"])
  }

  func testStartSetBeforeAnExerciseOrWhileOneRuns() async throws {
    let (noExercise, _) = runner { core, calls in core.current = current(Samples.watching(), calls) }
    let first = try await noExercise.startSet()
    XCTAssertEqual(first, "Choose an exercise first.")
    let (running, _) = runner { core, calls in core.current = current(Samples.walkInProgress(), calls) }
    let second = try await running.startSet()
    XCTAssertEqual(second, "Set 2 is already running.")
    let (idle, _) = runner { core, calls in core.current = current(Samples.idle(), calls) }
    let third = try await idle.startSet()
    XCTAssertEqual(third, "No workout is running. Say 'Spotter start a workout' first.")
  }

  func testStartSetSpeaksCoresConflict() async throws {
    let (runner, _) = runner { core, calls in
      core.current = current(Samples.walkResting(), calls)
      core.startSet = { _ in throw CoreError.conflict(detail: "a set is already in progress") }
    }
    let sentence = try await runner.startSet()
    XCTAssertEqual(sentence, "A set is already in progress.")
  }

  func testEndSetOfAManualSetSaysItsNumber() async throws {
    let (runner, calls) = runner { core, calls in
      core.current = current(Samples.walkInProgress(), calls)
      core.endSet = { _ in
        calls.withValue { $0.append("POST set/end") }
        return Samples.walkSaved()
      }
    }
    let sentence = try await runner.endSet()
    XCTAssertEqual(sentence, "Set 2 saved: 40 metres at 60 kilos.")
    XCTAssertEqual(calls.value, ["GET current", "POST set/end"])
  }

  func testManualSetSentences() {
    XCTAssertEqual(Say.manualSetSaved(position: 1, measure: .time, set: Samples.manualSet(1, kg: nil, seconds: 45),
                                      bodyweight: true), "Set 1 saved: 45 seconds.")
    XCTAssertEqual(Say.manualSetSaved(position: 3, measure: .reps, set: Samples.manualSet(3, kg: 10, reps: 8),
                                      bodyweight: true), "Set 3 saved: 8 reps with 10 kilos added.")
    XCTAssertEqual(Say.manualSetSaved(position: 2, measure: .reps, set: Samples.manualSet(2, kg: 0, reps: 1),
                                      bodyweight: true), "Set 2 saved: 1 rep.")
    XCTAssertEqual(Say.manualSetSaved(position: 1, measure: .distance, set: Samples.manualSet(1, kg: 1, distance: 1),
                                      bodyweight: false), "Set 1 saved: 1 metre at 1 kilo.")
  }
}
