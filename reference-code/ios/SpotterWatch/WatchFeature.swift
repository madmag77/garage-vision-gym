import ComposableArchitecture
import Foundation

/// The Watch app's decisions (spec 2026-12-03-spotter-watch-stage2-design.md): core's view, polled over plain HTTP
/// (the Watch may not open a WebSocket: spec §1, Network); the Crown's weight and the buttons; and the health workout
/// (`HealthWorkoutClient`, whichever platform implements it), which follows the server session but never depends on
/// the network. The health workout's part is in WatchFeature+Workout.swift.
///
/// The outbox and the credentials are saved synchronously, in the reducer: both stores are small and local, and the
/// app may be suspended at any moment, so what the Watch must not forget is written before the next action runs.
@Reducer
struct WatchFeature {
  @ObservableState
  struct State: Equatable {
    enum Route: Equatable {
      /// Before the first answer from core.
      case launching
      /// "Open Spotter on your iPhone to connect."
      case noCredentials
      /// Core said 401: "Reconnect on your iPhone". Polling stops until new credentials arrive.
      case reconnect
      /// No session: Start.
      case idle
      /// The three pages.
      case session
    }

    enum Workout: Equatable {
      case none
      case starting
      case running(since: Date)
      case ending
    }

    var route: Route = .launching
    var connection: Connection?
    var current: LiveState?
    /// False after a request got no answer; true again with the next answer.
    var reachable = true
    /// The scene is active (wrist raised): poll every 3 s, else every 15 s.
    var active = true
    var refreshing = false
    /// The weight the Crown dialled and Set has not sent; nil when the shown weight is the current one.
    var pendingWeight: Double?
    var workout: Workout = .none
    /// The server session the health workout belongs to; nil before it is known (Start tapped, no answer yet).
    var workoutOwner: String?
    /// The session whose health workout failed to start: catch-up skips it until the app is made active again.
    var workoutFailedFor: String?
    var healthProblem: String?
    /// A one-line answer to a tap, shown for 3 s.
    var message: String?
    var confirmingEnd = false
    var sendingEnd = false
    var outbox = Outbox()
    /// The session the Watch last saw end. An answer that still shows it open is older than that, so it counts as
    /// over (liveSession).
    var endedSession: String?
    /// The saved health workouts are being sent to core; set while that runs, so only one send runs at a time.
    var linkingHealth = false
    /// A Start the gym didn't answer is being sent again (one at a time).
    var resendingStart = false
    /// Core refused the start for good: not sent again until this Health workout ends.
    var startRefused = false
    /// The latest heart-rate reading, shown as "♥ 128"; nil before the first and once it is `HeartRates.fresh` old.
    var heartRate: HeartRate?
    /// The newest reading core has not been sent: it goes when the cool-down ends (`heartRateCooling`).
    var heartRateUnsent: HeartRate?
    /// A reading went to core less than `heartRateEvery` ago.
    var heartRateCooling = false
    /// The manual set the Watch just ended (spec 2026-12-08 §2): its number in the Crown picker until Done.
    var entry: ManualEntry?
    /// Core's clock minus the Watch's, from the latest answer: a manual set's timer runs on core's clock.
    var clockOffset: TimeInterval = 0

    /// The open session as the Watch sees it: none once the Watch has ended it (even while core, unreached, still
    /// has it open) or seen it end (even when a late answer still shows it open).
    var liveSession: SessionRef? {
      guard let session = current?.session, session.id != outbox.endSession, session.id != endedSession else {
        return nil
      }
      return session
    }

    /// A running health workout the session's End workout page can't reach: no open session (a Start while the gym
    /// was away), a 401, or no credentials. The other pages then offer to end it on the Watch (`localEndTapped`), so
    /// a running workout can always be ended. That ends and saves the health workout only (its reference is sent to
    /// core as usual); it queues no end for core, whose timeout or a voice end closes the session, and the Watch
    /// treats the owner session as over: no session pages, no new health workout for it.
    var canEndWorkoutLocally: Bool {
      guard case .running = workout else { return false }
      return route != .session
    }

    /// A Health workout started by Start or the phone that no server session has taken yet: the idle page says
    /// "Waiting for the gym…" and offers End workout only, and the Watch sends Start again with each answer that
    /// shows no session (`resendStart`).
    var waitingForGym: Bool {
      guard workoutOwner == nil, liveSession == nil else { return false }
      switch workout {
      case .starting, .running: return true
      case .none, .ending: return false
      }
    }

