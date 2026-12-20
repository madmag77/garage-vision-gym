#if DEBUG
import Foundation

/// Snapshots for the tests and for the app's demo mode (Demo.swift). Debug builds only.
///
/// The workout: squats, started 32 minutes before `serverTime`; sets 1 and 2 saved at 100 kg × 8.
enum Samples {
  static let serverTime = "2026-11-21T18:30:00.000Z"
  static let startedAt = "2026-11-21T17:58:00.000Z"
  static let squat = CurrentExercise(slug: "squat", name: "Squat", category: "barbell", views: "3d", perSide: false,
                                     blockId: "b1")

  static let row = CurrentExercise(slug: "dumbbell_row", name: "Dumbbell row", category: "dumbbell", views: "3d",
                                   perSide: true, blockId: "b2")
  static let rowCoaching = CoachingView(
    cues: ["Shoulders level: no twist at the top", "Eyes 1 m ahead, flat back", "1 s up, squeeze, 2 s down",
           "Elbow to your back pocket"],
    targets: [:])

  static func idle(serverTime: String = serverTime) -> LiveState {
    LiveState(state: .idle, serverTime: serverTime, session: nil, exercise: nil, sets: [], next: nil,
              lastSession: nil, restSince: nil, lastRepT: nil, notice: nil, vision: vision(), version: "test",
              dbOk: true, dbProblem: nil)
  }

  /// A workout with no exercise chosen yet.
  static func watching() -> LiveState {
    var live = idle()
    live.state = .watching
    live.session = SessionRef(id: "w1", startedAt: startedAt)
    return live
  }

  /// Squats chosen, no set yet: set 1 next, at `nextKg`.
  static func active(nextKg: Double? = 100) -> LiveState {
    var live = watching()
    live.state = .active
    live.exercise = squat
    live.next = NextSet(position: 1, weightKg: nextKg, weightSource: "auto")
    live.lastSession = LastSessionView(startedAt: "2026-11-20T18:00:00.000Z",
                                       sets: (1...3).map { PastSet(position: $0, weightKg: 100, reps: 8, repsBySide: nil) })
    return live
  }

  static func savedSet(_ position: Int, kg: Double? = 100, reps: Int = 8, source: String = "auto") -> SetView {
    SetView(id: "s\(position)", position: position, weightKg: kg, weightSource: source, reps: reps, partialReps: 0,
            repsBySide: nil, startedAt: "2026-11-21T18:0\(position):00.000Z",
            endedAt: "2026-11-21T18:0\(position):40.000Z", open: false)
  }

  /// Set 3 in progress: `reps` reps at 100 kg.
  static func setInProgress(reps: Int = 6) -> LiveState {
    var live = active()
    live.state = .set
    live.next = nil
    live.sets = [savedSet(1), savedSet(2),
                 SetView(id: "s3", position: 3, weightKg: 100, weightSource: "auto", reps: reps, partialReps: 0,
                         repsBySide: nil, startedAt: "2026-11-21T18:29:30.000Z", endedAt: nil, open: true)]
    return live
  }

  /// Sets 1–3 saved, resting for 1:48; set 4 next at 102.5 kg, set by voice.
  static func resting() -> LiveState {
    var live = active()
    live.sets = [savedSet(1), savedSet(2), savedSet(3)]
    live.next = NextSet(position: 4, weightKg: 102.5, weightSource: "voice")
    live.restSince = "2026-11-21T18:28:12.000Z"
    return live
  }

  /// Dumbbell rows, sets 1–3 saved at 35 kg (L 6 · R 7 each), resting for 1:48; the exercise's cues and set 3's
  /// summary (the 2026-11-23 form review's set 3: lowered too fast, torso lifting).
  static func restingRow() -> LiveState {
    var live = resting()
    live.exercise = row
    live.lastSession = nil
    live.sets = (1...3).map { position in
      var set = savedSet(position, kg: 35, reps: 13)
      set.repsBySide = Sides(left: 6, right: 7)
      return set
    }
    live.next = NextSet(position: 4, weightKg: 35, weightSource: "auto")
    live.coaching = rowCoaching
    live.lastSet = LastSetView(
      position: 3, weightKg: 35, reps: 13, repsBySide: Sides(left: 6, right: 7),
      checks: [
        CheckSummary(key: "lowering", label: "Lowering", unit: "s", digits: 1, value: 0.8,
                     aim: CheckAim(max: nil, min: 1.5), missed: 13, measured: 13,
                     worst: WorstRep(rep: 9, value: 0.5)),
        CheckSummary(key: "torso_rise", label: "Torso rise", unit: "°", digits: 0, value: 12,
                     aim: CheckAim(max: 6, min: nil), missed: 11, measured: 13,
                     worst: WorstRep(rep: 12, value: 19)),
      ],
      good: false, headline: "Lowered too fast on all 13 reps. Torso lifted on 11.")
    return live
  }

