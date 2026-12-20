import Foundation

/// GET /healthz (app.py). Only `ok` and `version` are read: together they say "this is a gym server".
struct Health: Decodable, Equatable, Sendable {
  var ok: Bool
  var version: String
}

/// POST /sessions: the snapshot, and whether this call created the workout (201) or found one running (200).
struct StartResult: Equatable, Sendable {
  var state: LiveState
  var created: Bool
}

/// `ended_session` in the answer to POST /sessions/current/end (service.py `Core.end_session`).
struct EndedSession: Decodable, Equatable, Sendable {
  var id: String
  var startedAt: String?
  var endedAt: String?
  var endedReason: String?

  enum CodingKeys: String, CodingKey {
    case id
    case startedAt = "started_at"
    case endedAt = "ended_at"
    case endedReason = "ended_reason"
  }
}

/// POST /sessions/current/end answers with the idle snapshot plus `ended_session`.
struct EndResult: Equatable, Sendable {
  var state: LiveState
  var ended: EndedSession
}

/// One row of GET /sessions (history.py `list_sessions`).
struct SessionSummary: Decodable, Equatable, Sendable {
  var id: String
  var startedAt: String?
  var endedAt: String?
  var status: String
  var endedReason: String?
  var exercises: [String]
  var sets: Int

  enum CodingKeys: String, CodingKey {
    case id
    case startedAt = "started_at"
    case endedAt = "ended_at"
    case status
    case endedReason = "ended_reason"
    case exercises, sets
  }
}

/// GET /sessions/{id} (history.py `session_detail`), and the answer to every correction: the session's blocks and
/// sets. Fields a core before manual exercises doesn't send read as their defaults.
struct SessionDetail: Decodable, Equatable, Sendable {
  /// One camera's clip part of a set; `deletedAt` once the retention job removed the file.
  struct Recording: Decodable, Equatable, Sendable {
    var id: String
    var deletedAt: String?

    enum CodingKeys: String, CodingKey {
      case id
      case deletedAt = "deleted_at"
    }
  }

  struct SetRow: Decodable, Equatable, Sendable {
    var id: String
    var position: Int = 0
    var weightKg: Double? = nil
    var reps: Int = 0
    var repsBySide: Sides? = nil
    var distanceM: Double? = nil
    var durationS: Double? = nil
    var recordings: [Recording] = []
    /// The heart rate when the set began, its average and maximum (heart-rate spec §2); nil without them.
    var hrStart: Int? = nil
    var hrAvg: Int? = nil
    var hrMax: Int? = nil

    enum CodingKeys: String, CodingKey {
      case id, position
      case weightKg = "weight_kg"
      case reps
      case repsBySide = "reps_by_side"
      case distanceM = "distance_m"
      case durationS = "duration_s"
      case recordings
      case hrStart = "hr_start"
      case hrAvg = "hr_avg"
      case hrMax = "hr_max"
    }

    /// History's second line: "♥ 142 · max 158"; nil without the numbers.
    var heartRateLine: String? { HeartRates.set(avg: hrAvg, max: hrMax) }

    /// A clip still on the box: 🎥 in History.
    var hasClip: Bool { recordings.contains { $0.deletedAt == nil } }
  }

  struct Block: Decodable, Equatable, Sendable {
    var id: String = ""
    var exerciseSlug: String
    var exerciseName: String = ""
    var perSide: Bool = false
    var measure: Measure = .reps
    var sets: [SetRow]

    enum CodingKeys: String, CodingKey {
      case id
      case exerciseSlug = "exercise_slug"
      case exerciseName = "exercise_name"
      case perSide = "per_side"
      case measure, sets
    }
  }

  var id: String
  var startedAt: String?
  var endedAt: String?
  /// "open" for the workout in progress, else "ended".
  var status: String = "ended"
  var blocks: [Block]

  enum CodingKeys: String, CodingKey {
    case id
    case startedAt = "started_at"
    case endedAt = "ended_at"
    case status, blocks
  }