    /// Where the Crown turns from.
    var dialWeight: Double {
      pendingWeight ?? WatchWeights.shown(current)
        ?? WatchWeights.start(category: current?.exercise?.category ?? "barbell")
    }
  }

  enum Action: Equatable {
    case appLaunched
    case phoneLink(CredentialsUpdate)
    case scenePhaseChanged(active: Bool)
    case pollTick
    case refreshed(LiveState)
    case refreshFailed(CoreError)
    case startTapped
    case startAnswered(StartResult)
    /// A Start sent again (`resendStart`) failed.
    case startResendFailed(CoreError)
    case crownTurned(Double)
    case pendingExpired
    case setWeightTapped
    case endSetTapped
    /// A manual exercise's Start set (a dialled weight is set first).
    case startSetTapped
    /// End's answer for a manual set: core saved it with a default number, which the picker shows.
    case manualSetEnded(LiveState, setId: String)
    case entryTurned(Double)
    case entryDone
    case entrySaved
    case exerciseTapped(Exercise)
    case commandAnswered(LiveState)
    case commandFailed(CoreError)
    case messageExpired
    case endWorkoutTapped
    case endWorkoutCancelled
    case endWorkoutConfirmed
    case sessionEnded(EndResult, at: Date)
    case endDeferred(sessionId: String, at: Date)
    case deferredEndAnswered(LiveState)
    case deferredEndFailed
    case localEndTapped
    /// The phone launched the app for a workout (after a voice start): refresh at once and catch up.
    case workoutRequested
    case workoutStarted(since: Date)
    /// The reason is logged where the start failed; the Watch says the same either way (spec §6).
    case workoutStartFailed(sessionId: String?)
    case workoutSaved(sessionId: String?, workout: HealthWorkoutRef)
    case workoutSaveFailed
    case healthWorkoutStored(sessionId: String)
    case healthWorkoutRefused(sessionId: String)
    case linkHealthWorkoutsFinished
    /// A reading from the health workout (`HealthWorkoutClient.heartRates`).
    case heartRateRead(HeartRate)
    /// The shown reading is `HeartRates.fresh` old.
    case heartRateExpired
    /// `heartRateEvery` has passed since the last reading went to core.
    case heartRateCooled
  }

  @Dependency(\.credentialsClient) var credentials
  @Dependency(\.coreClient) var core
  @Dependency(\.healthWorkouts) var health
  @Dependency(\.watchLinkClient) var watchLink
  @Dependency(\.outboxClient) var outboxStore
  @Dependency(\.continuousClock) var clock
  @Dependency(\.date) var date

  enum CancelID {
    case poll, refresh, links, pending, message, command, resendStart, deferredEnd, heartRates, heartRateShown,
      heartRateCooling
  }

  static let activeInterval: Duration = .seconds(3)
  static let inactiveInterval: Duration = .seconds(15)
  static let pendingTimeout: Duration = .seconds(10)
  static let messageTime: Duration = .seconds(3)

