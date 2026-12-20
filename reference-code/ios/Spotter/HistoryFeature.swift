import ComposableArchitecture
import Foundation

/// The History tab (spec 2026-12-08 §3): past workouts and the one in progress, newest first; one workout's blocks
/// and sets; and the corrections: change, delete and add sets, relabel a block. Every correction answers with the
/// edited session's detail, which replaces what is shown.
@Reducer
struct HistoryFeature {
  @ObservableState
  struct State: Equatable {
    var sessions: [SessionSummary] = []
    var loading = false
    /// The session whose detail is shown.
    var opened: String?
    var detail: SessionDetail?
    /// The set being changed or added (a sheet).
    var editor: SetEditor?
    /// A set swiped for deletion, until it is confirmed or cancelled.
    var confirmingDelete: String?
    /// "+ Add exercise": the exercise list is shown.
    var choosingExercise = false
    /// The block whose exercise name was tapped: what it can be relabelled to is shown.
    var relabeling: String?
    /// A correction is on its way.
    var saving = false
    /// Why the last load or correction didn't work, for a few seconds.
    var failure: String?
  }

  enum Action: Equatable {
    case appeared
    case sessionsLoaded([SessionSummary])
    case sessionTapped(String)
    case detailLoaded(SessionDetail)
    case detailClosed
    case refreshPulled
    case loadFailed(String)
    case failureExpired
    case setTapped(blockId: String, setId: String)
    case editorChanged(SetEditor.Values)
    case editorSaveTapped
    case editorCancelled
    case deleteSwiped(setId: String)
    case deleteConfirmed
    case deleteCancelled
    case addSetTapped(blockId: String)
    case addExerciseTapped
    case addExerciseChosen(Exercise)
    case addExerciseCancelled
    case exerciseNameTapped(blockId: String)
    case relabelChosen(Exercise)
    case relabelCancelled
    /// A correction's answer: the session's detail.
    case edited(SessionDetail)
    case editFailed(String)
    case delegate(Delegate)

    enum Delegate: Equatable {
      /// Core refused the token: the app asks for a new one.
      case unauthorized
    }
  }

  static let pageSize = 30
  static let failureShownFor: Duration = .seconds(6)

  @Dependency(\.credentialsClient) var credentials
  @Dependency(\.coreClient) var core
  @Dependency(\.continuousClock) var clock

  enum CancelID { case list, detail, edit, failure }