  var isLive: Bool { status == "open" }
  /// Different exercises done: blocks with at least one set (an exercise picked twice counts once).
  var exerciseCount: Int { Set(blocks.filter { !$0.sets.isEmpty }.map(\.exerciseSlug)).count }
  var setCount: Int { blocks.reduce(0) { $0 + $1.sets.count } }
}

extension SessionDetail {
  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    id = try c.decode(String.self, forKey: .id)
    startedAt = try c.decodeIfPresent(String.self, forKey: .startedAt)
    endedAt = try c.decodeIfPresent(String.self, forKey: .endedAt)
    status = try c.decodeIfPresent(String.self, forKey: .status) ?? "ended"
    blocks = try c.decode([Block].self, forKey: .blocks)
  }
}

extension SessionDetail.Block {
  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    id = try c.decodeIfPresent(String.self, forKey: .id) ?? ""
    exerciseSlug = try c.decode(String.self, forKey: .exerciseSlug)
    exerciseName = try c.decodeIfPresent(String.self, forKey: .exerciseName) ?? ""
    perSide = try c.decodeIfPresent(Bool.self, forKey: .perSide) ?? false
    measure = try c.decodeIfPresent(Measure.self, forKey: .measure) ?? .reps
    sets = try c.decode([SessionDetail.SetRow].self, forKey: .sets)
  }
}

extension SessionDetail.SetRow {
  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    id = try c.decode(String.self, forKey: .id)
    position = try c.decodeIfPresent(Int.self, forKey: .position) ?? 0
    weightKg = try c.decodeIfPresent(Double.self, forKey: .weightKg)
    reps = try c.decodeIfPresent(Int.self, forKey: .reps) ?? 0
    repsBySide = try c.decodeIfPresent(Sides.self, forKey: .repsBySide)
    distanceM = try c.decodeIfPresent(Double.self, forKey: .distanceM)
    durationS = try c.decodeIfPresent(Double.self, forKey: .durationS)
    recordings = try c.decodeIfPresent([SessionDetail.Recording].self, forKey: .recordings) ?? []
    hrStart = try c.decodeIfPresent(Int.self, forKey: .hrStart)
    hrAvg = try c.decodeIfPresent(Int.self, forKey: .hrAvg)
    hrMax = try c.decodeIfPresent(Int.self, forKey: .hrMax)
  }

  /// "8 reps · 100 kg", "40 m · 60 kg", "45 s" (SetText).
  func text(_ measure: Measure, category: String) -> String {
    SetText.text(measure, category: category, reps: reps, repsBySide: repsBySide, distanceM: distanceM,
                 durationS: durationS, weightKg: weightKg)
  }
}

/// One row of GET /progress/days (progress.py `days`): a workout with a finished set.
struct TrainingDay: Decodable, Equatable, Sendable {
  var sessionId: String
  var startedAt: String
  var sets: Int

  enum CodingKeys: String, CodingKey {
    case sessionId = "session_id"
    case startedAt = "started_at"
    case sets
  }
}

/// One row of GET /progress/exercises: an exercise with finished sets.
struct ProgressExercise: Decodable, Equatable, Sendable {
  var slug: String
  var name: String
  var category: String
  var sessions: Int
  var lastAt: String?

  enum CodingKeys: String, CodingKey {
    case slug, name, category, sessions
    case lastAt = "last_at"
  }
}

/// What a progress chart can show (progress.py `METRICS`).
enum ProgressMetric: String, Decodable, Equatable, Sendable {
  case weight = "weight_kg"
  case oneRepMax = "e1rm_kg"
  case setVolume = "set_volume_kg"
  case volume = "volume_kg"
  case reps
  case distance = "distance_m"
  case duration = "duration_s"
}

/// GET /progress/exercises/{slug}: one exercise's numbers, a point a workout (oldest first), and its records. A metric
/// this app doesn't know is left out.
struct ExerciseProgress: Equatable, Sendable {
  struct Point: Equatable, Sendable {
    var sessionId: String
    var at: String
    var values: [ProgressMetric: Double]
  }