  var body: some ReducerOf<Self> {
    Reduce { state, action in
      switch action {
      case .appLaunched:
        guard state.route == .launching, state.connection == nil else { return .none }
        state.outbox = outboxStore.load()
        let links = Effect<Action>.run { [watchLink] send in
          for await update in watchLink.updates() { await send(.phoneLink(update)) }
        }
        .cancellable(id: CancelID.links, cancelInFlight: true)
        let readings = Effect<Action>.run { [health] send in
          for await reading in health.heartRates() { await send(.heartRateRead(reading)) }
        }
        .cancellable(id: CancelID.heartRates, cancelInFlight: true)
        guard let pair = credentials.load() else {
          state.route = .noCredentials
          return .merge(links, readings)
        }
        state.connection = Connection(pair)
        return .merge(links, readings, poll(state))

      case let .phoneLink(.set(pair)):
        do {
          try credentials.save(pair)
        } catch {
          return show("Couldn't save the server on the Watch", &state)
        }
        state.connection = Connection(pair)
        if state.route != .idle, state.route != .session { state.route = .launching }
        state.refreshing = false
        return .merge(.cancel(id: CancelID.refresh), poll(state))

      case .phoneLink(.forget):
        try? credentials.clear()
        state.connection = nil
        state.current = nil
        state.route = .noCredentials
        state.refreshing = false
        state.resendingStart = false
        state.pendingWeight = nil
        state.confirmingEnd = false
        state.sendingEnd = false
        return .merge(.cancel(id: CancelID.poll), .cancel(id: CancelID.refresh), .cancel(id: CancelID.pending),
                      .cancel(id: CancelID.command), .cancel(id: CancelID.resendStart),
                      .cancel(id: CancelID.deferredEnd))

      case let .scenePhaseChanged(active):
        guard active != state.active else { return .none }
        state.active = active
        if active { state.workoutFailedFor = nil }
        return poll(state)

      case .pollTick:
        guard state.connection != nil, state.route != .reconnect, !state.refreshing else { return .none }
        state.refreshing = true
        return .run { [credentials, core] send in
          guard let pair = credentials.load() else { return await send(.refreshFailed(.unauthorized)) }
          do {
            await send(.refreshed(try await core.current(pair)))
          } catch let error as CoreError {
            await send(.refreshFailed(error))
          }
        }
        .cancellable(id: CancelID.refresh)

      case let .refreshed(view):
        state.refreshing = false
        state.reachable = true
        let shown = apply(view, &state)
        // Side by side: a health start in `shown` can wait on a permission prompt.
        return .merge(shown, linkHealthWorkouts(&state), resendStart(&state))

      case let .refreshFailed(error):
        state.refreshing = false
        switch error {
        case .unauthorized: return unauthorized(&state)
        case .unreachable: state.reachable = false
        default: break
        }
        return .none

      case .startTapped:
        guard state.connection != nil else { return .none }
        let start = command { core, pair in .startAnswered(try await core.start(pair)) }
        guard state.workout == .none else { return start }
        // Side by side: the Health workout never waits on the network (spec §Starting).
        return .merge(start, startWorkout(&state, session: nil, startedAt: nil))

      case let .startAnswered(result):
        state.reachable = true
        state.resendingStart = false
        return apply(result.state, &state)

      case let .startResendFailed(error):
        state.resendingStart = false
        switch error {
        case .unauthorized:
          return unauthorized(&state)
        case .unreachable:
          state.reachable = false
          return .none
        default:
          guard Self.refusedForGood(error) else { return .none }
          state.startRefused = true
          return show("The gym refused the start", &state)
        }

      case let .crownTurned(value):
        guard let category = state.current?.exercise?.category else { return .none }
        let step = WatchWeights.step(category: category)
        let shown = WatchWeights.shown(state.current)
        var kg = min(Weights.range.upperBound, max(Weights.range.lowerBound, (value / step).rounded() * step))
        // An unknown weight's first turn shows the bar (or 10 kg); a bodyweight exercise adds from nothing.
        if shown == nil, state.pendingWeight == nil, category != "bodyweight" {
          kg = WatchWeights.start(category: category)
        }
        if let shown, abs(kg - shown) < step / 2 {
          state.pendingWeight = nil
          return .cancel(id: CancelID.pending)
        }
        state.pendingWeight = kg
        return .run { [clock] send in
          try await clock.sleep(for: Self.pendingTimeout)
          await send(.pendingExpired)
        }
        .cancellable(id: CancelID.pending, cancelInFlight: true)

      case .pendingExpired:
        state.pendingWeight = nil
        return .none

      case .setWeightTapped:
        guard let kg = state.pendingWeight else { return .none }
        state.pendingWeight = nil
        return .merge(.cancel(id: CancelID.pending),
                      command { core, pair in .commandAnswered(try await core.setWeight(pair, kg, .watch)) })

      case .endSetTapped:
        guard let open = state.current?.openSet else { return .none }
        guard state.current?.exercise?.manual == true else {
          return command { core, pair in .commandAnswered(try await core.endSet(pair)) }
        }
        return command { core, pair in .manualSetEnded(try await core.endSet(pair), setId: open.id) }

      case .startSetTapped:
        guard state.current?.exercise?.manual == true, state.current?.openSet == nil else { return .none }
        let kg = state.pendingWeight
        state.pendingWeight = nil
        return .merge(.cancel(id: CancelID.pending), command { core, pair in
          if let kg { _ = try await core.setWeight(pair, kg, .watch) }
          return .commandAnswered(try await core.startSet(pair))
        })

      case let .manualSetEnded(view, setId):
        state.reachable = true
        let shown = apply(view, &state)
        state.entry = ManualEntry(view.sets.first { $0.id == setId }, measure: view.exercise?.measure ?? .reps)
        return shown

      case let .entryTurned(value):
        state.entry?.turn(to: value)
        return .none

      case .entryDone:
        guard let entry = state.entry else { return .none }
        state.entry = nil
        guard let change = entry.change else { return .none }
        return command { core, pair in
          _ = try await core.patchSet(pair, entry.setId, change)
          return .entrySaved
        }

      case .entrySaved:
        state.reachable = true
        // The answer is the session's detail, not the live view: refresh to show the new number now.
        return .send(.pollTick)

      case let .exerciseTapped(exercise):
        state.pendingWeight = nil
        return .merge(.cancel(id: CancelID.pending),
                      command { core, pair in .commandAnswered(try await core.selectExercise(pair, exercise)) })

      case let .commandAnswered(view):
        state.reachable = true
        return apply(view, &state)

      case let .commandFailed(error):
        switch error {
        case .unauthorized:
          return unauthorized(&state)
        case .unreachable:
          state.reachable = false
          return show("Couldn't reach the gym", &state)
        case let .conflict(detail):
          return .merge(show(detail.isEmpty ? "Not now" : detail, &state), .send(.pollTick))
        case let .unavailable(detail):
          return show(detail.isEmpty ? "The gym can't save right now" : detail, &state)
        case let .rejected(_, detail):
          return show(detail ?? "The gym refused that", &state)
        case .malformed:
          return show("The gym's answer made no sense", &state)
        }

      case .messageExpired:
        state.message = nil
        return .none

      case .endWorkoutTapped:
        guard state.liveSession != nil else { return .none }
        state.confirmingEnd = true
        return .none

      case .endWorkoutCancelled:
        state.confirmingEnd = false
        return .none

      case .endWorkoutConfirmed:
        state.confirmingEnd = false
        guard let session = state.liveSession?.id else { return .none }
        // A refresh in flight could answer from before the end and bring the session back.
        state.refreshing = false
        let at = date.now
        let ended = command(failed: { error in
          switch error {
          case .unreachable, .unavailable: .endDeferred(sessionId: session, at: at)
          default: .commandFailed(error)
          }
        }) { core, pair in
          .sessionEnded(try await core.endSession(pair, .watch), at: at)
        }
        return .merge(.cancel(id: CancelID.refresh), ended)

      case let .sessionEnded(result, at):
        state.reachable = true
        state.endedSession = result.ended.id
        return apply(result.state, &state, finishingAt: at)

      case let .endDeferred(session, at):
        state.reachable = false
        let message = show("Ended on the Watch. The gym is told when it's back.", &state)
        return .merge(message, endLocally(&state, deferring: session, at: at))

      case let .deferredEndAnswered(view):
        state.sendingEnd = false
        state.outbox.endSession = nil
        outboxStore.save(state.outbox)
        return apply(view, &state)

      case .deferredEndFailed:
        state.sendingEnd = false
        return .none

      case .localEndTapped:
        // Ends and saves the health workout only, the same on every page: no end is queued for core (its timeout or
        // a voice end closes the session). The owner session is over for the Watch from now on.
        guard state.canEndWorkoutLocally else { return .none }
        if let owner = state.workoutOwner { state.endedSession = owner }
        state.resendingStart = false
        return .merge(.cancel(id: CancelID.resendStart), endLocally(&state, deferring: nil, at: date.now))

      case .workoutRequested:
        // Launched in the background, the app may be suspended before core answers: the workout starts at once, and
        // the refresh, sent alongside (the start can wait on a permission prompt), names its session.
        state.workoutFailedFor = nil
        guard state.workout == .none else { return .send(.pollTick) }
        return .merge(startWorkout(&state, session: nil, startedAt: nil), .send(.pollTick))

      case let .workoutStarted(since):
        state.workout = .running(since: since)
        state.healthProblem = nil
        // Its session ended while it was starting (End confirmed offline during the first permission prompt, say):
        // it ends at once, as it would have had it been running.
        if let owner = state.workoutOwner, owner == state.endedSession || owner == state.outbox.endSession {
          return finishWorkout(&state, at: date.now)
        }
        return .none

      case let .workoutStartFailed(session):
        state.workout = .none
        state.startRefused = false
        state.workoutFailedFor = session ?? state.liveSession?.id
        state.workoutOwner = nil
        state.healthProblem = "Health access is off: the workout won't be saved"
        return .none

      case let .workoutSaved(session, workout):
        state.workout = .none
        state.startRefused = false
        state.workoutOwner = nil
        guard let session else { return .none }
        state.outbox.healthWorkouts[session] = workout
        outboxStore.save(state.outbox)
        return linkHealthWorkouts(&state)

      case .workoutSaveFailed:
        state.workout = .none
        state.startRefused = false
        state.workoutOwner = nil
        state.healthProblem = "The Health workout wasn't saved"
        return .none

      case let .healthWorkoutStored(session), let .healthWorkoutRefused(session):
        state.outbox.healthWorkouts[session] = nil
        outboxStore.save(state.outbox)
        return .none

      case .linkHealthWorkoutsFinished:
        state.linkingHealth = false
        return .none

      case let .heartRateRead(reading):
        return heartRateRead(reading, &state)

      case .heartRateExpired:
        state.heartRate = nil
        return .none

      case .heartRateCooled:
        state.heartRateCooling = false
        return sendHeartRate(&state)
      }
    }
  }

