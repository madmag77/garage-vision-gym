import ComposableArchitecture
import SwiftUI

/// The History tab (spec 2026-12-08 §3): workouts newest first, the one in progress marked live; one opens its sets.
struct HistoryView: View {
  let store: StoreOf<HistoryFeature>

  var body: some View {
    NavigationStack {
      List {
        if let failure = store.failure, store.opened == nil {
          Text(failure).scaledFont(15, .semibold).foregroundStyle(Theme.dangerText)
        }
        ForEach(store.sessions, id: \.id) { summary in
          let row = HistoryDisplay.row(summary)
          Button { store.send(.sessionTapped(summary.id)) } label: {
            HStack {
              VStack(alignment: .leading, spacing: 2) {
                Text(row.title).scaledFont(17, .bold).foregroundStyle(Theme.text)
                Text(row.subtitle).scaledFont(14).foregroundStyle(Theme.dim)
              }
              Spacer()
              if row.live {
                Text("LIVE").scaledFont(12, .heavy).foregroundStyle(Theme.accent)
              }
            }
          }
          .listRowBackground(Theme.panel)
        }
      }
      .scrollContentBackground(.hidden)
      .background(Theme.bg)
      .navigationTitle("History")
      .refreshable { store.send(.appeared) }
      .onAppear { store.send(.appeared) }
      .navigationDestination(isPresented: Binding(get: { store.opened != nil },
                                                  set: { if !$0 { store.send(.detailClosed) } })) {
        SessionDetailView(store: store)
      }
    }
  }
}

/// One workout: its blocks and their sets. Tap a set to change it, swipe it to delete it, "+ Add set" under a block,
/// "+ Add exercise" at the end, and tap a block's name to relabel it (spec 2026-12-08 §3).
struct SessionDetailView: View {
  let store: StoreOf<HistoryFeature>

  var body: some View {
    List {
      if let failure = store.failure, store.editor == nil {
        Text(failure).scaledFont(15, .semibold).foregroundStyle(Theme.dangerText)
      }
      if let detail = store.detail {
        ForEach(detail.blocks, id: \.id) { block in
          Section {
            ForEach(HistoryDisplay.sets(block)) { line in
              Button { store.send(.setTapped(blockId: block.id, setId: line.id)) } label: {
                SetLineRow(line: line)
              }
              .swipeActions {
                Button("Delete", role: .destructive) { store.send(.deleteSwiped(setId: line.id)) }
              }
            }
            Button("+ Add set") { store.send(.addSetTapped(blockId: block.id)) }
              .foregroundStyle(Theme.accent)
              .listRowBackground(Theme.panel)
          } header: {
            if HistoryDisplay.relabelOptions(block).isEmpty {
              Text(HistoryDisplay.title(block))
            } else {
              Button(HistoryDisplay.title(block)) { store.send(.exerciseNameTapped(blockId: block.id)) }
                .accessibilityHint("Change the exercise")
            }
          }
        }
        Section {
          Button("+ Add exercise") { store.send(.addExerciseTapped) }
            .foregroundStyle(Theme.accent)
            .listRowBackground(Theme.panel)
        }
      } else {
        ProgressView()
      }
    }
    .scrollContentBackground(.hidden)
    .background(Theme.bg)
    .navigationTitle(HistoryDisplay.day(store.detail?.startedAt))
    .refreshable { store.send(.refreshPulled) }
    .confirmationDialog(
      "Delete this set?",
      isPresented: Binding(get: { store.confirmingDelete != nil }, set: { if !$0 { store.send(.deleteCancelled) } }),
      titleVisibility: .visible
    ) {
      Button("Delete set", role: .destructive) { store.send(.deleteConfirmed) }
    } message: {
      Text("Its reps and clips are deleted too.")
    }
    .confirmationDialog(
      "Add an exercise",
      isPresented: Binding(get: { store.choosingExercise }, set: { if !$0 { store.send(.addExerciseCancelled) } }),
      titleVisibility: .visible
    ) {
      ForEach(Exercise.allCases, id: \.self) { exercise in
        Button(exercise.pickerName) { store.send(.addExerciseChosen(exercise)) }
      }
    }
    .confirmationDialog(
      "Change the exercise",
      isPresented: Binding(get: { store.relabeling != nil }, set: { if !$0 { store.send(.relabelCancelled) } }),
      titleVisibility: .visible
    ) {
      ForEach(relabelChoices, id: \.self) { exercise in
        Button(exercise.pickerName) { store.send(.relabelChosen(exercise)) }
      }
    }
    .sheet(isPresented: Binding(get: { store.editor != nil }, set: { if !$0 { store.send(.editorCancelled) } })) {
      SetEditorView(store: store)
    }
  }

  private var relabelChoices: [Exercise] {
    guard let id = store.relabeling, let block = store.detail?.blocks.first(where: { $0.id == id }) else { return [] }
    return HistoryDisplay.relabelOptions(block)
  }
}

/// "Set 2   40 m · 60 kg 🎥".
struct SetLineRow: View {
  let line: HistoryDisplay.SetLine

  var body: some View {
    HStack {
      Text(line.label).scaledFont(15).foregroundStyle(Theme.dim)
      Spacer()
      VStack(alignment: .trailing, spacing: 2) {
        HStack {
          Text(line.text).scaledFont(17, .semibold).foregroundStyle(Theme.text)
          if line.clip {
            Text("🎥").accessibilityLabel("Recorded")
          }
        }
        if let heart = line.heart {
          Text(heart)
            .scaledFont(14)
            .monospacedDigit()
            .foregroundStyle(Theme.dim)
        }
      }
    }
    .listRowBackground(Theme.panel)
  }
}
