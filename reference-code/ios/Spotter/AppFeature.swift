import ComposableArchitecture
import Foundation

/// The app's decisions: which screen, the live connection, and what each button asks core.
@Reducer
struct AppFeature {
  typealias State = AppState

  enum Action: Equatable {
    /// Once per process, when the window first appears.
    case appLaunched
    /// Back in the foreground: reconnect now rather than at the end of a backoff.
    case sceneBecameActive
    /// Out of the foreground: the app has no background mode and will be suspended, so close the live connection.
    case sceneEnteredBackground
    case credentialsLoaded(Connection?)
    case liveEvent(LiveEvent)
    case lastSessionLoaded(LastSessionInfo?)
    case startTapped
    case endSetTapped
    /// A manual exercise's Start set: the sheet opens and the set starts.
    case startSetTapped
    /// End's answer for a manual set: the sheet shows the number core saved.
    case manualSetEnded(LiveState, setId: String)
    /// The sheet's − / + on that number, by its step.
    case entryStepped(Double)
    case entryDone
    case entrySaved
    case manualSheetDismissed
    /// One of `weightSteps`.
    case weightStepTapped(Double)
    case changeExerciseTapped
    case exercisePickerDismissed
    case exerciseChosen(Exercise)
    case endWorkoutTapped
    case endWorkoutCancelled
    case endWorkoutConfirmed
    case settingsTapped
    case commandSucceeded(LiveState)
    /// The answer to ending the workout: shown, then the last session is reloaded.
    case endWorkoutSucceeded(LiveState)
    /// The answer to a weight request for this target.
    case weightAnswered(LiveState, target: Double)
    case weightFailed(String)
    /// Core refused the token on a button's request.
    case commandUnauthorized
    case commandFailed(String)
    case failureExpired
    case setup(SetupFeature.Action)
    case history(HistoryFeature.Action)
    case tabChosen(AppState.Tab)
    case progress(ProgressFeature.Action)
  }

  static let weightStep = 2.5
  /// The ± buttons, as the dashboard's WeightControl.
  static let weightSteps: [Double] = [-weightStep, -1, 1, weightStep]
  static let failureShownFor: Duration = .seconds(6)

  @Dependency(\.credentialsClient) var credentials
  @Dependency(\.coreClient) var core
  @Dependency(\.liveClient) var liveClient
  @Dependency(\.continuousClock) var clock
  @Dependency(\.date) var date

  enum CancelID { case live, failure, weight, request, lastSession }

