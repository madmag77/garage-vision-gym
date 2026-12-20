import ComposableArchitecture
import Foundation
import os

/// The health workout follows the server session (spec 2026-12-03 §3): it starts for an open session that has none
/// (catch-up), ends when its session is gone, and its saved reference is sent to core. A Start the
/// gym didn't answer is sent again with the next answer. It never waits on the network.
extension WatchFeature {
  /// A health workout started at most this long after the session began is dated from the session's start.
  static let lateStart: TimeInterval = 5 * 60

  static let log = Logger(subsystem: "spotter", category: "watch")

  /// Brings the health workout in step with `live`, the open session as the Watch sees it. A workout whose session
  /// is gone ends at `finishingAt` (when End was tapped), else now; that session then counts as over.
  func syncWorkout(_ live: SessionRef?, _ state: inout State, finishingAt: Date? = nil) -> Effect<Action> {
    switch state.workout {
    case .none:
      guard let live, live.id != state.workoutFailedFor else { return .none }
      return startWorkout(&state, session: live.id, startedAt: live.startedAt)
    case .starting:
      if state.workoutOwner == nil { state.workoutOwner = live?.id }
      return .none
    case .running:
      guard let owner = state.workoutOwner else {
        state.workoutOwner = live?.id
        return .none
      }
      guard owner != live?.id else { return .none }
      state.endedSession = owner
      return finishWorkout(&state, at: finishingAt ?? date.now)
    case .ending:
      return .none
    }
  }

  /// Starts a health workout for `session` (nil: not known yet), dated from `startedAt` when that is at most
  /// `lateStart` ago, else now.
  func startWorkout(_ state: inout State, session: String?, startedAt: String?) -> Effect<Action> {
    state.workout = .starting
    state.workoutOwner = session
    let now = date.now
    let start: Date
    if let started = startedAt.flatMap(Timestamp.date), started <= now,
       now.timeIntervalSince(started) <= Self.lateStart {
      start = started
    } else {
      start = now
    }
    return .run { [health] send in
      do {
        try await health.start(start)
        await send(.workoutStarted(since: start))
      } catch {
        Self.log.error("health workout didn't start: \(String(describing: error), privacy: .public)")
        await send(.workoutStartFailed(sessionId: session))
      }
    }
  }

  /// Sends Start again for a Health workout waiting for the gym (spec §Starting, "No answer"): one at a time, and not
  /// after core refused it for good. `POST /sessions` is idempotent, so a start already on its way does no harm.
  func resendStart(_ state: inout State) -> Effect<Action> {
    guard state.waitingForGym, !state.resendingStart, !state.startRefused else { return .none }
    state.resendingStart = true
    return command(id: .resendStart, failed: { .startResendFailed($0) }) { core, pair in
      .startAnswered(try await core.start(pair))
    }
  }

  /// Ends the running health workout at `end` and saves it, tagged with its session.
  func finishWorkout(_ state: inout State, at end: Date) -> Effect<Action> {
    state.workout = .ending
    let session = state.workoutOwner
    return .run { [health] send in
      do {
        await send(.workoutSaved(sessionId: session, workout: try await health.finish(end, session)))
      } catch {
        await send(.workoutSaveFailed)
      }
    }
  }

  /// Ends the health workout on the Watch at `at`, without core. `deferring` names a session whose end is kept in
  /// the outbox and sent once core answers with it still open (End workout while the gym is away); the local end
  /// passes nil.
  func endLocally(_ state: inout State, deferring session: String?, at: Date) -> Effect<Action> {
    if let session {
      state.outbox.endSession = session
      state.endedSession = session
      outboxStore.save(state.outbox)
    }
    if state.route == .session { state.route = .idle }
    state.confirmingEnd = false
    var effects: [Effect<Action>] = []
    if state.pendingWeight != nil {
      state.pendingWeight = nil
      effects.append(.cancel(id: CancelID.pending))
    }
    if case .running = state.workout { effects.append(finishWorkout(&state, at: at)) }
    return .merge(effects)
  }

  /// Tells core each saved health workout it has not stored, with its whole heart-rate series first (live readings can
  /// be lost: progress spec §2), unless that is already running (`linkingHealth`).
  /// Stops at the first that can't be stored now (kept for the next answer); one core refuses for good (an unknown
  /// session, another workout already, a bad body) is dropped.
  func linkHealthWorkouts(_ state: inout State) -> Effect<Action> {
    guard !state.outbox.healthWorkouts.isEmpty, !state.linkingHealth else { return .none }
    state.linkingHealth = true
    let kept = state.outbox.healthWorkouts.sorted(by: { $0.key < $1.key })
    return .run { [credentials, core, health] send in
      if let pair = credentials.load() {
        for (session, workout) in kept {
          do {
            try await Self.sendSavedHeartRates(of: workout, for: session, pair, core, health)
            try await core.linkHealthWorkout(pair, session, workout)
            await send(.healthWorkoutStored(sessionId: session))
          } catch let error as CoreError {
            guard Self.refusedForGood(error) else { break }
            await send(.healthWorkoutRefused(sessionId: session))
          } catch {
            break  // any other error: kept for the next answer, and `linkingHealth` must still be cleared
          }
        }
      }
      await send(.linkHealthWorkoutsFinished)
    }
  }

  /// The saved workout's heart-rate series to core. One that can't be read, or that core refuses for good, is given up
  /// (logged) so that the workout's reference still goes; any other failure is thrown: sent again with the next answer.
  private static func sendSavedHeartRates(of workout: HealthWorkoutRef, for session: String, _ pair: Credentials,
                                          _ core: CoreClient, _ health: HealthWorkoutClient) async throws {
    let readings: [HeartRate]
    do {
      readings = try await health.savedHeartRates(workout)
    } catch {
      log.error("saved heart rate not read: \(String(describing: error), privacy: .public)")
      return
    }
    // What core accepts: one implausible reading must not lose the rest.
    let samples = readings.filter { (30...240).contains($0.bpm) }
      .map { HeartRateSample(bpm: $0.bpm, t: $0.at.timeIntervalSince1970) }
    guard !samples.isEmpty else { return }
    do {
      try await core.sendHeartRates(pair, session, samples)
    } catch let error as CoreError where refusedForGood(error) {
      log.error("saved heart rate refused: \(String(describing: error), privacy: .public)")
    }
  }

  /// A refusal that sending again won't change: a 4xx or an answer that makes no sense. Not unreachable, 401, 503
  /// or another server error.
  static func refusedForGood(_ error: CoreError) -> Bool {
    switch error {
    case .conflict, .malformed: true
    case let .rejected(status, _): status < 500
    case .unreachable, .unauthorized, .unavailable: false
    }
  }

  /// Sends the end of a session the Watch ended while core could not be reached. It ends core's *current* session
  /// (`/sessions/current/end`); `apply` sends it only while core shows that session open, so another session opening
  /// in between is a narrow race, accepted for now.
  func sendDeferredEnd() -> Effect<Action> {
    command(id: .deferredEnd, failed: { _ in .deferredEndFailed }) { core, pair in
      .deferredEndAnswered(try await core.endSession(pair, .watch).state)
    }
  }
}
