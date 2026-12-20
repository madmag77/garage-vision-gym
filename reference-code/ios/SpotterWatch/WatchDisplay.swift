import Foundation

/// The main page's text (spec 2026-12-03 §2): the exercise, the set it is on and the weight, large; and the heart
/// rate (spec 2026-12-08 §1). A manual exercise
/// (spec 2026-12-08 §2) offers Start set, and its set in progress shows a timer instead of the weight.
struct WatchDisplay: Equatable {
  var title: String
  /// "Set N": the open set, or the next one between sets.
  var setLine: String?
  /// "102.5 kg", "+10 kg" (bodyweight: added weight), "—" when unknown, nil with no exercise chosen.
  var weight: String?
  /// The weight is the Crown's, not yet sent: drawn in the accent colour, with Set.
  var pending: Bool
  var canEndSet: Bool
  /// "♥ 128" while the latest reading is fresh (the reducer clears it at 30 s); nil otherwise.
  var heartRate: String?
  /// A manual exercise with no set open: the big Start set.
  var canStartSet: Bool
  /// A manual set in progress: when it started, on the Watch's clock.
  var timerStart: Date?

  init(title: String, setLine: String?, weight: String?, pending: Bool, canEndSet: Bool, canStartSet: Bool = false,
       timerStart: Date? = nil, heartRate: String? = nil) {
    self.title = title
    self.setLine = setLine
    self.weight = weight
    self.pending = pending
    self.canEndSet = canEndSet
    self.canStartSet = canStartSet
    self.timerStart = timerStart
    self.heartRate = heartRate
  }

  init(_ state: WatchFeature.State) {
    let view = state.current
    let exercise = view?.exercise
    let open = view?.openSet
    title = exercise?.name ?? "Pick an exercise"
    if let open {
      setLine = "Set \(open.position)"
    } else if let next = view?.next {
      setLine = "Set \(next.position)"
    } else {
      setLine = nil
    }
    pending = state.pendingWeight != nil
    if let exercise {
      weight = SetText.weight(state.pendingWeight ?? WatchWeights.shown(view), category: exercise.category) ?? "—"
    } else {
      weight = nil
    }
    canEndSet = open != nil
    let manual = exercise?.manual == true
    canStartSet = manual && open == nil
    timerStart = manual ? Timestamp.date(open?.startedAt).map { $0.addingTimeInterval(-state.clockOffset) } : nil
    heartRate = state.heartRate.map { HeartRates.text($0.bpm) }
  }
}

/// The Crown's weights (spec §2): 2.5 kg steps, 1 kg for dumbbells and added bodyweight; from the bar (20 kg),
/// 10 kg, or nothing (bodyweight) when unknown.
enum WatchWeights {
  static func step(category: String) -> Double { category == "dumbbell" || category == "bodyweight" ? 1 : 2.5 }

  static func start(category: String) -> Double {
    switch category {
    case "bodyweight": 0
    case "dumbbell": 10
    default: Weights.emptyBarKg
    }
  }

  /// The open set's weight, else the next set's; nil when core doesn't know it.
  static func shown(_ view: LiveState?) -> Double? {
    if let open = view?.openSet { return open.weightKg }
    return view?.next?.weightKg
  }
}
