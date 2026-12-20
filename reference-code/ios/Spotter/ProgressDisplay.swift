import Foundation

/// The Progress tab's text and layout (spec 2026-12-18 §1), worked out once so the views only lay it out.
enum ProgressDisplay {
  // MARK: - calendar

  struct Month: Equatable, Identifiable {
    /// Its first day.
    var id: Date
    /// "December 2026".
    var title: String
    /// "13 workouts"; "No workouts".
    var count: String
    /// Whole weeks: nil before the first day and after the last.
    var cells: [Day?]
  }

  struct Day: Equatable {
    var number: Int
    /// "Friday 18 December", for VoiceOver.
    var name: String
    var workouts: [TrainingDay] = []
    var today = false
  }

  /// Every month from the first workout's to this one, newest first; only this month without workouts.
  static func months(_ days: [TrainingDay], now: Date = .now, calendar: Calendar = .current,
                     locale: Locale = .current) -> [Month] {
    var byDay: [Date: [TrainingDay]] = [:]
    for day in days {
      guard let at = Timestamp.date(day.startedAt) else { continue }
      byDay[calendar.startOfDay(for: at), default: []].append(day)
    }
    let this = start(ofMonth: now, calendar)
    let first = min(byDay.keys.min().map { start(ofMonth: $0, calendar) } ?? this, this)
    var out: [Month] = []
    var month = this
    while month >= first {
      out.append(self.month(month, byDay, now: now, calendar, locale))
      guard let before = calendar.date(byAdding: .month, value: -1, to: month) else { break }
      month = before
    }
    return out
  }

  private static func start(ofMonth date: Date, _ calendar: Calendar) -> Date {
    calendar.dateInterval(of: .month, for: date)!.start
  }

  private static func month(_ first: Date, _ byDay: [Date: [TrainingDay]], now: Date, _ calendar: Calendar,
                            _ locale: Locale) -> Month {
    let style = Date.FormatStyle(locale: locale, calendar: calendar, timeZone: calendar.timeZone)
    let blanks = (calendar.component(.weekday, from: first) - calendar.firstWeekday + 7) % 7
    var cells = [Day?](repeating: nil, count: blanks)
    var total = 0
    for number in calendar.range(of: .day, in: .month, for: first)! {
      let date = calendar.startOfDay(for: calendar.date(byAdding: .day, value: number - 1, to: first)!)
      // Core sends the newest first; a day reads in the order it went.
      let workouts = (byDay[date] ?? []).sorted { $0.startedAt < $1.startedAt }
      total += workouts.count
      cells.append(Day(number: number, name: date.formatted(style.weekday(.wide).day().month(.wide)), workouts: workouts,
                       today: calendar.isDate(date, inSameDayAs: now)))
    }
    while cells.count % 7 != 0 { cells.append(nil) }
    return Month(id: first, title: first.formatted(style.month(.wide).year()),
                 count: total == 0 ? "No workouts" : Plural.count(total, "workout", "workouts"), cells: cells)
  }

  /// "M T W T F S S", from the calendar's first weekday.
  static func weekdays(_ calendar: Calendar = .current) -> [String] {
    let names = calendar.veryShortStandaloneWeekdaySymbols
    return (0..<7).map { names[($0 + calendar.firstWeekday - 1) % 7] }
  }

  /// A choice for a day with several workouts: "18:05 · 7 sets".
  static func choice(_ workout: TrainingDay, locale: Locale = .current, timeZone: TimeZone = .current) -> String {
    let sets = Plural.count(workout.sets, "set", "sets")
    guard let at = Timestamp.date(workout.startedAt) else { return sets }
    return "\(at.formatted(Date.FormatStyle(locale: locale, timeZone: timeZone).hour().minute())) · \(sets)"
  }

  // MARK: - exercises

  static func name(_ slug: String, _ coresName: String) -> String { Exercise(rawValue: slug)?.spokenName ?? coresName }

  /// "57 workouts · last Fri 18 Dec".
  static func subtitle(_ exercise: ProgressExercise, now: Date = .now, locale: Locale = .current,
                       timeZone: TimeZone = .current) -> String {
    let last = HistoryDisplay.day(exercise.lastAt, now: now, locale: locale, timeZone: timeZone)
    return "\(Plural.count(exercise.sessions, "workout", "workouts")) · last \(last)"
  }

  static func title(_ metric: ProgressMetric, category: String) -> String {
    switch metric {
    case .weight: category == "bodyweight" ? "Most added weight" : "Heaviest weight"
    case .oneRepMax: "One rep max (est.)"
    case .setVolume: "Best set volume"
    case .volume: "Workout volume"
    case .reps: "Most reps"
    case .distance: "Longest distance"
    case .duration: "Longest time"
    }
  }

