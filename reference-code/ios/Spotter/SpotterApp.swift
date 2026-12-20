import ComposableArchitecture
import SwiftUI

@main
struct SpotterApp: App {
  /// Built in `init`: the reducer's dependencies are captured when it is created. A Siri run starts this process
  /// with no scene, so nothing connects until the window appears.
  @State private var store: StoreOf<AppFeature>
  private let demo: Bool
  @Environment(\.scenePhase) private var scenePhase

  init() {
    #if DEBUG
    if let demo = Demo.requested() {
      _store = State(initialValue: Demo.store(demo))
      self.demo = true
      return
    }
    #endif
    _store = State(initialValue: Store(initialState: AppState()) { AppFeature() } withDependencies: {
      $0.credentialsClient = .handingOffToWatch(.liveValue, link: { PhoneLinkSender.shared.send($0) })
    })
    demo = false
  }

  var body: some Scene {
    WindowGroup {
      RootView(store: store)
        .task {
          guard !demo else { return }
          // The Watch may have missed the last setup (no Watch app then, or a new Watch): hand the server over again.
          PhoneLinkSender.shared.send(CredentialsClient.liveValue.load())
          store.send(.appLaunched)
        }
        .onChange(of: scenePhase) { _, phase in
          guard !demo else { return }
          // No background mode: the app is suspended, so the live connection is closed on the way out
          // and always reopened on the way back.
          switch phase {
          case .active: store.send(.sceneBecameActive)
          case .background: store.send(.sceneEnteredBackground)
          default: break
          }
        }
    }
  }
}