  /// Shows core's view; drops a pending weight when the exercise changes or the session goes; keeps the health
  /// workout in step with the session (a workout whose session is gone ends at `finishingAt`, else now). An offline
  /// end is sent once core shows the session open, and forgotten once core shows it closed.
  func apply(_ view: LiveState, _ state: inout State, finishingAt: Date? = nil) -> Effect<Action> {
    let block = state.current?.exercise?.blockId
    state.current = view
    if let server = Timestamp.date(view.serverTime) { state.clockOffset = server.timeIntervalSince(date.now) }
    var effects: [Effect<Action>] = []
    if let deferred = state.outbox.endSession {
      if view.session?.id != deferred {
        state.outbox.endSession = nil
        outboxStore.save(state.outbox)
      } else if state.reachable, !state.sendingEnd {
        state.sendingEnd = true
        effects.append(sendDeferredEnd())
      }
    }
    let live = state.liveSession
    state.route = live == nil ? .idle : .session
    if state.pendingWeight != nil, live == nil || view.exercise?.blockId != block {
      state.pendingWeight = nil
      effects.append(.cancel(id: CancelID.pending))
    }
    if live == nil {
      state.confirmingEnd = false
      state.entry = nil
    }
    effects.append(syncWorkout(live, &state, finishingAt: finishingAt))
    // Side by side: the workout's start or finish never queues behind the deferred end's POST.
    return .merge(effects)
  }