  /// "70 kg", "+25 kg", "12 reps", "40 m", "1:15".
  static func value(_ value: Double, _ metric: ProgressMetric, category: String) -> String {
    switch metric {
    case .weight: "\(category == "bodyweight" ? "+" : "")\(Kilos.text(value)) kg"
    case .oneRepMax, .setVolume, .volume: "\(Kilos.text(value)) kg"
    case .reps: Plural.count(Int(value), "rep", "reps")
    case .distance: "\(Kilos.text(value)) m"
    case .duration: value < 60 ? "\(Int(value.rounded())) s" : Durations.text(value)
    }
  }

  struct Tile: Equatable, Identifiable {
    var id: ProgressMetric
    var title: String
    var value: String
    /// "70 kg × 5 · Tue 3 Nov": the set where the value doesn't say it, and the day.
    var detail: String
  }

  static func tiles(_ progress: ExerciseProgress, now: Date = .now, locale: Locale = .current,
                    timeZone: TimeZone = .current) -> [Tile] {
    progress.records.map { record in
      let day = HistoryDisplay.day(record.at, now: now, locale: locale, timeZone: timeZone)
      var set: String?
      if [.weight, .oneRepMax, .setVolume].contains(record.metric), let kg = record.weightKg, let reps = record.reps,
         reps > 0, !progress.perSide {  // a one-arm set's reps are both arms' together
        set = "\(Kilos.text(kg)) kg × \(reps)"
      }
      return Tile(id: record.metric, title: title(record.metric, category: progress.category),
                  value: value(record.value, record.metric, category: progress.category),
                  detail: [set, day].compactMap { $0 }.joined(separator: " · "))
    }
  }

  // MARK: - muscles

  /// One muscle's sets in the shown week.
  struct MuscleRow: Equatable, Identifiable {
    /// Free Exercise DB's name, which core sends.
    var id: String
    var name: String
    var sets: Double
    /// The mean of the weeks before the shown one; nil without any.
    var usual: Double?
    /// "Bench press 3", the most first.
    var exercises: [String]
  }

  struct MuscleWeek: Equatable {
    /// "This week", "Last week", "7 – 13 Dec".
    var title: String
    var rows: [MuscleRow]
    /// What a full bar stands for.
    var most: Double
    /// Workouts before this week: an earlier one can be shown.
    var hasEarlier: Bool
  }

  /// The weeks a usual one is the mean of.
  static let usualWeeks = 8

  /// From the shoulders down, always in this order, so that a muscle keeps its place from week to week.
  private static let muscles: [(id: String, name: String)] = [
    ("neck", "Neck"), ("shoulders", "Shoulders"), ("traps", "Traps"), ("chest", "Chest"), ("middle back", "Upper back"),
    ("lats", "Lats"), ("lower back", "Lower back"), ("biceps", "Biceps"), ("triceps", "Triceps"),
    ("forearms", "Forearms"), ("abdominals", "Abs"), ("glutes", "Glutes"), ("quadriceps", "Quads"),
    ("hamstrings", "Hamstrings"), ("adductors", "Inner thighs"), ("abductors", "Outer hips"), ("calves", "Calves"),
  ]

  static func muscle(_ id: String) -> String { muscles.first { $0.id == id }?.name ?? id.capitalized }

  /// The week `back` weeks ago: every muscle trained then or in the weeks its usual number comes from.
  static func week(_ sets: MuscleSets, back: Int, now: Date = .now, calendar: Calendar = .current,
                   locale: Locale = .current) -> MuscleWeek {
    let this = calendar.dateInterval(of: .weekOfYear, for: now)!.start
    func start(_ weeksBack: Int) -> Date { calendar.date(byAdding: .weekOfYear, value: -weeksBack, to: this)! }
    // Each week's sets by exercise, by its first day.
    var weeks: [Date: [String: Int]] = [:]
    for workout in sets.workouts {
      guard let at = Timestamp.date(workout.startedAt),
            let week = calendar.dateInterval(of: .weekOfYear, for: at)?.start else { continue }
      weeks[week, default: [:]].merge(workout.sets, uniquingKeysWith: +)
    }
    let shown = start(back), first = weeks.keys.min()
    let before = (1...usualWeeks).map { start(back + $0) }.filter { day in first.map { day >= $0 } ?? false }

    func count(_ muscle: String, _ week: Date) -> [(slug: String, sets: Double)] {
      (weeks[week] ?? [:]).compactMap { slug, n in
        guard let exercise = sets.exercises[slug] else { return nil }
        if exercise.primary.contains(muscle) { return (slug, Double(n)) }
        return exercise.secondary.contains(muscle) ? (slug, Double(n) / 2) : nil
      }
    }
    func total(_ muscle: String, _ week: Date) -> Double { count(muscle, week).reduce(0) { $0 + $1.sets } }

    let known = muscles.map(\.id)
    let others = Set(sets.exercises.values.flatMap { $0.primary + $0.secondary }).subtracting(known).sorted()
    let rows: [MuscleRow] = (known + others).compactMap { id in
      let parts = count(id, shown)
      let usual = before.isEmpty ? nil : before.reduce(0) { $0 + total(id, $1) } / Double(before.count)
      guard !parts.isEmpty || (usual ?? 0) > 0 else { return nil }
      let listed = parts.map { (name: name($0.slug, sets.exercises[$0.slug]!.name), sets: $0.sets) }
        .sorted { ($1.sets, $0.name) < ($0.sets, $1.name) }
      return MuscleRow(id: id, name: muscle(id), sets: parts.reduce(0) { $0 + $1.sets }, usual: usual,
                       exercises: listed.map { "\($0.name) \(halves($0.sets))" })
    }
    return MuscleWeek(title: title(shown, back, calendar, locale), rows: rows,
                      most: max(1, rows.map { max($0.sets, $0.usual ?? 0) }.max() ?? 1),
                      hasEarlier: first.map { $0 < shown } ?? false)
  }

