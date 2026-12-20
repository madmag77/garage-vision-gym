#if DEBUG
import ComposableArchitecture
import Foundation

/// The screens with sample data and no server, for checking the look against the mockups in the simulator:
///
///     xcrun simctl launch booted <bundle id> -demo setup|idle|set|resting|coaching|reconnecting|progress|exercises|exercise|muscles
///
/// Debug builds only. The buttons do nothing useful (there are no credentials).
enum Demo: String {
  case setup, idle, set, resting, coaching, reconnecting, progress, exercises, exercise, muscles

  /// `-demo <name>` on the command line (launch arguments land in UserDefaults).
  static func requested() -> Demo? {
    UserDefaults.standard.string(forKey: "demo").flatMap(Demo.init(rawValue:))
  }

  static func store(_ demo: Demo) -> StoreOf<AppFeature> {
    var state = AppState()
    state.connection = Connection(server: URL(string: "http://gym-box.local:8090")!, tokenLast4: "cdef")
    state.link = .live
    state.route = .session
    // Pin the samples' server time to "now", so the timers start where the mockups show them.
    state.clockOffset = Timestamp.date(Samples.serverTime)!.timeIntervalSinceNow
    switch demo {
    case .setup:
      state.route = .setup
      state.setup = SetupFeature.State()
    case .idle:
      state.live = Samples.idle()
      state.lastSession = LastSessionInfo(startedAt: Date().addingTimeInterval(-86_400), minutes: 48)
    case .set:
      state.live = Samples.setInProgress()
    case .resting:
      state.live = Samples.resting()
    case .coaching:
      state.live = Samples.restingRow()
    case .reconnecting:
      state.live = Samples.setInProgress()
      state.link = .reconnecting
    case .progress, .exercises, .exercise, .muscles:
      state.live = Samples.idle()
      state.tab = .progress
      state.progress.part = demo == .progress ? .calendar : demo == .muscles ? .muscles : .exercises
      if demo == .exercise { state.progress.opened = Samples.progressExercises()[0] }
      state.progress.progress = demo == .exercise ? Samples.benchProgress() : nil
    }
    // The demo never touches the real Keychain or the network, whatever a button does.
    return Store(initialState: state) { AppFeature() } withDependencies: {
      $0.credentialsClient = CredentialsClient(
        load: { [.progress, .exercises, .exercise, .muscles].contains(demo)
          ? Credentials(server: URL(string: "http://gym-box.local:8090")!, token: "demo") : nil }, save: { _ in }, clear: {})
      $0.coreClient = CoreClient(
        health: { _ in throw CoreError.unreachable },
        current: { _ in throw CoreError.unreachable },
        start: { _ in throw CoreError.unreachable },
        selectExercise: { _, _ in throw CoreError.unreachable },
        setWeight: { _, _, _ in throw CoreError.unreachable },
        endSet: { _ in throw CoreError.unreachable },
        endSession: { _, _ in throw CoreError.unreachable },
        sessions: { _, _ in throw CoreError.unreachable },
        session: { _, _ in throw CoreError.unreachable },
        linkHealthWorkout: { _, _, _ in throw CoreError.unreachable },
        startSet: { _ in throw CoreError.unreachable },
        patchSet: { _, _, _ in throw CoreError.unreachable },
        deleteSet: { _, _ in throw CoreError.unreachable },
        addSet: { _, _, _ in throw CoreError.unreachable },
        relabelBlock: { _, _, _ in throw CoreError.unreachable },
        sendHeartRate: { _, _, _ in throw CoreError.unreachable },
        sendHeartRates: { _, _, _ in throw CoreError.unreachable },
        trainingDays: { _ in Samples.trainingDays() },
        muscleSets: { _ in Samples.muscleSets() },
        progressExercises: { _ in Samples.progressExercises() },
        exerciseProgress: { _, _ in Samples.benchProgress() })
      $0.liveClient = LiveClient(events: { _ in AsyncStream { _ in } })
    }
  }
}
#endif