  var body: some ReducerOf<Self> {
    Scope(state: \.history, action: \.history) {
      HistoryFeature()
    }
    Scope(state: \.progress, action: \.progress) {
      ProgressFeature()
    }
    Reduce { state, action in
      switch action {
      case .appLaunched:
        // Once per process: a second window appearing must not reload the credentials or restart anything.
        guard state.route == .launching else { return .none }
        return .run { send in
          await send(.credentialsLoaded(credentials.load().map(Connection.init)))
        }

      case let .credentialsLoaded(connection):
        guard let connection else {
          state.route = .setup
          state.setup = SetupFeature.State()
          return .none
        }
        state.connection = connection
        state.route = .session
        return connect(&state)

      case .sceneBecameActive:
        // Reconnect only after a real trip to the background: after a suspension the socket may be dead and showing
        // stale data. `cancelInFlight` replaces a running connection.
        guard state.wasBackgrounded else { return .none }
        state.wasBackgrounded = false
        // A connection that is still being made is not replaced by the same thing again.
        guard state.route == .session, state.connection != nil, state.link != .connecting else { return .none }
        return connect(&state)

      case .sceneEnteredBackground:
        // The last snapshot stays, but nothing may claim it is live.
        state.wasBackgrounded = true
        state.link = .offline
        return .cancel(id: CancelID.live)

      case let .liveEvent(.state(snapshot)):
        let workoutEnded = state.live?.session != nil && snapshot.session == nil
        state.live = snapshot
        state.link = .live
        if let serverTime = Timestamp.date(snapshot.serverTime) {
          state.clockOffset = serverTime.timeIntervalSince(date.now)
        }
        // The Start set sheet follows the exercise: another one (or the workout's end) closes it.
        if state.manualSheet == .set, snapshot.exercise?.manual != true { state.manualSheet = nil }
        return workoutEnded ? loadLastSession() : .none

      case .liveEvent(.disconnected):
        state.link = .reconnecting
        return .none

      case .liveEvent(.unauthorized):
        return wrongToken(&state)

      case .commandUnauthorized:
        return wrongToken(&state)

      case let .lastSessionLoaded(info):
        state.lastSession = info
        return .none

      case .startTapped:
        return command { [core] credentials in try await core.start(credentials).state }

      case .endSetTapped:
        guard let live = state.live, live.exercise?.manual == true, let open = live.openSet else {
          return command { [core] credentials in try await core.endSet(credentials) }
        }
        return request { [core] credentials in .manualSetEnded(try await core.endSet(credentials), setId: open.id) }

      case .startSetTapped:
        state.manualSheet = .set
        return command { [core] credentials in try await core.startSet(credentials) }

      case let .manualSetEnded(snapshot, setId):
        state.failure = nil
        apply(snapshot, to: &state)
        // End's own answer has the set closed with core's default number.
        state.manualSheet = ManualEntry(snapshot.sets.first { $0.id == setId },
                                        measure: snapshot.exercise?.measure ?? .reps).map(ManualSheet.entry)
        return .cancel(id: CancelID.failure)

      case let .entryStepped(delta):
        guard case var .entry(entry) = state.manualSheet else { return .none }
        entry.turn(to: entry.value + delta)
        state.manualSheet = .entry(entry)
        return .none

      case .entryDone:
        guard case let .entry(entry) = state.manualSheet else { return .none }
        state.manualSheet = nil
        guard let change = entry.change else { return .none }
        return request { [core] credentials in
          _ = try await core.patchSet(credentials, entry.setId, change)
          return .entrySaved
        }

      case .entrySaved:
        // The live connection brings the corrected set.
        state.failure = nil
        return .cancel(id: CancelID.failure)

      case .manualSheetDismissed:
        state.manualSheet = nil
        return .none

      case let .weightStepTapped(delta):
        guard let live = state.live, let exercise = live.exercise else { return .none }
        // Taps faster than core answers each step from the last weight asked for, as the dashboard's WeightControl.
        let from = state.pendingWeightKg ?? live.openSet?.weightKg ?? live.next?.weightKg
        let kg = Weights.step(from, by: delta, category: exercise.category)
        state.pendingWeightKg = kg
        // One request at a time: the answer sends the latest target if it moved on meanwhile.
        guard state.sendingWeightKg == nil else { return .none }
        state.sendingWeightKg = kg
        return sendWeight(kg)

      case let .weightAnswered(snapshot, target):
        state.failure = nil
        state.sendingWeightKg = nil
        apply(snapshot, to: &state)
        guard let latest = state.pendingWeightKg, latest != target else {
          state.pendingWeightKg = nil
          return .cancel(id: CancelID.failure)
        }
        state.sendingWeightKg = latest
        return .merge(.cancel(id: CancelID.failure), sendWeight(latest))

      case let .weightFailed(message):
        state.pendingWeightKg = nil
        state.sendingWeightKg = nil
        return fail(&state, message)

      case .changeExerciseTapped:
        state.choosingExercise = true
        return .none

      case .exercisePickerDismissed:
        state.choosingExercise = false
        return .none

      case let .exerciseChosen(exercise):
        state.choosingExercise = false
        return command { [core] credentials in try await core.selectExercise(credentials, exercise) }

      case .endWorkoutTapped:
        state.confirmingEnd = true
        return .none

      case .endWorkoutCancelled:
        state.confirmingEnd = false
        return .none

      case .endWorkoutConfirmed:
        state.confirmingEnd = false
        return .run { [core, credentials] send in
          guard let pair = credentials.load() else {
            await send(.commandFailed(Say.notConnected))
            return
          }
          do {
            let result = try await core.endSession(pair, .app)
            await send(.endWorkoutSucceeded(result.state))
          } catch CoreError.unauthorized {
            await send(.commandUnauthorized)
          } catch is CancellationError {
          } catch {
            await send(.commandFailed(Say.failure(error)))
          }
        }
        .cancellable(id: CancelID.request)

      case let .endWorkoutSucceeded(snapshot):
        state.failure = nil
        apply(snapshot, to: &state)
        return .merge(.cancel(id: CancelID.failure), loadLastSession())

      case .settingsTapped:
        state.setup = SetupFeature.State(existing: state.connection)
        state.route = .setup
        return .none

      case let .commandSucceeded(snapshot):
        state.failure = nil
        apply(snapshot, to: &state)
        return .cancel(id: CancelID.failure)

      case let .commandFailed(message):
        return fail(&state, message)

      case .failureExpired:
        state.failure = nil
        return .none

      case let .setup(.delegate(.saved(connection))):
        var fresh = AppState()
        fresh.connection = connection
        fresh.route = .session
        state = fresh
        return .merge(.cancel(id: CancelID.weight), .cancel(id: CancelID.request), connect(&state))

      case .setup(.delegate(.disconnected)):
        var fresh = AppState()
        fresh.route = .setup
        fresh.setup = SetupFeature.State()
        state = fresh
        return .merge(
          .cancel(id: CancelID.live), .cancel(id: CancelID.failure), .cancel(id: CancelID.weight),
          .cancel(id: CancelID.request), .cancel(id: CancelID.lastSession))

      case .setup(.delegate(.closed)):
        state.setup = nil
        state.route = .session
        return state.link == .live ? .none : connect(&state)

      case .history(.delegate(.unauthorized)), .progress(.delegate(.unauthorized)):
        return wrongToken(&state)

      case let .tabChosen(tab):
        state.tab = tab
        return .none

      case .history, .progress:
        return .none

      case .setup:
        return .none
      }
    }
    .ifLet(\.setup, action: \.setup) {
      SetupFeature()
    }
  }

