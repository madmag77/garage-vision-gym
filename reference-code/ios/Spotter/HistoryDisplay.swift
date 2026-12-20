import Foundation

/// The History tab's text (spec 2026-12-08 §3), worked out once so the views only lay it out. Names come from the
/// app's `Exercise` (what Siri says), else core's; a set's weight reads by the exercise's category ("+10 kg").
enum HistoryDisplay {
  struct Row: Equatable, Identifiable {
    var id: String
    /// "Mon 7 Dec".
    var title: String
    /// "Squats, Farmer's walk · 7 sets".
    var subtitle: String
    /// The workout in progress.
    var live: Bool
  }

  struct SetLine: Equatable, Identifiable {
    var id: String
    var label: String
    var text: String
    /// A clip is kept for it: 🎥.
    var clip: Bool
    /// "♥ 142 · max 158" (heart-rate spec §3); nil without the Watch's readings.
    var heart: String? = nil
  }

  /// "Fri 20 Nov" (the phone's locale), with the year once it is another one than `now`'s; "—" without a date.
  static func day(_ startedAt: String?, now: Date = .now, locale: Locale = .current,
                  timeZone: TimeZone = .current) -> String {
    guard let date = Timestamp.date(startedAt) else { return "—" }
    let style = Date.FormatStyle(locale: locale, timeZone: timeZone).weekday(.abbreviated).day().month(.abbreviated)
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = timeZone
    return date.formatted(calendar.isDate(date, equalTo: now, toGranularity: .year) ? style : style.year())
  }

  static func row(_ summary: SessionSummary, now: Date = .now, locale: Locale = .current,
                  timeZone: TimeZone = .current) -> Row {
    let names = summary.exercises.map { Exercise(rawValue: $0)?.spokenName ?? $0 }
    let sets = Plural.count(summary.sets, "set", "sets")
    return Row(id: summary.id, title: day(summary.startedAt, now: now, locale: locale, timeZone: timeZone),
               subtitle: names.isEmpty ? sets : "\(names.joined(separator: ", ")) · \(sets)",
               live: summary.status == "open")
  }

  static func title(_ block: SessionDetail.Block) -> String {
    Exercise(rawValue: block.exerciseSlug)?.spokenName ?? block.exerciseName
  }

  static func sets(_ block: SessionDetail.Block) -> [SetLine] {
    let category = Exercise(rawValue: block.exerciseSlug)?.category ?? ""
    return block.sets.map { set in
      SetLine(id: set.id, label: "Set \(set.position)", text: set.text(block.measure, category: category),
              clip: set.hasClip, heart: set.heartRateLine)
    }
  }

  /// What a block can be relabelled to: an exercise with the same measure and the same per-side (core refuses a
  /// relabel across measures), not its own.
  static func relabelOptions(_ block: SessionDetail.Block) -> [Exercise] {
    Exercise.allCases.filter {
      $0.measure == block.measure && $0.perSide == block.perSide && $0.rawValue != block.exerciseSlug
    }
  }
}
