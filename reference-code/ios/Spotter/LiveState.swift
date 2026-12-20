import Foundation

/// Core's live snapshot, exactly as core sends it: the `state` of a WS /live `{"type":"state"}` message and the body
/// of every `/sessions/current*` answer. Fields and names follow `Workout.view` (core/src/gymcore/workout.py) plus
/// `vision`, `version`, `db_ok` and `db_problem` (`Core.view`, service.py), and the form feedback's `coaching` and
/// `last_set`; the dashboard's `LiveState`
/// (dashboard/src/lib/types.ts) is the same shape. Timestamps stay as core's ISO 8601 strings; `Timestamp` reads them.
struct LiveState: Codable, Equatable, Sendable {
  var state: WorkoutPhase
  var serverTime: String
  var session: SessionRef?
  var exercise: CurrentExercise?
  /// Today's sets of the current exercise, from every block, the open one last.
  var sets: [SetView]
  /// The next set: only while an exercise is chosen and no set is open.
  var next: NextSet?
  var lastSession: LastSessionView?
  /// When the rest began; null while a set is open.
  var restSince: String?
  var lastRepT: Double?
  var notice: Notice?
  var vision: VisionStatus
  var version: String
  var dbOk: Bool
  /// "offline" or "refused" while `db_ok` is false; absent from a core older than it.
  var dbProblem: String?
  /// The current exercise's cues and targets. Absent from a core before form feedback; null without coaching.
  var coaching: CoachingView? = nil
  /// The last set closed in this block against its form checks; null while a set is open, before the block's first
  /// set and for an exercise without checks. Absent from a core before form feedback; nil from one before form checks.
  var lastSet: LastSetView? = nil
  /// The Watch's newest heart-rate reading (heart-rate spec §2): null until the session's first; absent from a core
  /// before it. Shown only while at most 30 s old (`SessionDisplay.heartRate`).
  var heartRate: LiveHeartRate? = nil

  enum CodingKeys: String, CodingKey {
    case state
    case serverTime = "server_time"
    case session, exercise, sets, next
    case lastSession = "last_session"
    case restSince = "rest_since"
    case lastRepT = "last_rep_t"
    case notice, vision, version
    case dbOk = "db_ok"
    case dbProblem = "db_problem"
    case coaching
    case lastSet = "last_set"
    case heartRate = "heart_rate"
  }

  /// The set in progress, if any.
  var openSet: SetView? { sets.last(where: \.open) }
  /// The last set that was saved today for this exercise.
  var lastClosedSet: SetView? { sets.last(where: { !$0.open }) }
}

extension LiveState {
  /// Every field decodes as the synthesized decoder would, except the extras (the two form feedback sections and the
  /// heart rate): one in a shape this app does not know reads as nil instead of failing the whole snapshot.
  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    state = try c.decode(WorkoutPhase.self, forKey: .state)
    serverTime = try c.decode(String.self, forKey: .serverTime)
    session = try c.decodeIfPresent(SessionRef.self, forKey: .session)
    exercise = try c.decodeIfPresent(CurrentExercise.self, forKey: .exercise)
    sets = try c.decode([SetView].self, forKey: .sets)
    next = try c.decodeIfPresent(NextSet.self, forKey: .next)
    lastSession = try c.decodeIfPresent(LastSessionView.self, forKey: .lastSession)
    restSince = try c.decodeIfPresent(String.self, forKey: .restSince)
    lastRepT = try c.decodeIfPresent(Double.self, forKey: .lastRepT)
    notice = try c.decodeIfPresent(Notice.self, forKey: .notice)
    vision = try c.decode(VisionStatus.self, forKey: .vision)
    version = try c.decode(String.self, forKey: .version)
    dbOk = try c.decode(Bool.self, forKey: .dbOk)
    dbProblem = try c.decodeIfPresent(String.self, forKey: .dbProblem)
    coaching = try? c.decodeIfPresent(CoachingView.self, forKey: .coaching)
    lastSet = try? c.decodeIfPresent(LastSetView.self, forKey: .lastSet)
    heartRate = try? c.decodeIfPresent(LiveHeartRate.self, forKey: .heartRate)
  }
}

