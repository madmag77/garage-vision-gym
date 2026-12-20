import ComposableArchitecture
import SwiftUI

/// The main screen (mockups: Idle, Main = set in progress, Resting). Driven by the live snapshot; the timers tick
/// every second on core's clock.
struct SessionView: View {
  let store: StoreOf<AppFeature>

  var body: some View {
    TimelineView(.periodic(from: .now, by: 1)) { context in
      let serverNow = context.date.addingTimeInterval(store.clockOffset)
      VStack(spacing: 0) {
        if store.link == .reconnecting {
          Text("Reconnecting…")
            .scaledFont(14, .semibold)
            .foregroundStyle(Theme.warnText)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 8)
            .background(Theme.warnPanel)
        }
        if let live = store.live, live.session != nil {
          WorkoutContent(store: store, live: live, serverNow: serverNow)
        } else {
          // Until the first snapshot is known, no Start button: a workout may already be running.
          IdleContent(store: store, loaded: store.live != nil)
        }
      }
    }
    .confirmationDialog(
      "Change exercise",
      isPresented: Binding(get: { store.choosingExercise },
                           set: { if !$0 { store.send(.exercisePickerDismissed) } }),
      titleVisibility: .visible
    ) {
      ForEach(Exercise.allCases, id: \.self) { exercise in
        Button(exercise.pickerName) { store.send(.exerciseChosen(exercise)) }
      }
    }
    .confirmationDialog(
      "End the workout?",
      isPresented: Binding(get: { store.confirmingEnd },
                           set: { if !$0 { store.send(.endWorkoutCancelled) } }),
      titleVisibility: .visible
    ) {
      Button("End workout", role: .destructive) { store.send(.endWorkoutConfirmed) }
      Button("Keep going", role: .cancel) { store.send(.endWorkoutCancelled) }
    }
    .sheet(isPresented: Binding(get: { store.manualSheet != nil },
                                set: { if !$0 { store.send(.manualSheetDismissed) } })) {
      ManualSetSheet(store: store)
    }
  }
}

/// No workout running: the big Start button and the last workout. Before the first snapshot only the header and the
/// connection line show.
private struct IdleContent: View {
  let store: StoreOf<AppFeature>
  let loaded: Bool
  @ScaledMetric(relativeTo: .title) private var circle: CGFloat = 240

  var body: some View {
    GeometryReader { proxy in
      ScrollView {
        VStack(alignment: .leading, spacing: 18) {
          HStack {
            Text("Spotter").scaledFont(28, .heavy, relativeTo: .largeTitle).foregroundStyle(Theme.text)
            Spacer()
            GearButton { store.send(.settingsTapped) }
          }
          HStack(spacing: 8) {
            if store.link == .connecting && !loaded {
              ProgressView().tint(Theme.dim)
            } else {
              Circle().fill(store.link == .live ? Theme.accent : Theme.dim).frame(width: 10, height: 10)
            }
            Text(linkText).scaledFont(15).foregroundStyle(Theme.dim)
          }
          if let failure = store.failure { FailureText(text: failure) }
          Spacer(minLength: 12)
          if loaded { start }
          Spacer(minLength: 12)
          if loaded { lastWorkout }
          Text(AppVersion.text)
            .scaledFont(12)
            .foregroundStyle(Theme.dim)
            .frame(maxWidth: .infinity)
        }
        .padding(.horizontal, 20)
        .padding(.top, 16)
        .padding(.bottom, 8)
        // The viewport's height at least, so the spacers centre the button at normal sizes; larger text scrolls.
        .frame(minHeight: proxy.size.height)
      }
    }
  }

  private var start: some View {
    VStack(spacing: 22) {
      Button { store.send(.startTapped) } label: {
        Text("Start\nworkout")
          .scaledFont(28, .heavy, relativeTo: .title)
          .multilineTextAlignment(.center)
          .lineLimit(2)
          .minimumScaleFactor(0.6)
          .foregroundStyle(Theme.onAccent)
          .padding(.horizontal, 44)
          .frame(width: min(circle, 320), height: min(circle, 320))
          .background(Theme.accent, in: Circle())
      }
      .buttonStyle(.plain)
      Text("Or say “Hey Siri, Spotter start a workout”")
        .scaledFont(16)
        .foregroundStyle(Theme.dim)
        .multilineTextAlignment(.center)
        .frame(maxWidth: 280)
        .fixedSize(horizontal: false, vertical: true)
    }
    .frame(maxWidth: .infinity)
  }