  struct Record: Equatable, Sendable {
    var metric: ProgressMetric
    var value: Double
    var sessionId: String
    var at: String
    /// The set that holds it; nil for a workout's volume.
    var weightKg: Double? = nil
    var reps: Int? = nil
  }

  var slug: String
  var name: String
  var category: String
  var perSide = false
  var metrics: [ProgressMetric]
  var points: [Point]
  var records: [Record]
  /// The muscles it works, mainly and as helpers; the lifter's cues; how to do it, step by step.
  var primary: [String] = []
  var secondary: [String] = []
  var cues: [String] = []
  var guide: [String] = []
}

/// GET /progress/muscles: every workout's sets by exercise without warm-ups, oldest first, and the exercises' muscles.
struct MuscleSets: Decodable, Equatable, Sendable {
  struct Exercise: Decodable, Equatable, Sendable {
    var name: String
    var primary: [String]
    var secondary: [String]
  }

  struct Workout: Decodable, Equatable, Sendable {
    var sessionId: String
    var startedAt: String
    /// Sets by exercise slug.
    var sets: [String: Int]

    enum CodingKeys: String, CodingKey {
      case sessionId = "session_id"
      case startedAt = "started_at"
      case sets
    }
  }

  var exercises: [String: Exercise]
  var workouts: [Workout]
}

extension ExerciseProgress: Decodable {
  private enum CodingKeys: String, CodingKey {
    case slug, name, category, metrics, points, records, primary, secondary, cues, guide
    case perSide = "per_side"
  }

  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    slug = try c.decode(String.self, forKey: .slug)
    name = try c.decode(String.self, forKey: .name)
    category = try c.decode(String.self, forKey: .category)
    perSide = try c.decodeIfPresent(Bool.self, forKey: .perSide) ?? false
    metrics = try c.decode([String].self, forKey: .metrics).compactMap(ProgressMetric.init)
    points = try c.decode([Point].self, forKey: .points)
    records = try c.decode([AnyRecord].self, forKey: .records).compactMap(\.known)
    primary = try c.decodeIfPresent([String].self, forKey: .primary) ?? []
    secondary = try c.decodeIfPresent([String].self, forKey: .secondary) ?? []
    cues = try c.decodeIfPresent([String].self, forKey: .cues) ?? []
    guide = try c.decodeIfPresent([String].self, forKey: .guide) ?? []
  }

  private struct AnyRecord: Decodable {
    var known: Record?

    enum CodingKeys: String, CodingKey {
      case metric, value, at, reps
      case sessionId = "session_id"
      case weightKg = "weight_kg"
    }

    init(from decoder: Decoder) throws {
      let c = try decoder.container(keyedBy: CodingKeys.self)
      guard let metric = ProgressMetric(rawValue: try c.decode(String.self, forKey: .metric)) else { return }
      known = Record(metric: metric, value: try c.decode(Double.self, forKey: .value),
                     sessionId: try c.decode(String.self, forKey: .sessionId), at: try c.decode(String.self, forKey: .at),
                     weightKg: try c.decodeIfPresent(Double.self, forKey: .weightKg),
                     reps: try c.decodeIfPresent(Int.self, forKey: .reps))
    }
  }
}

extension ExerciseProgress.Point: Decodable {
  private struct Key: CodingKey {
    var stringValue: String
    var intValue: Int? { nil }
    init(stringValue: String) { self.stringValue = stringValue }
    init?(intValue: Int) { nil }
  }

  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: Key.self)
    sessionId = try c.decode(String.self, forKey: Key(stringValue: "session_id"))
    at = try c.decode(String.self, forKey: Key(stringValue: "at"))
    values = [:]
    for key in c.allKeys {
      guard let metric = ProgressMetric(rawValue: key.stringValue) else { continue }
      values[metric] = try c.decodeIfPresent(Double.self, forKey: key)
    }
  }
}