/// idle: no workout. watching: a workout, no exercise. active: an exercise, no set open. set: a set in progress.
/// `other` is a state a newer core sends that this app doesn't know: it must not fail the whole snapshot, so it
/// decodes and the screens treat it like `watching` (a workout is running, no exercise is set).
enum WorkoutPhase: Codable, Equatable, Sendable {
  case idle, watching, active, set
  case other(String)

  init(from decoder: Decoder) throws {
    let raw = try decoder.singleValueContainer().decode(String.self)
    switch raw {
    case "idle": self = .idle
    case "watching": self = .watching
    case "active": self = .active
    case "set": self = .set
    default: self = .other(raw)
    }
  }

  func encode(to encoder: Encoder) throws {
    var container = encoder.singleValueContainer()
    switch self {
    case .idle: try container.encode("idle")
    case .watching: try container.encode("watching")
    case .active: try container.encode("active")
    case .set: try container.encode("set")
    case let .other(raw): try container.encode(raw)
    }
  }
}

struct SessionRef: Codable, Equatable, Sendable {
  var id: String
  var startedAt: String

  enum CodingKeys: String, CodingKey {
    case id
    case startedAt = "started_at"
  }
}

/// What a set's number is (exercises.yaml `measure`): reps, metres or seconds.
enum Measure: String, Codable, Equatable, Sendable {
  case reps, distance, time

  /// A measure a newer core sends that this app doesn't know reads as reps rather than failing the snapshot.
  init(from decoder: Decoder) throws {
    self = Measure(rawValue: try decoder.singleValueContainer().decode(String.self)) ?? .reps
  }

  /// What a picker writes after a manual exercise's name, and a number's unit: "reps", "m", "s".
  var unit: String {
    switch self {
    case .reps: "reps"
    case .distance: "m"
    case .time: "s"
    }
  }
}

/// `ExerciseInfo.summary()` plus the block's id.
struct CurrentExercise: Codable, Equatable, Sendable {
  var slug: String
  var name: String
  var category: String
  /// "3d" or "side_only"; null for a manual exercise (no counter, nothing for the cameras to fuse).
  var views: String?
  var perSide: Bool
  var blockId: String
  var measure: Measure = .reps
  /// No counter: the lifter starts and ends the set (POST /sessions/current/set/start, …/end) and corrects its number.
  var manual: Bool = false

  enum CodingKeys: String, CodingKey {
    case slug, name, category, views
    case perSide = "per_side"
    case blockId = "block_id"
    case measure, manual
  }
}

extension CurrentExercise {
  /// `measure` and `manual` are absent from a core before manual exercises: a counted exercise of reps.
  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    slug = try c.decode(String.self, forKey: .slug)
    name = try c.decode(String.self, forKey: .name)
    category = try c.decode(String.self, forKey: .category)
    views = try c.decodeIfPresent(String.self, forKey: .views)
    perSide = try c.decode(Bool.self, forKey: .perSide)
    blockId = try c.decode(String.self, forKey: .blockId)
    measure = try c.decodeIfPresent(Measure.self, forKey: .measure) ?? .reps
    manual = try c.decodeIfPresent(Bool.self, forKey: .manual) ?? false
  }
}

struct Sides: Codable, Equatable, Sendable {
  var left: Int
  var right: Int

  init(left: Int, right: Int) {
    self.left = left
    self.right = right
  }

  /// A missing side is 0.
  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    left = try c.decodeIfPresent(Int.self, forKey: .left) ?? 0
    right = try c.decodeIfPresent(Int.self, forKey: .right) ?? 0
  }

  enum CodingKeys: String, CodingKey { case left, right }
}

/// `SetRec.view` in workout.py.
struct SetView: Codable, Equatable, Sendable {
  var id: String
  var position: Int
  var weightKg: Double?
  /// auto | voice | watch | dashboard | edit
  var weightSource: String
  var reps: Int
  var partialReps: Int
  var repsBySide: Sides?
  var startedAt: String?
  var endedAt: String?
  var open: Bool
  /// The heart rate when the set began, its average and maximum (heart-rate spec §2); nil without them.
  var hrStart: Int? = nil
  var hrAvg: Int? = nil
  var hrMax: Int? = nil
  /// A manual set's number when its exercise measures metres or seconds (`reps` is 0 then). Null while it is open.
  var distanceM: Double? = nil
  var durationS: Double? = nil

