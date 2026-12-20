import Foundation

/// Kilos as the dashboard writes them: at most two decimals, no trailing zeros (`kg()` in dashboard/src/lib/format.ts).
enum Kilos {
  /// `String(format:)` is deliberately without a locale: speech and the dashboard always use ".", never the phone's
  /// decimal comma.
  static func text(_ kg: Double) -> String {
    let rounded = (kg * 100).rounded() / 100
    if rounded == rounded.rounded() { return String(Int(rounded)) }
    return String(format: "%g", rounded)
  }
}

enum Weights {
  /// What core accepts (api.py `WeightIn`: 0 ≤ kg ≤ 500).
  static let range: ClosedRange<Double> = 0...500
  static let emptyBarKg = 20.0

  /// The weight after a ± button, as the dashboard's `stepWeight`: quarter-kilo steps within 0–500; an unknown
  /// weight starts at the empty bar for a barbell lift, else at the step's size (a dumbbell).
  static func step(_ current: Double?, by delta: Double, category: String) -> Double {
    guard let current else { return category == "barbell" ? emptyBarKg : abs(delta) }
    return min(range.upperBound, max(range.lowerBound, ((current + delta) * 4).rounded() / 4))
  }
}

enum Durations {
  /// "m:ss", or "h:mm:ss" from an hour (the dashboard's `duration()`).
  static func text(_ seconds: TimeInterval) -> String {
    let s = max(0, Int(seconds.rounded(.down)))
    let h = s / 3600, m = (s % 3600) / 60, ss = s % 60
    return h > 0 ? String(format: "%d:%02d:%02d", h, m, ss) : String(format: "%d:%02d", m, ss)
  }
}

enum Plural {
  /// "1 set", "3 sets".
  static func count(_ n: Int, _ one: String, _ many: String) -> String {
    "\(n) \(n == 1 ? one : many)"
  }
}

/// A set as every client writes it (the dashboard's `setText`): its number by the exercise's measure, then its
/// weight. "40 m · 60 kg", "45 s", "8 reps · +10 kg": a bodyweight exercise's weight is added weight.
enum SetText {
  /// "8 reps", "1 rep", "L 6 / R 7", "40 m", "45 s".
  static func number(_ measure: Measure, reps: Int = 0, repsBySide: Sides? = nil, distanceM: Double? = nil,
                     durationS: Double? = nil) -> String {
    switch measure {
    case .reps: repsBySide.map { "L \($0.left) / R \($0.right)" } ?? Plural.count(reps, "rep", "reps")
    case .distance: "\(Kilos.text(distanceM ?? 0)) m"
    case .time: "\(Int((durationS ?? 0).rounded())) s"
    }
  }

  /// "60 kg"; "+10 kg" for a bodyweight exercise; nil with no weight, or none added.
  static func weight(_ kg: Double?, category: String) -> String? {
    guard let kg else { return nil }
    guard category == "bodyweight" else { return "\(Kilos.text(kg)) kg" }
    return kg > 0 ? "+\(Kilos.text(kg)) kg" : nil
  }

  static func text(_ measure: Measure, category: String, reps: Int = 0, repsBySide: Sides? = nil,
                   distanceM: Double? = nil, durationS: Double? = nil, weightKg: Double? = nil) -> String {
    let number = number(measure, reps: reps, repsBySide: repsBySide, distanceM: distanceM, durationS: durationS)
    guard let weight = weight(weightKg, category: category) else { return number }
    return "\(number) · \(weight)"
  }
}

extension SetView {
  /// SetText for a set of the live view.
  func text(_ measure: Measure, category: String) -> String {
    SetText.text(measure, category: category, reps: reps, repsBySide: repsBySide, distanceM: distanceM,
                 durationS: durationS, weightKg: weightKg)
  }
}

/// Heart rate as every screen writes it (heart-rate spec §3).
enum HeartRates {
  /// A reading older than this is not shown, so a Watch that stopped sending leaves no stale number.
  static let fresh: TimeInterval = 30

  /// "♥ 128".
  static func text(_ bpm: Int) -> String { "♥ \(bpm)" }

  /// "♥ 128" for core's live `heart_rate` while it is at most `fresh` old on core's clock; nil after that.
  static func live(bpm: Int, at: Date, serverNow: Date) -> String? {
    serverNow.timeIntervalSince(at) <= fresh ? text(bpm) : nil
  }

  /// A set's "♥ 142 · max 158"; nil without its numbers (no Watch, a set added afterwards, a core restart mid-set).
  static func set(avg: Int?, max: Int?) -> String? {
    guard let avg, let max else { return nil }
    return "♥ \(avg) · max \(max)"
  }
}

/// Which build is installed, so the iPhone and the Watch can be told apart after an install: "Build 261209.1320 ·
/// d0e53b3". `tools/install` sets the build number (CFBundleVersion) to the build's date and time, which also makes
/// the Watch take every install as an update, and SpotterCommit (Info.plist) to the code's commit.
enum AppVersion {
  static var text: String {
    text(build: Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String,
         commit: Bundle.main.object(forInfoDictionaryKey: "SpotterCommit") as? String)
  }

  static func text(build: String?, commit: String?) -> String {
    let parts = [build.map { "Build \($0)" }, commit].compactMap { $0 }.filter { !$0.isEmpty }
    return parts.isEmpty ? "Build unknown" : parts.joined(separator: " · ")
  }
}