  /// (Re)starts the live connection, and reloads the last session for the idle screen.
  private func connect(_ state: inout State) -> Effect<Action> {
    state.link = .connecting
    return .merge(
      .run { [credentials, liveClient] send in
        guard let pair = credentials.load() else { return }
        for await event in liveClient.events(pair) {
          await send(.liveEvent(event))
        }
      }
      .cancellable(id: CancelID.live, cancelInFlight: true),
      loadLastSession()
    )
  }

  /// Shows an answer's snapshot, unless the live connection already showed one that is as new or newer: while the
  /// link is live, a tie goes to the live snapshot.
  private func apply(_ snapshot: LiveState, to state: inout State) {
    if state.link == .live, let shown = state.live.flatMap({ Timestamp.date($0.serverTime) }),
       let answered = Timestamp.date(snapshot.serverTime), shown >= answered {
      return
    }
    state.live = snapshot
  }

  /// Shows why a button failed for a few seconds. A second failure restarts the timer.
  private func fail(_ state: inout State, _ message: String) -> Effect<Action> {
    state.failure = message
    return .run { [clock] send in
      try await clock.sleep(for: Self.failureShownFor)
      await send(.failureExpired)
    }
    .cancellable(id: CancelID.failure, cancelInFlight: true)
  }

  /// A refused token, from the live connection or a button: stop everything and ask for a new one.
  private func wrongToken(_ state: inout State) -> Effect<Action> {
    state.link = .offline
    state.route = .setup
    state.pendingWeightKg = nil
    state.sendingWeightKg = nil
    state.history = HistoryFeature.State()
    state.progress = ProgressFeature.State()
    state.setup = SetupFeature.State(existing: state.connection, status: .failed(.wrongToken))
    return .merge(.cancel(id: CancelID.live), .cancel(id: CancelID.weight), .cancel(id: CancelID.request))
  }

  /// POST the weight. Its answer carries the target, so the next one can follow.
  private func sendWeight(_ kg: Double) -> Effect<Action> {
    .run { [core, credentials] send in
      guard let pair = credentials.load() else {
        await send(.weightFailed(Say.notConnected))
        return
      }
      do {
        await send(.weightAnswered(try await core.setWeight(pair, kg, .dashboard), target: kg))
      } catch CoreError.unauthorized {
        await send(.commandUnauthorized)
      } catch is CancellationError {
      } catch {
        await send(.weightFailed(Say.failure(error)))
      }
    }
    .cancellable(id: CancelID.weight)
  }

  /// GET /sessions?limit=1. A failure leaves what is shown.
  private func loadLastSession() -> Effect<Action> {
    .run { [core, credentials] send in
      guard let pair = credentials.load() else { return }
      do {
        let sessions = try await core.sessions(pair, 1)
        await send(.lastSessionLoaded(sessions.first.flatMap(LastSessionInfo.init)))
      } catch CoreError.unauthorized {
        // A wrong token must not depend on the live socket's close code alone.
        await send(.commandUnauthorized)
      } catch {}
    }
    .cancellable(id: CancelID.lastSession, cancelInFlight: true)
  }

  /// A button's request: the answer's snapshot, or the error sentence.
  private func command(_ call: @escaping @Sendable (Credentials) async throws -> LiveState) -> Effect<Action> {
    request { credentials in .commandSucceeded(try await call(credentials)) }
  }

  /// A request whose answer is an action: a 401 asks for a new token, any other failure is said for a few seconds.
  private func request(_ operation: @escaping @Sendable (Credentials) async throws -> Action) -> Effect<Action> {
    .run { [credentials] send in
      guard let pair = credentials.load() else {
        await send(.commandFailed(Say.notConnected))
        return
      }
      do {
        await send(try await operation(pair))
      } catch CoreError.unauthorized {
        await send(.commandUnauthorized)
      } catch is CancellationError {
      } catch {
        await send(.commandFailed(Say.failure(error)))
      }
    }
    .cancellable(id: CancelID.request)
  }
}
