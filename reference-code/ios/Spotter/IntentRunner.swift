import Foundation

/// What each Siri command does, as a sentence. The App Intents (Intents.swift) are thin wrappers around this, and
/// it goes nowhere near the TCA store: a Siri run may start the app with no scene at all.
///
/// Exercise, end set, weight and done read GET /sessions/current first. Core answers 409 both for "no workout" and
/// for its other conflicts, and its end set does nothing, silently, when no set is open; the snapshot tells them
/// apart. Every error is one sentence and leaves the workout as it was.
struct IntentRunner: Sendable {
  var credentials: @Sendable () -> Credentials?
  var core: CoreClient
  /// The most `endWorkout` waits for the optional counts; after that it says the minutes only.
  var countsTimeout: Duration = .seconds(2)
  /// After a start core accepted: asks the Watch to start the Health workout (`startWatchApp`). Never spoken; the
  /// Watch also catches up by itself when its app is opened.
  var startWatchWorkout: @Sendable () async -> Void = {}

  /// Siri gives up after about 10 s. A command makes up to three calls, so each gets 4 s (the counts only 2 s).
  static let siriTimeout: TimeInterval = 4

  func startWorkout() async throws -> String {
    guard let credentials = credentials() else { return Say.notConnected }
    do {
      let result = try await core.start(credentials)
      await startWatchWorkout()
      if result.created { return Say.workoutStarted }
      return Say.alreadyRunning(minutes: Self.minutesIn(result.state))
    } catch {
      return try Self.spoken(error)
    }
  }

  func chooseExercise(_ exercise: Exercise) async throws -> String {
    try await withWorkout { credentials, _ in
      let view = try await core.selectExercise(credentials, exercise)
      return Say.exerciseChosen(exercise, next: view.next)
    }
  }

  func endSet() async throws -> String {
    try await withWorkout { credentials, current in
      guard let open = current.openSet else { return Say.noSetInProgress }
      let view = try await core.endSet(credentials)
      guard let saved = view.sets.first(where: { $0.id == open.id }) else {
        return Say.setNotSaved(position: open.position)
      }
      if let exercise = current.exercise, exercise.manual {
        return Say.manualSetSaved(position: saved.position, measure: exercise.measure, set: saved,
                                  bodyweight: exercise.category == "bodyweight")
      }
      return Say.setSaved(position: saved.position, reps: saved.reps, kg: saved.weightKg)
    }
  }

  /// Start set: only for a manual exercise (spec 2026-12-08 §2); a counted set starts with its first rep.
  func startSet() async throws -> String {
    try await withWorkout { credentials, current in
      guard let exercise = current.exercise else { return Say.chooseExerciseFirst }
      guard exercise.manual else { return Say.setStartsItself }
      if let open = current.openSet { return Say.setAlreadyRunning(position: open.position) }
      let view = try await core.startSet(credentials)
      let name = Exercise(rawValue: exercise.slug)?.spokenName ?? exercise.name
      return Say.setStarted(name, position: view.openSet?.position ?? current.next?.position ?? 1)
    }
  }

  func setWeight(_ kg: Double) async throws -> String {
    try await withWorkout { credentials, _ in
      guard Weights.range.contains(kg) else { return Say.weightOutOfRange }
      do {
        let view = try await core.setWeight(credentials, kg, .voice)
        return Say.weightSet(kg: kg, position: view.openSet?.position ?? view.next?.position)
      } catch CoreError.rejected(status: 422, detail: _) {
        return Say.weightOutOfRange
      }
    }
  }

  func endWorkout() async throws -> String {
    try await withWorkout { credentials, current in
      let result = try await core.endSession(credentials, .voice)
      let minutes = Timestamp.minutes(from: result.ended.startedAt, to: result.ended.endedAt)
        ?? Self.minutesIn(current) ?? 0
      do {
        let detail = try await counts(credentials, id: result.ended.id)
        return Say.workoutDone(exercises: detail.exerciseCount, sets: detail.setCount, minutes: minutes)
      } catch {
        // A timeout or a failed call falls back; a real cancellation does not.
        if !(error is CountsTimedOut), Self.isCancellation(error) { throw CancellationError() }
        return Say.workoutDone(minutes: minutes)
      }
    }
  }

  /// Credentials, then GET /sessions/current: "no workout" when its session is null, else `body`.
  private func withWorkout(_ body: (Credentials, LiveState) async throws -> String) async throws -> String {
    guard let credentials = credentials() else { return Say.notConnected }
    do {
      let current = try await core.current(credentials)
      guard current.session != nil else { return Say.noWorkout }
      return try await body(credentials, current)
    } catch {
      return try Self.spoken(error)
    }
  }

  private struct CountsTimedOut: Error {}

  /// GET /sessions/{id}, raced against `countsTimeout`. Throws `CountsTimedOut` if the sleep wins.
  private func counts(_ credentials: Credentials, id: String) async throws -> SessionDetail {
    let core = core, timeout = countsTimeout
    return try await withThrowingTaskGroup(of: SessionDetail?.self) { group in
      group.addTask { try await core.session(credentials, id) }
      group.addTask {
        try await Task.sleep(for: timeout)
        return nil
      }
      defer { group.cancelAll() }
      guard let first = try await group.next() else { throw CountsTimedOut() }
      guard let detail = first else { throw CountsTimedOut() }
      return detail
    }
  }

  /// The sentence for a failed call. A cancelled call (the Task, or the URL load) is not a failure to speak about:
  /// it is rethrown, so the intent ends quietly.
  private static func spoken(_ error: Error) throws -> String {
    if isCancellation(error) { throw CancellationError() }
    return Say.failure(error)
  }

  private static func isCancellation(_ error: Error) -> Bool {
    error is CancellationError || (error as? URLError)?.code == .cancelled
  }

  /// Whole minutes since the workout started, on core's clock.
  static func minutesIn(_ state: LiveState) -> Int? {
    Timestamp.minutes(from: state.session?.startedAt, to: state.serverTime)
  }
}
