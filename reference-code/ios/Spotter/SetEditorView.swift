import ComposableArchitecture
import SwiftUI

/// The edit sheet (spec 2026-12-08 §3): the set's number by its exercise's measure (L and R for a per-side exercise),
/// and its weight. Save sends only what changed; a new set is added.
struct SetEditorView: View {
  let store: StoreOf<HistoryFeature>

  var body: some View {
    if let editor = store.editor {
      NavigationStack {
        Form {
          Section(editor.name) {
            switch editor.measure {
            case .reps:
              if editor.perSide {
                Stepper("Left: \(editor.values.left)", value: binding(\.left), in: 0...1000)
                Stepper("Right: \(editor.values.right)", value: binding(\.right), in: 0...1000)
              } else {
                Stepper("Reps: \(editor.values.reps)", value: binding(\.reps), in: 0...1000)
              }
            case .distance:
              Stepper("\(Kilos.text(editor.values.metres)) m", value: binding(\.metres), in: 0...10_000, step: 5)
            case .time:
              Stepper("\(Int(editor.values.seconds)) s", value: binding(\.seconds), in: 0...10_800, step: 5)
            }
          }
          Section("Weight") {
            Stepper(editor.weightText,
                    onIncrement: { store.send(.editorChanged(editor.weightStepped(by: editor.stepKg))) },
                    onDecrement: { store.send(.editorChanged(editor.weightStepped(by: -editor.stepKg))) })
            if editor.values.weightKg != nil {
              Button("No weight") {
                var values = editor.values
                values.weightKg = nil
                store.send(.editorChanged(values))
              }
            }
          }
          if let failure = store.failure {
            Text(failure).foregroundStyle(Theme.dangerText)
          }
        }
        .navigationTitle(editor.setId == nil ? "Add set" : "Edit set")
        .toolbar {
          ToolbarItem(placement: .cancellationAction) {
            Button("Cancel") { store.send(.editorCancelled) }
          }
          ToolbarItem(placement: .confirmationAction) {
            Button("Save") { store.send(.editorSaveTapped) }
              .disabled(!editor.isValid || store.saving)
          }
        }
      }
      .preferredColorScheme(.dark)
    }
  }

  /// One value of the editor, sent back whole on every change.
  private func binding<T>(_ key: WritableKeyPath<SetEditor.Values, T>) -> Binding<T> {
    Binding(
      get: { store.editor!.values[keyPath: key] },
      set: { value in
        guard var values = store.editor?.values else { return }
        values[keyPath: key] = value
        store.send(.editorChanged(values))
      })
  }
}
