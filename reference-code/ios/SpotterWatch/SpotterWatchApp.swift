import ComposableArchitecture
import HealthKit
import SwiftUI
import WatchKit

/// Receives the iPhone's `startWatchApp` (after a Siri start). It may arrive before the store is ready: it is held
/// until then.
final class WatchAppDelegate: NSObject, WKApplicationDelegate {
  private var onWorkout: (() -> Void)?
  private var requested = false

  func handle(_ workoutConfiguration: HKWorkoutConfiguration) {
    if let onWorkout { onWorkout() } else { requested = true }
  }

  func onWorkoutRequest(_ action: @escaping () -> Void) {
    onWorkout = action
    if requested {
      requested = false
      action()
    }
  }
}

@main
struct SpotterWatchApp: App {
  @WKApplicationDelegateAdaptor private var delegate: WatchAppDelegate
  @Environment(\.scenePhase) private var scenePhase
  @State private var store = Store(initialState: WatchFeature.State()) {
    WatchFeature()
  } withDependencies: {
    $0.coreClient = .live(timeout: CoreHTTP.timeout, via: "watch")
  }

  var body: some Scene {
    WindowGroup {
      WatchRootView(store: store)
        .task {
          delegate.onWorkoutRequest { store.send(.workoutRequested) }
          store.send(.appLaunched)
          // A background launch (the phone's workout start) starts inactive, and onChange won't fire until the phase
          // changes: without this the Watch would poll every 3 s in the background. Ignored when unchanged.
          store.send(.scenePhaseChanged(active: scenePhase == .active))
        }
        .onChange(of: scenePhase) { _, phase in
          store.send(.scenePhaseChanged(active: phase == .active))
        }
    }
  }
}
