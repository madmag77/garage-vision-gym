import ComposableArchitecture
import SwiftUI

/// Setup or session, by `AppState.route`.
struct RootView: View {
  let store: StoreOf<AppFeature>

  var body: some View {
    ZStack {
      Theme.bg.ignoresSafeArea()
      switch store.route {
      case .launching:
        EmptyView()
      case .setup:
        if let setup = store.scope(state: \.setup, action: \.setup) {
          SetupView(store: setup)
        }
      case .session:
        TabView(selection: Binding(get: { store.tab }, set: { store.send(.tabChosen($0)) })) {
          Tab("Workout", systemImage: "figure.strengthtraining.traditional", value: AppState.Tab.workout) {
            SessionView(store: store)
          }
          Tab("History", systemImage: "clock.arrow.circlepath", value: AppState.Tab.history) {
            HistoryView(store: store.scope(state: \.history, action: \.history))
          }
          Tab("Progress", systemImage: "chart.line.uptrend.xyaxis", value: AppState.Tab.progress) {
            ProgressTabView(store: store.scope(state: \.progress, action: \.progress))
          }
        }
        .tint(Theme.accent)
      }
    }
    .preferredColorScheme(.dark)
  }
}