  enum CodingKeys: String, CodingKey {
    case id, position
    case weightKg = "weight_kg"
    case weightSource = "weight_source"
    case reps
    case partialReps = "partial_reps"
    case repsBySide = "reps_by_side"
    case startedAt = "started_at"
    case endedAt = "ended_at"
    case open
    case distanceM = "distance_m"
    case durationS = "duration_s"
    case hrStart = "hr_start"
    case hrAvg = "hr_avg"
    case hrMax = "hr_max"
  }
}

struct NextSet: Codable, Equatable, Sendable {
  var position: Int
  var weightKg: Double?
  var weightSource: String

  enum CodingKeys: String, CodingKey {
    case position
    case weightKg = "weight_kg"
    case weightSource = "weight_source"
  }
}

struct PastSet: Codable, Equatable, Sendable {
  var position: Int
  var weightKg: Double?
  var reps: Int
  var repsBySide: Sides?
  var distanceM: Double? = nil
  var durationS: Double? = nil

  enum CodingKeys: String, CodingKey {
    case position
    case weightKg = "weight_kg"
    case reps
    case repsBySide = "reps_by_side"
    case distanceM = "distance_m"
    case durationS = "duration_s"
  }
}

struct LastSessionView: Codable, Equatable, Sendable {
  var startedAt: String
  var sets: [PastSet]

  enum CodingKeys: String, CodingKey {
    case startedAt = "started_at"
    case sets
  }
}

/// The live view's `coaching` (`Coaching.view` in coaching.py).
struct CoachingView: Codable, Equatable, Sendable {
  var cues: [String]
  /// Check name -> the number that replaces its aim, in the aim's direction; often empty.
  var targets: [String: Double]
}

/// One form check of the last set (`last_set_summary` in coaching.py): the median over its full reps as core rounded
/// it, the aim, how many reps missed it of how many were measured, and the missed rep furthest from the aim.
struct CheckSummary: Codable, Equatable, Sendable {
  var key: String
  var label: String
  /// "s" or "°".
  var unit: String
  /// Decimals core rounded to.
  var digits: Int
  /// Nil when no rep was measured.
  var value: Double?
  var aim: CheckAim
  var missed: Int
  var measured: Int
  /// Nil when no rep missed, and from a core before 2026-11-28, which did not send it.
  var worst: WorstRep? = nil
}

/// The missed rep furthest from a check's aim: its 1-based place among the set's full reps, and its value as core
/// rounded it (to the check's digits).
struct WorstRep: Codable, Equatable, Sendable {
  var rep: Int
  var value: Double
}

/// Exactly one is set: at most `max`, or at least `min`.
struct CheckAim: Codable, Equatable, Sendable {
  var max: Double?
  var min: Double?
}

/// The live view's `last_set` (`last_set_summary` in coaching.py): one entry per form check of the exercise, in the
/// catalogue's order. A core before form checks sent fixed fields and no `checks`; that shape fails to decode and
/// `LiveState` reads it as nil.
struct LastSetView: Codable, Equatable, Sendable {
  var position: Int
  var weightKg: Double?
  var reps: Int
  var repsBySide: Sides?
  var checks: [CheckSummary]
  /// Nothing missed and something measured: the headline is green.
  var good: Bool
  var headline: String

  enum CodingKeys: String, CodingKey {
    case position
    case weightKg = "weight_kg"
    case reps
    case repsBySide = "reps_by_side"
    case checks, good, headline
  }
}

struct Notice: Codable, Equatable, Sendable {
  var text: String
  var at: String
}

/// The live state's `heart_rate` (`Workout.view` in workout.py).
struct LiveHeartRate: Codable, Equatable, Sendable {
  var bpm: Int
  var at: String
}

struct CameraStatus: Codable, Equatable, Sendable {
  var status: String
  var message: String

  init(status: String, message: String) {
    self.status = status
    self.message = message
  }

  /// A missing status or message is "".
  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    status = try c.decodeIfPresent(String.self, forKey: .status) ?? ""
    message = try c.decodeIfPresent(String.self, forKey: .message) ?? ""
  }

  enum CodingKeys: String, CodingKey { case status, message }
}

/// `VisionLink.status()` in vision_link.py.
struct VisionStatus: Codable, Equatable, Sendable {
  var connected: Bool
  var mode: String?
  var exercise: String?
  var cameras: [String: CameraStatus]
  var warning: String?
}