  var body: some ReducerOf<Self> {
    Reduce { state, action in
      switch action {
      case .appeared:
        state.loading = true
        return call(id: .list) { core, pair in .sessionsLoaded(try await core.sessions(pair, Self.pageSize)) }

      case let .sessionsLoaded(sessions):
        state.loading = false
        state.sessions = sessions
        return .none

      case let .sessionTapped(id):
        state.opened = id
        state.detail = nil
        return load(id)

      case .refreshPulled:
        guard let id = state.opened else { return .none }
        return load(id)

      case let .detailLoaded(detail):
        // A late answer for a session no longer shown changes nothing.
        guard detail.id == state.opened else { return .none }
        state.detail = detail
        return .none

      case .detailClosed:
        state.opened = nil
        state.detail = nil
        state.editor = nil
        state.confirmingDelete = nil
        state.choosingExercise = false
        state.relabeling = nil
        return .cancel(id: CancelID.detail)

      case let .loadFailed(message):
        state.loading = false
        return fail(&state, message)

      case .failureExpired:
        state.failure = nil
        return .none

      case let .setTapped(blockId, setId):
        guard let block = state.detail?.blocks.first(where: { $0.id == blockId }),
              let set = block.sets.first(where: { $0.id == setId }) else { return .none }
        state.editor = SetEditor(set: set, in: block)
        return .none

      case let .editorChanged(values):
        state.editor?.values = values
        return .none

      case .editorSaveTapped:
        guard let editor = state.editor, editor.isValid, !state.saving, let session = state.opened else {
          return .none
        }
        if let setId = editor.setId {
          guard let change = editor.change else {
            state.editor = nil
            return .none
          }
          state.saving = true
          return edit { core, pair in try await core.patchSet(pair, setId, change) }
        }
        state.saving = true
        let set = editor.newSet
        return edit { core, pair in try await core.addSet(pair, session, set) }

      case .editorCancelled:
        state.editor = nil
        return .none

      case let .deleteSwiped(setId):
        state.confirmingDelete = setId
        return .none

      case .deleteCancelled:
        state.confirmingDelete = nil
        return .none

      case .deleteConfirmed:
        guard let setId = state.confirmingDelete, !state.saving else { return .none }
        state.confirmingDelete = nil
        state.saving = true
        return edit { core, pair in try await core.deleteSet(pair, setId) }

      case let .addSetTapped(blockId):
        guard let block = state.detail?.blocks.first(where: { $0.id == blockId }),
              let exercise = Exercise(rawValue: block.exerciseSlug) else { return .none }
        state.editor = SetEditor(adding: exercise, after: block.sets.last)
        return .none

      case .addExerciseTapped:
        state.choosingExercise = true
        return .none

      case .addExerciseCancelled:
        state.choosingExercise = false
        return .none

      case let .addExerciseChosen(exercise):
        state.choosingExercise = false
        // Core adds it to the session's last block of that exercise: start from that block's last set.
        let last = state.detail?.blocks.last(where: { $0.exerciseSlug == exercise.rawValue })?.sets.last
        state.editor = SetEditor(adding: exercise, after: last)
        return .none

      case let .exerciseNameTapped(blockId):
        state.relabeling = blockId
        return .none

      case .relabelCancelled:
        state.relabeling = nil
        return .none

      case let .relabelChosen(exercise):
        guard let blockId = state.relabeling, !state.saving else { return .none }
        state.relabeling = nil
        state.saving = true
        return edit { core, pair in try await core.relabelBlock(pair, blockId, exercise) }

      case let .edited(detail):
        state.saving = false
        state.editor = nil
        if detail.id == state.opened { state.detail = detail }
        return .none

      case let .editFailed(message):
        // The editor stays open, so the values can be fixed and saved again.
        state.saving = false
        return fail(&state, message)

      case .delegate:
        return .none
      }
    }
  }

  private func load(_ id: String) -> Effect<Action> {
    call(id: .detail) { core, pair in .detailLoaded(try await core.session(pair, id)) }
  }

  /// A correction: its answer is the edited session's detail.
  private func edit(_ operation: @escaping @Sendable (CoreClient, Credentials) async throws -> SessionDetail)
    -> Effect<Action> {
    call(id: .edit, failed: { .editFailed($0) }) { core, pair in .edited(try await operation(core, pair)) }
  }

  /// A request with the stored credentials: its answer, a 401 for the app, or the failure's sentence.
  func call(id: CancelID, failed: @escaping @Sendable (String) -> Action = { .loadFailed($0) },
            _ operation: @escaping @Sendable (CoreClient, Credentials) async throws -> Action) -> Effect<Action> {
    .run { [credentials, core] send in
      guard let pair = credentials.load() else { return await send(failed(Say.notConnected)) }
      do {
        await send(try await operation(core, pair))
      } catch CoreError.unauthorized {
        await send(.delegate(.unauthorized))
      } catch is CancellationError {
      } catch {
        await send(failed(Self.sentence(error)))
      }
    }
    .cancellable(id: id, cancelInFlight: true)
  }

  /// What a failure says. Core's 409 for a correction is always the set in progress (backend API contract).
  static func sentence(_ error: Error) -> String {
    if case .conflict = error as? CoreError { return "Finish the set first." }
    return Say.failure(error)
  }

  func fail(_ state: inout State, _ message: String) -> Effect<Action> {
    state.failure = message
    return .run { [clock] send in
      try await clock.sleep(for: Self.failureShownFor)
      await send(.failureExpired)
    }
    .cancellable(id: CancelID.failure, cancelInFlight: true)
  }
}