  // Manual exercises (spec 2026-12-08 §2): farmer's walks (dumbbell, metres) and pull-ups (bodyweight, reps).
  static let walk = CurrentExercise(slug: "farmers_walk", name: "Farmer's walk", category: "dumbbell", views: nil,
                                    perSide: false, blockId: "b3", measure: .distance, manual: true)
  static let pullup = CurrentExercise(slug: "pullup", name: "Pull-up", category: "bodyweight", views: nil,
                                      perSide: false, blockId: "b4", measure: .reps, manual: true)

  /// A saved manual set "m<position>": `distance` metres, `seconds` or `reps`, at `kg`.
  static func manualSet(_ position: Int, kg: Double? = 60, distance: Double? = nil, seconds: Double? = nil,
                        reps: Int = 0) -> SetView {
    SetView(id: "m\(position)", position: position, weightKg: kg, weightSource: "auto", reps: reps, partialReps: 0,
            repsBySide: nil, startedAt: "2026-11-21T18:2\(position):00.000Z",
            endedAt: "2026-11-21T18:2\(position):45.000Z", open: false, distanceM: distance, durationS: seconds)
  }

  /// Farmer's walks: set 1 saved (40 m at 60 kg), resting; set 2 next at 60 kg.
  static func walkResting() -> LiveState {
    var live = watching()
    live.state = .active
    live.exercise = walk
    live.sets = [manualSet(1, distance: 40)]
    live.next = NextSet(position: 2, weightKg: 60, weightSource: "auto")
    live.restSince = "2026-11-21T18:28:12.000Z"
    return live
  }

  /// Set 2 of farmer's walks in progress since 18:29:18 (42 s before `serverTime`), at 60 kg.
  static func walkInProgress() -> LiveState {
    var live = walkResting()
    live.state = .set
    live.next = nil
    live.restSince = nil
    live.sets.append(SetView(id: "m2", position: 2, weightKg: 60, weightSource: "auto", reps: 0, partialReps: 0,
                             repsBySide: nil, startedAt: "2026-11-21T18:29:18.000Z", endedAt: nil, open: true))
    return live
  }

  /// Set 2 ended: core saved it with its default number, the last set's 40 m. Resting; set 3 next.
  static func walkSaved() -> LiveState {
    var live = walkResting()
    live.sets.append(manualSet(2, distance: 40))
    live.next = NextSet(position: 3, weightKg: 60, weightSource: "auto")
    live.restSince = serverTime
    return live
  }

  /// Pull-ups chosen, nothing done: no weight (none added).
  static func pullupReady() -> LiveState {
    var live = watching()
    live.state = .active
    live.exercise = pullup
    live.next = NextSet(position: 1, weightKg: nil, weightSource: "auto")
    return live
  }

  /// GET /sessions/w1 (open): squats (8 and 7 reps at 100 kg, the second with a clip), farmer's walks (40 m with a
  /// clip, 35 m, both at 60 kg), side plank (45 s, no weight).
  static func detail() -> SessionDetail {
    SessionDetail(id: "w1", startedAt: startedAt, endedAt: nil, status: "open", blocks: [
      .init(id: "b1", exerciseSlug: "squat", exerciseName: "Squat", perSide: false, measure: .reps, sets: [
        .init(id: "s1", position: 1, weightKg: 100, reps: 8),
        .init(id: "s2", position: 2, weightKg: 100, reps: 7, recordings: [.init(id: "r1")]),
      ]),
      .init(id: "b3", exerciseSlug: "farmers_walk", exerciseName: "Farmer's walk", perSide: false,
            measure: .distance, sets: [
              .init(id: "m1", position: 1, weightKg: 60, distanceM: 40, recordings: [.init(id: "r2")]),
              .init(id: "m2", position: 2, weightKg: 60, distanceM: 35),
            ]),
      .init(id: "b5", exerciseSlug: "side_plank", exerciseName: "Side plank", perSide: false, measure: .time, sets: [
        .init(id: "p1", position: 1, durationS: 45),
      ]),
    ])
  }

