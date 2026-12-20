import ComposableArchitecture
import SwiftUI

/// The session's three pages, swiped sideways like the Workout app: exercises, main, End workout.
struct SessionPages: View {
  let store: StoreOf<WatchFeature>
  @State private var page = 1

  var body: some View {
    TabView(selection: $page) {
      ExercisesPage(store: store).tag(0)
      MainPage(store: store).tag(1)
      EndPage(store: store).tag(2)
    }
    .tabViewStyle(.page)
  }
}

struct MainPage: View {
  let store: StoreOf<WatchFeature>

  var body: some View {
    if let entry = store.entry {
      ManualEntryPage(store: store, entry: entry)
    } else {
      controls
    }
  }

  private var controls: some View {
    let display = WatchDisplay(store.state)
    let step = WatchWeights.step(category: store.current?.exercise?.category ?? "barbell")
    return VStack(spacing: 4) {
      HeartRateMark(text: display.heartRate)
      Text(display.title)
        .font(.system(size: 17, weight: .bold))
        .foregroundStyle(store.current?.exercise == nil ? Color.watchSecondary : .primary)
        .lineLimit(2)
        .multilineTextAlignment(.center)
      if let setLine = display.setLine {
        Text(setLine).font(.system(size: 15)).foregroundStyle(Color.watchSecondary)
      }
      if let start = display.timerStart {
        Text(start, style: .timer)
          .font(.system(size: 40, weight: .semibold, design: .rounded))
          .monospacedDigit()
          .foregroundStyle(Color.accentColor)
        Text("● REC")
          .font(.system(size: 13, weight: .bold))
          .foregroundStyle(Color(red: 1, green: 69 / 255, blue: 58 / 255))
      } else if let weight = display.weight {
        Text(weight)
          .font(.system(size: 40, weight: .semibold, design: .rounded))
          .monospacedDigit()
          .lineLimit(1)
          .minimumScaleFactor(0.6)
          .foregroundStyle(display.pending ? Color.accentColor : .primary)
          .padding(.horizontal, 10)
          .overlay {
            RoundedRectangle(cornerRadius: 14)
              .stroke(display.pending ? Color.accentColor : .clear, lineWidth: 2)
          }
          .focusable()
          .digitalCrownRotation(
            Binding(get: { store.dialWeight }, set: { store.send(.crownTurned($0)) }),
            from: Weights.range.lowerBound, through: Weights.range.upperBound, by: step,
            sensitivity: .low, isContinuous: false, isHapticFeedbackEnabled: true)
      }
      if display.canStartSet {
        // A dialled weight goes with it: no separate Set for a manual exercise.
        Button("Start set") { store.send(.startSetTapped) }
          .buttonStyle(PillButtonStyle(kind: .accent, big: true))
          .padding(.top, 4)
      } else if display.pending {
        Button("Set") { store.send(.setWeightTapped) }
          .buttonStyle(PillButtonStyle(kind: .accent))
          .padding(.top, 4)
      } else if display.canEndSet {
        Button("End set") { store.send(.endSetTapped) }
          .buttonStyle(PillButtonStyle())
          .padding(.top, 4)
      }
      if let problem = store.healthProblem {
        Text(problem)
          .font(.system(size: 12))
          .foregroundStyle(Color.watchSecondary)
          .multilineTextAlignment(.center)
      }
    }
    .padding(.horizontal, 12)
    .frame(maxWidth: .infinity, maxHeight: .infinity)
    .overlay(alignment: .leading) {
      // No exercise yet: the exercises are one page to the left.
      if store.current?.exercise == nil {
        Image(systemName: "chevron.left")
          .font(.system(size: 14, weight: .semibold))
          .foregroundStyle(Color.watchSecondary)
          .padding(.leading, 6)
      }
    }
  }
}

/// After End on a manual set: the number core saved, which the Crown corrects (reps by 1, metres and seconds by 5);
/// Done sends a change only (spec 2026-12-08 §2).
struct ManualEntryPage: View {
  let store: StoreOf<WatchFeature>
  let entry: ManualEntry

  var body: some View {
    VStack(spacing: 4) {
      HeartRateMark(text: WatchDisplay(store.state).heartRate)
      Text("Set \(entry.position) saved").font(.system(size: 15)).foregroundStyle(Color.watchSecondary)
      Text(entry.text)
        .font(.system(size: 40, weight: .semibold, design: .rounded))
        .monospacedDigit()
        .lineLimit(1)
        .minimumScaleFactor(0.6)
        .foregroundStyle(entry.value == entry.saved ? Color.primary : Color.accentColor)
        .padding(.horizontal, 10)
        .overlay { RoundedRectangle(cornerRadius: 14).stroke(Color.accentColor, lineWidth: 2) }
        .focusable()
        .digitalCrownRotation(
          Binding(get: { store.entry?.value ?? entry.value }, set: { store.send(.entryTurned($0)) }),
          from: entry.range.lowerBound, through: entry.range.upperBound, by: entry.step,
          sensitivity: .medium, isContinuous: false, isHapticFeedbackEnabled: true)
      Button("Done") { store.send(.entryDone) }
        .buttonStyle(PillButtonStyle(kind: .accent))
        .padding(.top, 4)
    }
    .padding(.horizontal, 12)
    .frame(maxWidth: .infinity, maxHeight: .infinity)
  }
}

struct ExercisesPage: View {
  let store: StoreOf<WatchFeature>

  var body: some View {
    List {
      ForEach(Exercise.allCases, id: \.self) { exercise in
        Button { store.send(.exerciseTapped(exercise)) } label: {
          HStack(spacing: 6) {
            Text(exercise.pickerName).font(.system(size: 16, weight: .semibold))
            Spacer()
            if store.current?.exercise?.slug == exercise.rawValue {
              Image(systemName: "checkmark")
                .font(.system(size: 14, weight: .bold))
                .foregroundStyle(Color.accentColor)
            }
          }
          .frame(minHeight: 44)
        }
      }
      VersionMark().listRowBackground(Color.clear)
    }
  }
}

/// The installed build, small and grey, at the foot of the idle page and the exercise list: which Watch app is
/// running, next to the iPhone's.
struct VersionMark: View {
  var body: some View {
    Text(AppVersion.text)
      .font(.system(size: 11))
      .foregroundStyle(Color.watchSecondary)
      .frame(maxWidth: .infinity)
  }
}

struct EndPage: View {
  let store: StoreOf<WatchFeature>

  var body: some View {
    Button(role: .destructive) { store.send(.endWorkoutTapped) } label: {
      Text("End workout")
    }
    .buttonStyle(PillButtonStyle(kind: .danger, big: true))
    .padding(.horizontal, 12)
    .confirmationDialog("End the workout?", isPresented: Binding(
      get: { store.confirmingEnd }, set: { if !$0 { store.send(.endWorkoutCancelled) } })) {
      Button("End workout", role: .destructive) { store.send(.endWorkoutConfirmed) }
    }
  }
}

/// "♥ 128" at the top of a page (heart-rate spec §1); nothing while there is no fresh reading.
struct HeartRateMark: View {
  let text: String?

  var body: some View {
    if let text {
      Text(text)
        .font(.system(size: 15, weight: .semibold, design: .rounded))
        .monospacedDigit()
        .foregroundStyle(.red)
        .accessibilityLabel("Heart rate \(text.dropFirst(2)) beats per minute")
    }
  }
}