  private static func title(_ first: Date, _ back: Int, _ calendar: Calendar, _ locale: Locale) -> String {
    if back == 0 { return "This week" }
    if back == 1 { return "Last week" }
    let style = Date.FormatStyle(locale: locale, calendar: calendar, timeZone: calendar.timeZone)
    let last = calendar.date(byAdding: .day, value: 6, to: first)!
    let sameMonth = calendar.isDate(first, equalTo: last, toGranularity: .month)
    let from = first.formatted(sameMonth ? style.day() : style.day().month(.abbreviated))
    return "\(from) – \(last.formatted(style.day().month(.abbreviated)))"
  }

  /// To the nearest half: "3", "4½", "½".
  static func halves(_ value: Double) -> String {
    let twice = Int((value * 2).rounded())
    let whole = twice / 2
    if twice % 2 == 0 { return "\(whole)" }
    return whole == 0 ? "½" : "\(whole)½"
  }

  /// "4½ · usually 6"; only the number in the first week trained.
  static func sets(_ row: MuscleRow) -> String {
    guard let usual = row.usual else { return halves(row.sets) }
    return "\(halves(row.sets)) · usually \(halves(usual))"
  }

  /// "Chest, helped by shoulders and triceps"; nil for an exercise without muscles.
  static func worked(_ progress: ExerciseProgress, locale: Locale = .current) -> String? {
    guard !progress.primary.isEmpty else { return nil }
    func list(_ ids: [String]) -> String {
      ids.map { muscle($0).lowercased() }.formatted(.list(type: .and).locale(locale))
    }
    let main = list(progress.primary)
    let helped = progress.secondary.isEmpty ? "" : ", helped by \(list(progress.secondary))"
    return "\(main.prefix(1).uppercased())\(main.dropFirst())\(helped)"
  }

  // MARK: - chart

  struct Dot: Equatable, Identifiable {
    var id: String
    var at: Date
    var value: Double
    /// The line it is on: a new one starts after a break (`longBreak`), which a line across would fill with a trend
    /// nobody trained.
    var run = 0
    /// The only dot of its line, which would not show without its mark.
    var alone = false
  }

  static let longBreak: TimeInterval = 90 * 86_400

  static func name(_ span: ProgressFeature.Span) -> String {
    switch span {
    case .quarter: "3 months"
    case .year: "1 year"
    case .all: "All"
    }
  }

  /// The workouts in the span that have the metric, oldest first.
  static func dots(_ progress: ExerciseProgress, _ metric: ProgressMetric, _ span: ProgressFeature.Span,
                   now: Date = .now, calendar: Calendar = .current) -> [Dot] {
    let from: Date? = switch span {
    case .quarter: calendar.date(byAdding: .month, value: -3, to: now)
    case .year: calendar.date(byAdding: .year, value: -1, to: now)
    case .all: nil
    }
    var dots: [Dot] = []
    for point in progress.points {
      guard let value = point.values[metric], let at = Timestamp.date(point.at), from.map({ at >= $0 }) ?? true else {
        continue
      }
      let run = dots.last.map { at.timeIntervalSince($0.at) > longBreak ? $0.run + 1 : $0.run } ?? 0
      dots.append(Dot(id: point.sessionId, at: at, value: value, run: run))
    }
    let sizes = Dictionary(grouping: dots, by: \.run).mapValues(\.count)
    for i in dots.indices { dots[i].alone = sizes[dots[i].run] == 1 }
    return dots
  }

  /// The dot nearest to where the finger is.
  static func nearest(_ dots: [Dot], to date: Date) -> Dot? {
    dots.min { abs($0.at.timeIntervalSince(date)) < abs($1.at.timeIntervalSince(date)) }
  }
}
