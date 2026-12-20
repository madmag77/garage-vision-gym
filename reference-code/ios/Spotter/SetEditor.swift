import Foundation

/// The History tab's edit sheet (spec 2026-12-08 §3): a set's number by its exercise's measure (reps, L and R for a
/// per-side exercise, metres, seconds) and its weight, for a stored set or one being added. Only what changed is sent.
struct SetEditor: Equatable, Sendable {
  struct Values: Equatable, Sendable {
    var reps = 0
    var left = 0
    var right = 0
    var metres: Double = 0
    var seconds: Double = 0
    var weightKg: Double?
  }

  /// The stored set being changed; nil for a set being added.
  var setId: String?
  /// The exercise's slug, and the name the sheet shows.
  var exercise: String
  var name: String
  var measure: Measure
  var perSide: Bool
  /// barbell, dumbbell or bodyweight: the weight's step, and "+ kg".
  var category: String
  var values: Values
  /// What the set had (or what a new one starts from): `change` compares against it.
  var original: Values

  init(setId: String?, exercise: String, name: String, measure: Measure, perSide: Bool, category: String,
       values: Values) {
    self.setId = setId
    self.exercise = exercise
    self.name = name
    self.measure = measure
    self.perSide = perSide
    self.category = category
    self.values = values
    original = values
  }

  /// A stored set of `block`.
  init(set: SessionDetail.SetRow, in block: SessionDetail.Block) {
    let known = Exercise(rawValue: block.exerciseSlug)
    self.init(setId: set.id, exercise: block.exerciseSlug, name: known?.spokenName ?? block.exerciseName,
              measure: block.measure, perSide: block.perSide, category: known?.category ?? "",
              values: Self.values(of: set))
  }

  /// A new set of `exercise`, starting from `last` (its block's last set) when there is one.
  init(adding exercise: Exercise, after last: SessionDetail.SetRow?) {
    self.init(setId: nil, exercise: exercise.rawValue, name: exercise.spokenName, measure: exercise.measure,
              perSide: exercise.perSide, category: exercise.category, values: last.map(Self.values(of:)) ?? Values())
  }

  private static func values(of set: SessionDetail.SetRow) -> Values {
    Values(reps: set.reps, left: set.repsBySide?.left ?? 0, right: set.repsBySide?.right ?? 0,
           metres: set.distanceM ?? 0, seconds: set.durationS ?? 0, weightKg: set.weightKg)
  }

  /// The weight's step: 2.5 kg on a bar, else 1 kg.
  var stepKg: Double { category == "barbell" ? 2.5 : 1 }

  /// The values with the weight one step up or down (`Weights.step`: an unknown weight starts at the bar, or at the
  /// step).
  func weightStepped(by delta: Double) -> Values {
    var stepped = values
    stepped.weightKg = Weights.step(values.weightKg, by: delta, category: category)
    return stepped
  }

  /// What core takes: metres and seconds more than 0.
  var isValid: Bool {
    switch measure {
    case .reps: true
    case .distance: values.metres > 0
    case .time: values.seconds > 0
    }
  }

  /// "100 kg", "+10 kg", "No weight".
  var weightText: String { SetText.weight(values.weightKg, category: category) ?? "No weight" }

  /// PATCH /sets/{id}: the fields that changed; nil when nothing did.
  var change: SetChange? {
    var change = SetChange()
    switch measure {
    case .reps:
      if perSide {
        if values.left != original.left || values.right != original.right {
          change.repsBySide = Sides(left: values.left, right: values.right)
        }
      } else if values.reps != original.reps {
        change.reps = values.reps
      }
    case .distance:
      if values.metres != original.metres { change.distanceM = values.metres }
    case .time:
      if values.seconds != original.seconds { change.durationS = values.seconds }
    }
    if values.weightKg != original.weightKg {
      if let kg = values.weightKg { change.weightKg = kg } else { change.clearsWeight = true }
    }
    return change == SetChange() ? nil : change
  }

  /// POST /sessions/{id}/sets.
  var newSet: NewSet {
    var set = NewSet(exercise: exercise, weightKg: values.weightKg)
    switch measure {
    case .reps:
      if perSide { set.repsBySide = Sides(left: values.left, right: values.right) } else { set.reps = values.reps }
    case .distance: set.distanceM = values.metres
    case .time: set.durationS = values.seconds
    }
    return set
  }
}