  private var lastWorkout: some View {
    VStack(alignment: .leading, spacing: 4) {
      SectionLabel(text: "Last workout")
      Text(store.lastSession?.text() ?? "None yet")
        .scaledFont(18, .bold)
        .foregroundStyle(Theme.text)
    }
    .padding(.horizontal, 16)
    .padding(.vertical, 14)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(Theme.panel, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
  }

  private var linkText: String {
    switch store.link {
    case .live: "Connected to the gym server"
    case .connecting: loaded ? "Connecting…" : "Connecting to the gym server…"
    case .reconnecting, .offline: "Not connected"
    }
  }
}

/// A workout running: timer, exercise, counter, weight, today's sets and the actions.
private struct WorkoutContent: View {
  let store: StoreOf<AppFeature>
  let live: LiveState
  let serverNow: Date
  @Environment(\.dynamicTypeSize) private var dynamicTypeSize

  var body: some View {
    let notice = SessionDisplay.notice(live.notice, serverNow: serverNow)
    let display = SessionDisplay(live, pendingWeightKg: store.pendingWeightKg)
    ScrollView {
      VStack(alignment: .leading, spacing: 18) {
        header(display)
        if let notice {
          Text(notice)
            .scaledFont(15, .bold)
            .foregroundStyle(Theme.bg)
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
            .background(Theme.notice, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
        }
        if let failure = store.failure { FailureText(text: failure) }
        VStack(alignment: .leading, spacing: 4) {
          Text(display.title).scaledFont(34, .heavy, relativeTo: .largeTitle).foregroundStyle(Theme.text)
          Text(display.subtitle).scaledFont(17).foregroundStyle(Theme.dim)
        }
        if display.hasExercise {
          counter(display.counter)
          weightRow(display)
          let coaching = CoachingDisplay(live)
          if let last = coaching.lastSet { lastSet(last) }
          if !coaching.cues.isEmpty { cues(coaching.cues) }
          if !display.today.isEmpty { today(display.today) }
        }
      }
      .padding(.horizontal, 20)
      .padding(.top, 16)
      .padding(.bottom, 20)
    }
    .safeAreaInset(edge: .bottom) { actions(display) }
    // Keyed on the notice's own timestamp, so the same sentence arriving again is announced again.
    .onChange(of: notice == nil ? nil : live.notice?.at) { _, at in
      // A banner that appears on its own is easy to miss without sight.
      if at != nil, let notice { AccessibilityNotification.Announcement(notice).post() }
    }
  }

  private func header(_ display: SessionDisplay) -> some View {
    HStack {
      VStack(alignment: .leading, spacing: 2) {
        SectionLabel(text: "Workout")
        Text(display.workoutStart.map { Durations.text(serverNow.timeIntervalSince($0)) } ?? "–")
          .scaledFont(22, .bold)
          .foregroundStyle(Theme.text)
      }
      .accessibilityElement(children: .ignore)
      .accessibilityLabel(SessionDisplay.workoutTimeLabel(display.workoutStart.map { serverNow.timeIntervalSince($0) }))
      if let heart = SessionDisplay.heartRate(live.heartRate, serverNow: serverNow), let bpm = live.heartRate?.bpm {
        Text(heart)
          .scaledFont(22, .bold)
          .monospacedDigit()
          .foregroundStyle(Theme.text)
          .padding(.leading, 20)
          .accessibilityLabel("Heart rate \(bpm) beats per minute")
      }
      Spacer()
      GearButton { store.send(.settingsTapped) }
    }
  }

  private func counter(_ counter: SessionDisplay.Counter) -> some View {
    VStack(spacing: 2) {
      switch counter {
      case let .reps(reps):
        Text(reps).scaledFont(132, .heavy, relativeTo: .largeTitle).foregroundStyle(Theme.accent)
          .lineLimit(1).minimumScaleFactor(0.4)
        SectionLabel(text: "reps", size: 17, tracking: 1.02)
      case let .rest(since):
        Text(Durations.text(serverNow.timeIntervalSince(since)))
          .scaledFont(96, .heavy, relativeTo: .largeTitle).foregroundStyle(Theme.text)
          .lineLimit(1).minimumScaleFactor(0.4)
        SectionLabel(text: "rest", size: 17, tracking: 1.02)
      case let .timer(since):
        Text(Durations.text(serverNow.timeIntervalSince(since)))
          .scaledFont(96, .heavy, relativeTo: .largeTitle).foregroundStyle(Theme.accent)
          .lineLimit(1).minimumScaleFactor(0.4)
        SectionLabel(text: "● rec", size: 17, tracking: 1.02)
      case .ready:
        Text("0").scaledFont(132, .heavy, relativeTo: .largeTitle).foregroundStyle(Theme.dim)
          .lineLimit(1).minimumScaleFactor(0.4)
        SectionLabel(text: "reps", size: 17, tracking: 1.02)
      }
    }
    .frame(maxWidth: .infinity)
    .padding(.horizontal, 20)
    .padding(.top, 18)
    .padding(.bottom, 20)
    .background(Theme.panel, in: RoundedRectangle(cornerRadius: 24, style: .continuous))
    .accessibilityElement(children: .ignore)
    .accessibilityLabel(counterLabel(counter))
    .accessibilityAddTraits(.updatesFrequently)
  }

  private func counterLabel(_ counter: SessionDisplay.Counter) -> String {
    switch counter {
    case let .reps(reps): SessionDisplay.repsLabel(reps)
    case let .rest(since): SessionDisplay.restLabel(serverNow.timeIntervalSince(since))
    case let .timer(since): SessionDisplay.setTimeLabel(serverNow.timeIntervalSince(since))
    case .ready: "0 reps"
    }
  }

  private func weightRow(_ display: SessionDisplay) -> some View {
    VStack(spacing: 10) {
      VStack(spacing: 2) {
        Text(display.weight ?? "— kg").scaledFont(40, .heavy, relativeTo: .title).foregroundStyle(Theme.text)
          .lineLimit(1).minimumScaleFactor(0.5)
        if let caption = display.weightCaption {
          Text(caption).scaledFont(14).foregroundStyle(Theme.dim).multilineTextAlignment(.center)
        }
      }
      .frame(maxWidth: .infinity)
      HStack(spacing: 10) {
        ForEach(AppFeature.weightSteps, id: \.self) { delta in stepButton(delta) }
      }
    }
  }

  private func stepButton(_ delta: Double) -> some View {
    let amount = Kilos.text(abs(delta))
    return Button { store.send(.weightStepTapped(delta)) } label: {
      Text((delta < 0 ? "−" : "+") + amount)
        .scaledFont(22, .semibold)
        .foregroundStyle(Theme.text)
        .lineLimit(1).minimumScaleFactor(0.7)
        .frame(maxWidth: .infinity, minHeight: 56)
        .background(Theme.panel, in: Capsule())
        .overlay(Capsule().stroke(Theme.line, lineWidth: 2))
    }
    .buttonStyle(.plain)
    .accessibilityLabel("\(amount) \(abs(delta) == 1 ? "kilo" : "kilos") \(delta < 0 ? "less" : "more")")
  }

  /// The last set against its form checks (phone mockup "Last set"): core's headline, then one tile per check.
  private func lastSet(_ last: CoachingDisplay.LastSet) -> some View {
    VStack(alignment: .leading, spacing: 10) {
      SectionLabel(text: last.title)
      Text(last.headline)
        .scaledFont(19, .bold)
        .foregroundStyle(last.good ? Theme.accent : Theme.notice)
        .fixedSize(horizontal: false, vertical: true)
      HStack(spacing: 10) {
        ForEach(last.numbers) { number in
          VStack(alignment: .leading, spacing: 2) {
            Text(number.label).scaledFont(13).foregroundStyle(Theme.dim)
            Text(number.value)
              .scaledFont(30, .heavy, relativeTo: .title)
              .foregroundStyle(number.met == nil ? Theme.dim : number.met == true ? Theme.accent : Theme.notice)
              .lineLimit(1).minimumScaleFactor(0.6)
            Text(number.aim).scaledFont(13).foregroundStyle(Theme.dim)
            if let missedRep = number.missedRep {
              Text(missedRep).scaledFont(13).foregroundStyle(Theme.notice).lineLimit(1).minimumScaleFactor(0.7)
            }
          }
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding(.horizontal, 12)
          .padding(.vertical, 10)
          .background(Theme.panel, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
          .accessibilityElement(children: .ignore)
          .accessibilityLabel(number.spoken)
        }
      }
    }
  }

  /// The lifter's cues for this exercise (phone mockup "Your cues"), numbered.
  private func cues(_ cues: [String]) -> some View {
    VStack(alignment: .leading, spacing: 8) {
      SectionLabel(text: "Your cues")
      ForEach(Array(cues.enumerated()), id: \.offset) { index, cue in
        HStack(alignment: .firstTextBaseline, spacing: 10) {
          Text("\(index + 1)").scaledFont(17, .heavy).foregroundStyle(Theme.accent)
          Text(cue).scaledFont(17, .semibold).foregroundStyle(Theme.text)
            .fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityElement(children: .combine)
      }
    }
    .padding(16)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(Theme.panel, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
  }

  private func today(_ sets: [SessionDisplay.TodaySet]) -> some View {
    VStack(alignment: .leading, spacing: 6) {
      SectionLabel(text: "Today")
      LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: 3), spacing: 8) {
        ForEach(sets) { set in
          VStack(alignment: .leading, spacing: 2) {
            Text(set.label).scaledFont(13).foregroundStyle(Theme.dim)
            Text(set.text).scaledFont(18, .bold).foregroundStyle(Theme.text).lineLimit(1).minimumScaleFactor(0.6)
          }
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding(.horizontal, 12)
          .padding(.vertical, 10)
          .background(set.open ? Theme.okPanel : Theme.panel,
                      in: RoundedRectangle(cornerRadius: 14, style: .continuous))
          .accessibilityElement(children: .ignore)
          .accessibilityLabel("\(set.label), \(set.text.replacingOccurrences(of: "…", with: ""))"
                              + (set.open ? ", in progress" : ""))
          .overlay {
            if set.open {
              RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Theme.accent, lineWidth: 2)
            }
          }
        }
      }
    }
  }

  private func actions(_ display: SessionDisplay) -> some View {
    VStack(spacing: 10) {
      if display.canStartSet {
        Button("Start set") { store.send(.startSetTapped) }
          .buttonStyle(FilledButtonStyle())
      } else if display.canEndSet {
        Button("End set") { store.send(.endSetTapped) }
          .buttonStyle(FilledButtonStyle())
      } else if display.hasExercise {
        Text("The next set starts with your first rep.")
          .scaledFont(14)
          .foregroundStyle(Theme.dim)
          .frame(maxWidth: .infinity)
      }
      // At accessibility text sizes the two labels would break mid-word side by side: stack them.
      let layout = dynamicTypeSize.isAccessibilitySize ? AnyLayout(VStackLayout(spacing: 10))
                                                        : AnyLayout(HStackLayout(spacing: 10))
      layout {
        Button(display.changeExerciseLabel) { store.send(.changeExerciseTapped) }
          .buttonStyle(OutlinedButtonStyle())
        Button("End workout") { store.send(.endWorkoutTapped) }
          .buttonStyle(OutlinedButtonStyle(textColor: Theme.dangerText, border: Theme.dangerLine))
      }
    }
    .padding(.horizontal, 20)
    .padding(.top, 10)
    .padding(.bottom, 8)
    .background(Theme.bg)
    // The bar is pinned: past this size it would leave no room for the content above it.
    .dynamicTypeSize(...DynamicTypeSize.accessibility2)
  }
}

/// Why the last button didn't work.
private struct FailureText: View {
  let text: String

  var body: some View {
    Text(text).scaledFont(15, .semibold).foregroundStyle(Theme.dangerText)
  }
}