  /// GET /progress/days: three workouts in November 2026, two of them on the 20th, and one in September.
  static func trainingDays() -> [TrainingDay] {
    [
      TrainingDay(sessionId: "d", startedAt: "2026-11-20T18:05:00.000Z", sets: 7),
      TrainingDay(sessionId: "c", startedAt: "2026-11-20T08:00:00.000Z", sets: 4),
      TrainingDay(sessionId: "b", startedAt: "2026-11-02T18:00:00.000Z", sets: 12),
      TrainingDay(sessionId: "a", startedAt: "2026-09-30T18:00:00.000Z", sets: 9),
    ]
  }

  /// GET /progress/muscles: the week of 16 November 2026 (benches and squats), the one before (benches), and one in
  /// September.
  static func muscleSets() -> MuscleSets {
    MuscleSets(
      exercises: [
        "bench_press": .init(name: "Bench press", primary: ["chest"], secondary: ["shoulders", "triceps"]),
        "dip": .init(name: "Dip", primary: ["triceps"], secondary: ["chest", "shoulders"]),
        "squat": .init(name: "Squat", primary: ["quadriceps"], secondary: ["calves", "glutes"]),
      ],
      workouts: [
        .init(sessionId: "a", startedAt: "2026-09-30T18:00:00.000Z", sets: ["squat": 8]),
        .init(sessionId: "b", startedAt: "2026-11-11T18:00:00.000Z", sets: ["bench_press": 4]),
        .init(sessionId: "c", startedAt: "2026-11-16T08:00:00.000Z", sets: ["bench_press": 3, "dip": 3]),
        .init(sessionId: "d", startedAt: "2026-11-20T18:05:00.000Z", sets: ["squat": 3]),
      ])
  }

  static func progressExercises() -> [ProgressExercise] {
    [
      ProgressExercise(slug: "bench_press", name: "Bench press", category: "barbell", sessions: 4,
                       lastAt: "2026-11-20T18:05:00.000Z"),
      ProgressExercise(slug: "leg_press", name: "Leg press", category: "machine", sessions: 1,
                       lastAt: "2025-11-02T10:00:00.000Z"),
    ]
  }

  /// GET /progress/exercises/bench_press: four workouts, the best in September; none of 1-12 reps in the first.
  static func benchProgress() -> ExerciseProgress {
    func point(_ id: String, _ at: String, _ kg: Double, _ rm: Double?, _ set: Double, _ all: Double)
      -> ExerciseProgress.Point {
      var values: [ProgressMetric: Double] = [.weight: kg, .setVolume: set, .volume: all]
      values[.oneRepMax] = rm
      return .init(sessionId: id, at: at, values: values)
    }
    return ExerciseProgress(
      slug: "bench_press", name: "Bench press", category: "barbell",
      metrics: [.weight, .oneRepMax, .setVolume, .volume],
      points: [
        point("z", "2025-10-01T18:00:00.000Z", 50, nil, 750, 1500),
        point("a", "2026-09-30T18:00:00.000Z", 70, 81.7, 480, 1400),
        point("b", "2026-11-02T18:00:00.000Z", 62.5, 79.2, 500, 1620),
        point("d", "2026-11-20T18:05:00.000Z", 70, 81.7, 560, 1580),
      ],
      records: [
        .init(metric: .weight, value: 70, sessionId: "a", at: "2026-09-30T18:00:00.000Z", weightKg: 70, reps: 5),
        .init(metric: .oneRepMax, value: 81.7, sessionId: "a", at: "2026-09-30T18:00:00.000Z", weightKg: 70, reps: 5),
        .init(metric: .setVolume, value: 750, sessionId: "z", at: "2025-10-01T18:00:00.000Z", weightKg: 50, reps: 15),
        .init(metric: .volume, value: 1620, sessionId: "b", at: "2026-11-02T18:00:00.000Z"),
      ],
      primary: ["chest"], secondary: ["shoulders", "triceps"], cues: ["Shoulder blades together and down"],
      guide: ["Lie back on a flat bench and hold the bar over you, your arms locked.",
              "Breathe in and lower the bar slowly until it touches the middle of your chest.",
              "Push it back up as you breathe out."])
  }

  static func vision() -> VisionStatus {
    VisionStatus(connected: true, mode: nil, exercise: nil, cameras: [:], warning: nil)
  }
}
#endif
