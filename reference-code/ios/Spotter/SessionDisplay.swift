import Foundation

/// What the session screen shows for a snapshot, worked out once so the view only lays it out.
struct SessionDisplay: Equatable {
  enum Counter: Equatable {
    /// A set in progress: its reps ("6", or "L 6 / R 5" for a per-side exercise).
    case reps(String)
    /// Resting since this moment (core's clock).
    case rest(since: Date)
    /// A manual set in progress: its running time since this moment (core's clock).
    case timer(since: Date)
    /// An exercise chosen and nothing done yet.
    case ready
  }

  struct TodaySet: Equatable, Identifiable {
    var id: String
    var label: String
    var text: String
    var open: Bool
  }

  /// The workout's start on core's clock; nil when no workout is running.
  var workoutStart: Date?
  var hasExercise: Bool
  var title: String
  var subtitle: String
  var counter: Counter
  /// "100 kg" for the open set or the next one; nil without an exercise.
  var weight: String?
  var weightCaption: String?
  var today: [TodaySet]
  var canEndSet: Bool
  /// A manual exercise with no set open: Start set (a counted set starts with its first rep).
  var canStartSet: Bool
  var changeExerciseLabel: String

  /// `pendingWeightKg` is the weight the ± buttons last asked for while core has not answered yet
  /// (`AppState.pendingWeightKg`): it shows instead of the snapshot's, so fast taps don't lag.
  init(_ live: LiveState, pendingWeightKg: Double? = nil) {
    workoutStart = Timestamp.date(live.session?.startedAt)
    hasExercise = live.exercise != nil
    let open = live.openSet
    // Core fills "auto" from last session's set of the same number, or repeats today's weight: the last one given
    // today (it stays for every later set), or today's previous set when there is no history.
    let lastSession = live.lastSession
    // A manual exercise (spec 2026-12-08 §2): started and ended by the lifter, its sets read by their measure.
    let manual = live.exercise?.manual == true
    let measure = live.exercise?.measure ?? .reps
    let category = live.exercise?.category ?? ""
    canEndSet = open != nil
    canStartSet = manual && open == nil
    changeExerciseLabel = hasExercise ? "Change exercise" : "Choose exercise"
    today = live.sets.map { set in
      let text: String
      if manual {
        text = set.open ? "…" : set.text(measure, category: category)
      } else {
        text = "\(Self.kg(set.weightKg)) × \(Self.reps(set))\(set.open ? "…" : "")"
      }
      return TodaySet(id: set.id, label: "Set \(set.position)", text: text, open: set.open)
    }

    guard let exercise = live.exercise else {
      title = "Choose an exercise"
      subtitle = "Say “Spotter squats”, or tap Choose exercise."
      counter = .ready
      weight = nil
      weightCaption = nil
      return
    }
    title = Exercise(rawValue: exercise.slug)?.spokenName ?? exercise.name

    if let open {
      subtitle = "Set \(open.position) in progress"
      if manual, let started = Timestamp.date(open.startedAt) {
        counter = .timer(since: started)
      } else {
        counter = .reps(Self.reps(open))
      }
      let shown = pendingWeightKg ?? open.weightKg
      let source = pendingWeightKg == nil ? open.weightSource : "dashboard"
      weight = Self.weightText(shown, category: exercise.category)
      weightCaption = Self.caption("set \(open.position)", kg: shown, source: source,
                                   planned: lastSession?.plannedKg(position: open.position))
      return
    }
    if let saved = live.lastClosedSet {
      if manual {
        subtitle = "Set \(saved.position) saved: \(saved.text(measure, category: exercise.category))"
      } else {
        let reps = saved.repsBySide != nil ? Self.reps(saved) : Plural.count(saved.reps, "rep", "reps")
        subtitle = saved.weightKg.map { "Set \(saved.position) saved: \(reps) at \(Kilos.text($0)) kg" }
          ?? "Set \(saved.position) saved: \(reps)"
      }
    } else {
      subtitle = "Ready for set \(live.next?.position ?? 1)"
    }
    counter = Timestamp.date(live.restSince).map { .rest(since: $0) } ?? .ready
    guard let next = live.next else {
      weight = Self.weightText(pendingWeightKg, category: exercise.category)
      weightCaption = nil
      return
    }
    let shown = pendingWeightKg ?? next.weightKg
    let source = pendingWeightKg == nil ? next.weightSource : "dashboard"
    weight = Self.weightText(shown, category: exercise.category)
    weightCaption = Self.caption("next: set \(next.position)", kg: shown, source: source,
                                 planned: lastSession?.plannedKg(position: next.position))
  }

