import Foundation

/// The session screen's form-feedback sections for a snapshot (form-feedback spec §7), worked out once so the view
/// only lays them out: "Last set" (core's headline, then one number per form check core sends, with its aim) and
/// "Your cues" (a numbered list). Both hide while a set is open, and without an exercise. No check is named here: a
/// new exercise's checks show with no code of their own (form-checks spec §7).
struct CoachingDisplay: Equatable {
  struct Number: Equatable, Identifiable {
    /// The check's key: labels need not be unique, keys are.
    var id: String
    var label: String
    /// "0.8 s", "12°"; "—" without a reading.
    var value: String
    /// "aim 1.5 s+", "aim 6° or less" (the phone mockup's short form); "" for an aim this app does not know.
    var aim: String
    /// On an amber tile, the missed rep furthest from the aim: "rep 1: 0.6 s", or with more than one miss
    /// "rep 3: 0.6 s · 2 missed". The median can meet the aim while a rep missed it, so this says which. Nil
    /// otherwise, and from a core that does not send `worst`.
    var missedRep: String? = nil
    /// No rep missed the check (`missed` is zero): green; false: amber. Nil without a reading: dim. As on the
    /// dashboard (plan decision 13), not whether the median meets the aim: with an even number of reps the rounded
    /// median can land on the aim while some reps missed it.
    var met: Bool?
    /// What VoiceOver reads: "Lowering 0.8 seconds, aim 1.5 seconds or more", then any worst rep: ", rep 3 was 0.6
    /// seconds, 2 reps missed".
    var spoken: String
  }

  struct LastSet: Equatable {
    /// "Last set · set 3 · L 6 · R 7".
    var title: String
    var headline: String
    /// Core's verdict: green when true, amber otherwise.
    var good: Bool
    var numbers: [Number]
  }

  var lastSet: LastSet?
  var cues: [String]

  var isEmpty: Bool { lastSet == nil && cues.isEmpty }

  init(_ live: LiveState) {
    guard live.exercise != nil, live.openSet == nil else {
      lastSet = nil
      cues = []
      return
    }
    cues = live.coaching?.cues ?? []
    lastSet = live.lastSet.map(Self.lastSet)
  }

  /// Core's number as it sent it, already rounded to the check's digits; shown at those digits, so a whole number
  /// keeps its decimals ("2.0 s") and float noise from JSON is not shown. A negative that shows as zero loses its
  /// sign: "0", never "-0". `String(format:)` is without a locale, as `Kilos.text`.
  private static func shown(_ value: Double, digits: Int) -> String {
    let text = String(format: "%.\(digits)f", value)
    return text.hasPrefix("-") && text.allSatisfy({ "-0.".contains($0) }) ? String(text.dropFirst()) : text
  }

  /// An aim's number without trailing zeros (1.5 -> "1.5", 6 -> "6"), as the dashboard's `num()`. `Kilos.text` turns
  /// a whole number into an `Int`, which would trap on one beyond its range, so a huge aim is written as it is.
  private static func aimNumber(_ value: Double) -> String {
    abs(value) < 1e9 ? Kilos.text(value) : String(value)
  }

  private static func number(_ check: CheckSummary) -> Number {
    let degrees = check.unit == "°"
    let unit = degrees ? "°" : " \(check.unit)"
    let spokenUnit = degrees ? "degrees" : check.unit == "s" ? "seconds" : check.unit
    let value = check.value.map { Self.shown($0, digits: check.digits) }
    var aim = "", spokenAim = ""
    if let atMost = check.aim.max {
      aim = "aim \(Self.aimNumber(atMost))\(unit) or less"
      spokenAim = ", aim \(Self.aimNumber(atMost)) \(spokenUnit) or less"
    } else if let atLeast = check.aim.min {
      aim = "aim \(Self.aimNumber(atLeast))\(unit)+"
      spokenAim = ", aim \(Self.aimNumber(atLeast)) \(spokenUnit) or more"
    }
    var missedRep: String?, spokenRep = ""
    if let worst = check.worst, value != nil, check.missed > 0 {
      let shown = Self.shown(worst.value, digits: check.digits)
      let count = check.missed > 1 ? " · \(check.missed) missed" : ""
      let spokenCount = check.missed > 1 ? ", \(check.missed) reps missed" : ""
      missedRep = "rep \(worst.rep): \(shown)\(unit)\(count)"
      spokenRep = ", rep \(worst.rep) was \(shown) \(spokenUnit)\(spokenCount)"
    }
    return Number(
      id: check.key, label: check.label, value: value.map { "\($0)\(unit)" } ?? "—", aim: aim, missedRep: missedRep,
      met: value == nil ? nil : check.missed == 0,
      spoken: "\(check.label) \(value.map { "\($0) \(spokenUnit)" } ?? "not measured")\(spokenAim)\(spokenRep)")
  }

  private static func lastSet(_ last: LastSetView) -> LastSet {
    let reps = last.repsBySide.map { "L \($0.left) · R \($0.right)" } ?? Plural.count(last.reps, "rep", "reps")
    return LastSet(title: "Last set · set \(last.position) · \(reps)", headline: last.headline, good: last.good,
                   numbers: last.checks.map(Self.number))
  }
}