  /// A request to core with the stored credentials: its answer, or `failed(error)` (by default `commandFailed`).
  /// Never retried by itself.
  func command(id: CancelID = .command,
               failed: @escaping @Sendable (CoreError) -> Action = { .commandFailed($0) },
               _ operation: @escaping @Sendable (CoreClient, Credentials) async throws -> Action) -> Effect<Action> {
    .run { [credentials, core] send in
      guard let pair = credentials.load() else { return await send(failed(.unauthorized)) }
      do {
        await send(try await operation(core, pair))
      } catch let error as CoreError {
        await send(failed(error))
      }
    }
    .cancellable(id: id)
  }

  func show(_ text: String, _ state: inout State) -> Effect<Action> {
    state.message = text
    return .run { [clock] send in
      try await clock.sleep(for: Self.messageTime)
      await send(.messageExpired)
    }
    .cancellable(id: CancelID.message, cancelInFlight: true)
  }

  /// A 401: polling stops, and no answer still in flight may bring the session pages back.
  private func unauthorized(_ state: inout State) -> Effect<Action> {
    state.route = .reconnect
    state.refreshing = false
    state.resendingStart = false
    state.pendingWeight = nil
    state.confirmingEnd = false
    state.sendingEnd = false
    return .merge(.cancel(id: CancelID.poll), .cancel(id: CancelID.refresh), .cancel(id: CancelID.command),
                  .cancel(id: CancelID.resendStart), .cancel(id: CancelID.deferredEnd))
  }

  /// Polls at once, then every 3 s (active) or 15 s; replaces the running poll.
  private func poll(_ state: State) -> Effect<Action> {
    guard state.connection != nil, state.route != .reconnect else { return .none }
    let interval = state.active ? Self.activeInterval : Self.inactiveInterval
    return .run { [clock] send in
      await send(.pollTick)
      for await _ in clock.timer(interval: interval) { await send(.pollTick) }
    }
    .cancellable(id: CancelID.poll, cancelInFlight: true)
  }
}
