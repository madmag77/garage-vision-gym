import Foundation

/// A manual set's number after End (spec 2026-12-08 §2). Core saved a default (the seconds, or the exercise's last
/// number); the lifter corrects it on the Watch's Crown or the phone's − / +, and Done sends a PATCH only when it
/// changed. Shared by the Watch and the iPhone.
struct ManualEntry: Equatable, Sendable {
  var setId: String
  var position: Int
  var measure: Measure
  /// What core saved.
  var saved: Double
  var value: Double

  init(setId: String, position: Int, measure: Measure, saved: Double, value: Double? = nil) {
    self.setId = setId
    self.position = position
    self.measure = measure
    self.saved = saved
    self.value = value ?? saved
  }

  /// The set core just closed, from End's answer; nil when it isn't there, or is still open.
  init?(_ set: SetView?, measure: Measure) {
    guard let set, !set.open else { return nil }
    let saved: Double
    switch measure {
    case .reps: saved = Double(set.reps)
    case .distance: saved = set.distanceM ?? 0
    case .time: saved = set.durationS ?? 0
    }
    self.init(setId: set.id, position: set.position, measure: measure, saved: saved)
  }

  /// Reps 1, metres and seconds 5.
  var step: Double { measure == .reps ? 1 : 5 }

  /// What core takes (api.py `SetValuesIn`): reps 0–1000; metres up to 10 000 and seconds up to 3 h, more than 0.
  var range: ClosedRange<Double> {
    switch measure {
    case .reps: 0...1000
    case .distance: step...10_000
    case .time: step...10_800
    }
  }

  /// The Crown's (or a button's) value, on the step and within the range.
  mutating func turn(to raw: Double) {
    value = min(range.upperBound, max(range.lowerBound, (raw / step).rounded() * step))
  }

  /// "40 m", "45 s", "8 reps".
  var text: String {
    SetText.number(measure, reps: Int(value), distanceM: value, durationS: value)
  }

  /// The PATCH for a new number; nil when it is what core saved (Done then sends nothing).
  var change: SetChange? {
    guard value != saved else { return nil }
    switch measure {
    case .reps: return SetChange(reps: Int(value))
    case .distance: return SetChange(distanceM: value)
    case .time: return SetChange(durationS: value)
    }
  }
}
