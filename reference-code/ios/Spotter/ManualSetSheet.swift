import ComposableArchitecture
import SwiftUI

/// The manual set's sheet (spec 2026-12-08 §2), the phone's version of the Watch's main page: the weight and Start
/// set, the running timer with REC and End set, then the number core saved with − / + and Done.
struct ManualSetSheet: View {
  let store: StoreOf<AppFeature>

  var body: some View {
    TimelineView(.periodic(from: .now, by: 1)) { context in
      let serverNow = context.date.addingTimeInterval(store.clockOffset)
      VStack(spacing: 18) {
        if case let .entry(entry) = store.manualSheet {
          entryView(entry)
        } else if let live = store.live {
          setView(SessionDisplay(live, pendingWeightKg: store.pendingWeightKg), serverNow: serverNow)
        }
        if let failure = store.failure {
          Text(failure).scaledFont(15, .semibold).foregroundStyle(Theme.dangerText)
        }
      }
      .padding(20)
      .frame(maxWidth: .infinity, maxHeight: .infinity)
      .background(Theme.bg)
    }
    .presentationDetents([.medium, .large])
    .preferredColorScheme(.dark)
  }

  @ViewBuilder
  private func setView(_ display: SessionDisplay, serverNow: Date) -> some View {
    Text(display.title).scaledFont(28, .heavy, relativeTo: .title).foregroundStyle(Theme.text)
    Text(display.subtitle).scaledFont(17).foregroundStyle(Theme.dim)
    if case let .timer(since) = display.counter {
      Text(Durations.text(serverNow.timeIntervalSince(since)))
        .scaledFont(96, .heavy, relativeTo: .largeTitle)
        .foregroundStyle(Theme.accent)
        .lineLimit(1)
        .minimumScaleFactor(0.4)
        .accessibilityLabel(SessionDisplay.setTimeLabel(serverNow.timeIntervalSince(since)))
      Text("● REC").scaledFont(15, .bold).foregroundStyle(Theme.dangerText)
      Button("End set") { store.send(.endSetTapped) }
        .buttonStyle(FilledButtonStyle())
    } else {
      Text(display.weight ?? "— kg").scaledFont(40, .heavy, relativeTo: .title).foregroundStyle(Theme.text)
      HStack(spacing: 10) {
        ForEach(AppFeature.weightSteps, id: \.self) { delta in
          Button((delta < 0 ? "−" : "+") + Kilos.text(abs(delta))) { store.send(.weightStepTapped(delta)) }
            .buttonStyle(OutlinedButtonStyle(height: 56))
        }
      }
      if display.canStartSet {
        Button("Start set") { store.send(.startSetTapped) }
          .buttonStyle(FilledButtonStyle())
      }
    }
  }

  @ViewBuilder
  private func entryView(_ entry: ManualEntry) -> some View {
    SectionLabel(text: "Set \(entry.position) saved")
    Text(entry.text)
      .scaledFont(72, .heavy, relativeTo: .largeTitle)
      .foregroundStyle(entry.value == entry.saved ? Theme.text : Theme.accent)
      .lineLimit(1)
      .minimumScaleFactor(0.5)
    HStack(spacing: 10) {
      Button("−\(Kilos.text(entry.step))") { store.send(.entryStepped(-entry.step)) }
        .buttonStyle(OutlinedButtonStyle(height: 56))
      Button("+\(Kilos.text(entry.step))") { store.send(.entryStepped(entry.step)) }
        .buttonStyle(OutlinedButtonStyle(height: 56))
    }
    Button("Done") { store.send(.entryDone) }
      .buttonStyle(FilledButtonStyle())
  }
}
