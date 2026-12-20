import ComposableArchitecture
import Foundation

/// The Progress tab (spec 2026-12-18 §1): the calendar of the days trained, whose days open their workout, and the
/// exercises, each with its records and a chart, and the sets each muscle got in a week (spec 2026-12-20). Everything is loaded again whenever it appears, so it follows
/// corrections and new workouts.
@Reducer
struct ProgressFeature {
  enum Part: Equatable, CaseIterable {
    case calendar, exercises, muscles
  }

  /// The chart's span, back from now.
  enum Span: Equatable, CaseIterable {
    case quarter, year, all
  }

  @ObservableState
  struct State: Equatable {
    var part: Part = .calendar
    /// nil until the first answer.
    var days: [TrainingDay]?
    var exercises: [ProgressExercise]?
    var muscles: MuscleSets?
    /// The week whose sets are shown: 0 this one, 1 the one before.
    var weeksBack = 0
    /// The muscle whose exercises are listed.
    var openMuscle: String?
    /// The exercise whose progress is shown.
    var opened: ProgressExercise?
    var progress: ExerciseProgress?
    /// What the chart shows; nil: the exercise's first metric.
    var metric: ProgressMetric?
    var span: Span = .year
    /// A day with several workouts was tapped: which one is asked.
    var choosingDay: [TrainingDay] = []
    /// The workout a day opened: History's detail, with its corrections.
    var workout = HistoryFeature.State()
    /// Why the last load didn't work, for a few seconds.
    var failure: String?

    /// The metric on the chart: the chosen one if the exercise has it, else its first.
    var shownMetric: ProgressMetric? {
      guard let progress else { return nil }
      if let metric, progress.metrics.contains(metric) { return metric }
      return progress.metrics.first
    }
  }

  enum Action: Equatable {
    case appeared
    case partChosen(Part)
    case daysLoaded([TrainingDay])
    case exercisesLoaded([ProgressExercise])
    case musclesLoaded(MuscleSets)
    case weekChosen(Int)
    case muscleTapped(String)
    case dayTapped([TrainingDay])
    case dayChoiceCancelled
    case workoutChosen(String)
    case workout(HistoryFeature.Action)
    case exerciseTapped(ProgressExercise)
    case exerciseClosed
    case exerciseAppeared
    case progressLoaded(ExerciseProgress)
    case metricTapped(ProgressMetric)
    case spanChosen(Span)
    case loadFailed(String)
    case failureExpired
    case delegate(Delegate)

    enum Delegate: Equatable {
      /// Core refused the token: the app asks for a new one.
      case unauthorized
    }
  }

  @Dependency(\.credentialsClient) var credentials
  @Dependency(\.coreClient) var core
  @Dependency(\.continuousClock) var clock

  enum CancelID { case days, exercises, muscles, progress, failure }

  var body: some ReducerOf<Self> {
    Scope(state: \.workout, action: \.workout) {
      HistoryFeature()
    }
    Reduce { state, action in
      switch action {
      case .appeared:
        return load(state.part)

      case let .partChosen(part):
        state.part = part
        return load(part)

      case let .daysLoaded(days):
        state.days = days
        return .none

      case let .exercisesLoaded(exercises):
        state.exercises = exercises
        return .none

      case let .musclesLoaded(muscles):
        state.muscles = muscles
        return .none

      case let .weekChosen(back):
        state.weeksBack = max(0, back)
        return .none

      case let .muscleTapped(muscle):
        state.openMuscle = state.openMuscle == muscle ? nil : muscle
        return .none

      case let .dayTapped(workouts):
        guard let first = workouts.first else { return .none }
        if workouts.count == 1 { return .send(.workout(.sessionTapped(first.sessionId))) }
        state.choosingDay = workouts
        return .none

      case .dayChoiceCancelled:
        state.choosingDay = []
        return .none

      case let .workoutChosen(id):
        state.choosingDay = []
        return .send(.workout(.sessionTapped(id)))

      case .workout(.delegate(.unauthorized)):
        return .send(.delegate(.unauthorized))

      case .workout(.detailClosed):
        return load(.calendar)  // its last set may have been deleted

      case .workout:
        return .none

      case let .exerciseTapped(exercise):
        state.opened = exercise
        state.progress = nil
        state.metric = nil
        return .none  // its screen loads it (exerciseAppeared)

      case .exerciseAppeared:
        guard let slug = state.opened?.slug else { return .none }
        return call(id: .progress) { core, pair in .progressLoaded(try await core.exerciseProgress(pair, slug)) }

      case .exerciseClosed:
        state.opened = nil
        state.progress = nil
        return .cancel(id: CancelID.progress)

      case let .progressLoaded(progress):
        // A late answer for an exercise no longer shown changes nothing.
        guard progress.slug == state.opened?.slug else { return .none }
        state.progress = progress
        return .none

      case let .metricTapped(metric):
        state.metric = metric
        return .none

      case let .spanChosen(span):
        state.span = span
        return .none

      case let .loadFailed(message):
        state.failure = message
        return .run { [clock] send in
          try await clock.sleep(for: HistoryFeature.failureShownFor)
          await send(.failureExpired)
        }
        .cancellable(id: CancelID.failure, cancelInFlight: true)

      case .failureExpired:
        state.failure = nil
        return .none

      case .delegate:
        return .none
      }
    }
  }

  private func load(_ part: Part) -> Effect<Action> {
    switch part {
    case .calendar: call(id: .days) { core, pair in .daysLoaded(try await core.trainingDays(pair)) }
    case .exercises: call(id: .exercises) { core, pair in .exercisesLoaded(try await core.progressExercises(pair)) }
    case .muscles: call(id: .muscles) { core, pair in .musclesLoaded(try await core.muscleSets(pair)) }
    }
  }

  /// A request with the stored credentials: its answer, a 401 for the app, or the failure's sentence.
  private func call(id: CancelID, _ operation: @escaping @Sendable (CoreClient, Credentials) async throws -> Action)
    -> Effect<Action> {
    .run { [credentials, core] send in
      guard let pair = credentials.load() else { return await send(.loadFailed(Say.notConnected)) }
      do {
        await send(try await operation(core, pair))
      } catch CoreError.unauthorized {
        await send(.delegate(.unauthorized))
      } catch is CancellationError {
      } catch {
        await send(.loadFailed(Say.failure(error)))
      }
    }
    .cancellable(id: id, cancelInFlight: true)
  }
}
