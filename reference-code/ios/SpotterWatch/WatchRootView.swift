import ComposableArchitecture
import SwiftUI

struct WatchRootView: View {
  let store: StoreOf<WatchFeature>

  var body: some View {
    Group {
      switch store.route {
      case .launching:
        VStack(spacing: 8) {
          ProgressView()
          Text("Connecting…").font(.system(size: 15)).foregroundStyle(Color.watchSecondary)
          LocalEnd(store: store)
        }
      case .noCredentials:
        VStack(spacing: 4) {
          Text("Open Spotter on your iPhone to connect.")
            .font(.system(size: 17, weight: .semibold))
            .multilineTextAlignment(.center)
          LocalEnd(store: store)
        }
        .padding(.horizontal, 12)
      case .reconnect:
        VStack(spacing: 4) {
          Text("Reconnect on your iPhone")
            .font(.system(size: 17, weight: .semibold))
            .multilineTextAlignment(.center)
          LocalEnd(store: store)
        }
        .padding(.horizontal, 12)
      case .idle:
        IdlePage(store: store)
      case .session:
        SessionPages(store: store)
      }
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity)
    .overlay(alignment: .top) { NoServerMark(store: store) }
    .overlay(alignment: .bottom) { MessageBanner(store: store) }
  }
}

/// A Health workout the Watch can't end through core (no session owns it, its session is over, Connecting…,
/// Reconnect, no credentials): ended here, core told later (`WatchFeature.State.canEndWorkoutLocally`; the Task 9
/// review). Every screen but the session pages shows it, so a running workout can always be ended.
struct LocalEnd: View {
  let store: StoreOf<WatchFeature>

  var body: some View {
    if store.canEndWorkoutLocally {
      VStack(spacing: 6) {
        Text("Your workout is still running")
          .font(.system(size: 13))
          .foregroundStyle(Color.watchSecondary)
          .multilineTextAlignment(.center)
        Button("End workout") { store.send(.localEndTapped) }
          .buttonStyle(PillButtonStyle())
      }
      .padding(.top, 4)
    }
  }
}

/// "No server" while the last request got no answer.
struct NoServerMark: View {
  let store: StoreOf<WatchFeature>

  var body: some View {
    if !store.reachable, store.connection != nil {
      Text("No server").font(.system(size: 12, weight: .semibold)).foregroundStyle(Color.watchWarning)
    }
  }
}

/// A tap's one-line answer, for 3 s.
struct MessageBanner: View {
  let store: StoreOf<WatchFeature>

  var body: some View {
    if let message = store.message {
      Text(message)
        .font(.system(size: 13))
        .multilineTextAlignment(.center)
        .padding(.vertical, 7)
        .padding(.horizontal, 8)
        .frame(maxWidth: .infinity)
        .background(Color.watchBanner, in: RoundedRectangle(cornerRadius: 10))
        .padding(.horizontal, 10)
    }
  }
}

struct IdlePage: View {
  let store: StoreOf<WatchFeature>

  var body: some View {
    VStack(spacing: 4) {
      if store.waitingForGym {
        // Start got no answer: the Watch sends it again by itself (Task 11b), so the only choice left is to end.
        Text("Workout running").font(.system(size: 17, weight: .bold))
        if case let .running(since) = store.workout {
          Text(since, style: .timer)
            .font(.system(size: 34, weight: .semibold, design: .rounded))
            .monospacedDigit()
            .foregroundStyle(Color.accentColor)
        }
        Text("Waiting for the gym…")
          .font(.system(size: 13))
          .foregroundStyle(Color.watchSecondary)
          .padding(.bottom, 6)
        if store.canEndWorkoutLocally {
          Button("End workout") { store.send(.localEndTapped) }
            .buttonStyle(PillButtonStyle())
        }
      } else if store.canEndWorkoutLocally {
        // Its session is over but the workout hasn't finished yet: ending it comes before a new Start.
        LocalEnd(store: store)
      } else {
        Button("Start") { store.send(.startTapped) }
          .buttonStyle(PillButtonStyle(kind: .accent, big: true))
      }
      if let problem = store.healthProblem {
        Text(problem)
          .font(.system(size: 12))
          .foregroundStyle(Color.watchSecondary)
          .multilineTextAlignment(.center)
      }
      VersionMark()
    }
    .padding(.horizontal, 12)
  }
}

/// The mockups' buttons (2026-12-04): a capsule, 40 pt high (56 big), filled grey, the accent at 24 % with accent
/// text, or red at 24 % with red text.
struct PillButtonStyle: ButtonStyle {
  enum Kind { case plain, accent, danger }

  var kind: Kind = .plain
  var big = false

  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .font(.system(size: big ? 20 : 16, weight: .bold))
      .foregroundStyle(foreground)
      .frame(maxWidth: .infinity, minHeight: big ? 56 : 40)
      .background(background, in: Capsule())
      .contentShape(Capsule())
      .opacity(configuration.isPressed ? 0.6 : 1)
  }

  private var foreground: Color {
    switch kind {
    case .plain: .white
    case .accent: .accentColor
    case .danger: Color(red: 1, green: 0x69 / 255, blue: 0x61 / 255)
    }
  }

  private var background: Color {
    switch kind {
    case .plain: Color(red: 0x26 / 255, green: 0x26 / 255, blue: 0x28 / 255)
    case .accent: Color.accentColor.opacity(0.24)
    case .danger: Color(red: 1, green: 69 / 255, blue: 58 / 255).opacity(0.24)
    }
  }
}

extension Color {
  /// The mockups' secondary text.
  static let watchSecondary = Color(red: 0x9A / 255, green: 0xA3 / 255, blue: 0xB0 / 255)
  /// "No server".
  static let watchWarning = Color(red: 1, green: 0xB0 / 255, blue: 0x20 / 255)
  /// The message banner's background.
  static let watchBanner = Color(red: 58 / 255, green: 58 / 255, blue: 60 / 255).opacity(0.92)
}