  /// Core's `notice` (e.g. "Not counted: too fast"), for 8 seconds after it was raised, as on the dashboard.
  static func notice(_ notice: Notice?, serverNow: Date) -> String? {
    guard let notice, let at = Timestamp.date(notice.at) else { return nil }
    let age = serverNow.timeIntervalSince(at)
    return age > -2 && age < 8 ? notice.text : nil
  }

  /// "♥ 128": the Watch's heart rate while it is at most 30 s old on core's clock (`HeartRates.live`).
  static func heartRate(_ heartRate: LiveHeartRate?, serverNow: Date) -> String? {
    guard let heartRate, let at = Timestamp.date(heartRate.at) else { return nil }
    return HeartRates.live(bpm: heartRate.bpm, at: at, serverNow: serverNow)
  }

  /// What VoiceOver says for the rep counter: "6 reps", "1 rep", "Left 6, right 5 reps".
  static func repsLabel(_ counter: String) -> String {
    let sides = counter.components(separatedBy: " / ")
    if sides.count == 2, sides[0].hasPrefix("L "), sides[1].hasPrefix("R ") {
      return "Left \(sides[0].dropFirst(2)), right \(sides[1].dropFirst(2)) reps"
    }
    return counter == "1" ? "1 rep" : "\(counter) reps"
  }

  /// "Rest, 1 minute 50 seconds".
  static func restLabel(_ interval: TimeInterval, locale: Locale = .autoupdatingCurrent) -> String {
    let spoken = Duration.seconds(max(0, Int(interval)))
      .formatted(.units(allowed: [.hours, .minutes, .seconds], width: .wide).locale(locale))
    return "Rest, \(spoken)"
  }

  /// "Workout time, 32 minutes" (whole minutes, like the timer's own rounding of a long workout).
  static func workoutTimeLabel(_ interval: TimeInterval?, locale: Locale = .autoupdatingCurrent) -> String {
    guard let interval else { return "Workout time, not known" }
    let spoken = Duration.seconds(max(0, Int(interval) / 60 * 60))
      .formatted(.units(allowed: [.hours, .minutes], width: .wide).locale(locale))
    return "Workout time, \(spoken)"
  }

  static func kg(_ weight: Double?) -> String {
    weight.map(Kilos.text) ?? "—"
  }

  /// "100 kg", "— kg" when unknown; a bodyweight exercise's is added weight: "+10 kg", "+0 kg" when none.
  static func weightText(_ kg: Double?, category: String) -> String {
    category == "bodyweight" ? "+\(Kilos.text(kg ?? 0)) kg" : "\(Self.kg(kg)) kg"
  }

  /// "Set time, 42 seconds": VoiceOver's reading of a manual set's timer.
  static func setTimeLabel(_ interval: TimeInterval, locale: Locale = .autoupdatingCurrent) -> String {
    let spoken = Duration.seconds(max(0, Int(interval)))
      .formatted(.units(allowed: [.hours, .minutes, .seconds], width: .wide).locale(locale))
    return "Set time, \(spoken)"
  }

  static func reps(_ set: SetView) -> String {
    set.repsBySide.map { "L \($0.left) / R \($0.right)" } ?? String(set.reps)
  }

  /// "set 3 · from last session"; just "set 3" while there is no weight or the source is not one this app knows.
  /// `planned`: last session's weight for this set number (`LastSessionView.plannedKg`); an auto weight that differs
  /// from it was carried over from today.
  static func caption(_ prefix: String, kg: Double?, source: String, planned: Double?) -> String {
    guard let kg, let text = sourceText(source, fromLastSession: planned == kg) else { return prefix }
    return "\(prefix) · \(text)"
  }

  static func sourceText(_ source: String, fromLastSession: Bool) -> String? {
    switch source {
    case "auto": fromLastSession ? "from last session" : "same as last set"
    case "voice": "set by voice"
    case "dashboard": "set by hand"
    case "watch": "set on the watch"
    case "edit": "edited"
    default: nil
    }
  }
}

extension LastSessionView {
  /// Last session's weight for set `position`, as core auto-fills it (autofill.py): that set's, beyond its count
  /// the last one, and an unknown weight falls back to the nearest earlier known one.
  func plannedKg(position: Int) -> Double? {
    sets.sorted { $0.position < $1.position }.prefix(max(position, 0)).last { $0.weightKg != nil }?.weightKg
  }
}

extension LastSessionInfo {
  /// "Fri 20 Nov · 48 min" (the date in the phone's locale; no length while it has no end).
  func text(locale: Locale = .current, timeZone: TimeZone = .current) -> String {
    let style = Date.FormatStyle(locale: locale, timeZone: timeZone)
      .weekday(.abbreviated).day().month(.abbreviated)
    let day = startedAt.formatted(style)
    return minutes.map { "\(day) · \($0) min" } ?? day
  }
}
