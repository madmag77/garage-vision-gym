import Foundation

/// Core's exercise slugs (vision/src/gymvision/exercises.yaml). ExerciseTests fails if the two differ.
///
/// The App Intents conformance, with what Siri hears for each, is in ExerciseAppEnum.swift (compiled into the app and
/// the tests; it imports AppIntents, which reads those names at build time, so they must be literals there).
enum Exercise: String, CaseIterable, Equatable, Sendable {
  case squat
  case deadlift
  case romanianDeadlift = "romanian_deadlift"
  case benchPress = "bench_press"
  case overheadPress = "overhead_press"
  case dumbbellRow = "dumbbell_row"
  case chestFly = "chest_fly"
  case curl
  case farmersWalk = "farmers_walk"
  case deadBug = "dead_bug"
  case dragonFlag = "dragon_flag"
  case sidePlank = "side_plank"
  case pullup

  /// What Siri says and the app shows: the first of the names Siri hears (ExerciseAppEnum.swift).
  var spokenName: String {
    switch self {
    case .squat: "Squats"
    case .deadlift: "Deadlifts"
    case .romanianDeadlift: "Romanian deadlifts"
    case .benchPress: "Bench press"
    case .overheadPress: "Overhead press"
    case .dumbbellRow: "Dumbbell rows"
    case .chestFly: "Chest flys"
    case .curl: "Curls"
    case .farmersWalk: "Farmer's walk"
    case .deadBug: "Dead bugs"
    case .dragonFlag: "Dragon flags"
    case .sidePlank: "Side plank"
    case .pullup: "Pull-ups"
    }
  }

  /// exercises.yaml `measure`: what a set's number is. ExerciseTests checks it, and the three below, against the YAML.
  var measure: Measure {
    switch self {
    case .farmersWalk: .distance
    case .sidePlank: .time
    default: .reps
    }
  }

  /// exercises.yaml `category`: barbell, dumbbell, or bodyweight (no weight, or added weight: "+10 kg").
  var category: String {
    switch self {
    case .squat, .deadlift, .romanianDeadlift, .benchPress, .overheadPress: "barbell"
    case .dumbbellRow, .chestFly, .curl, .farmersWalk: "dumbbell"
    case .deadBug, .dragonFlag, .sidePlank, .pullup: "bodyweight"
    }
  }

  /// `sides: each`: reps per side ("L 6 / R 7").
  var perSide: Bool { self == .dumbbellRow || self == .curl }

  /// No counter in exercises.yaml: the lifter starts and ends the set and its number is typed in.
  var manual: Bool {
    switch self {
    case .farmersWalk, .deadBug, .dragonFlag, .sidePlank, .pullup: true
    default: false
    }
  }

  /// The name in every exercise picker, with a manual exercise's measure: "Farmer's walk · m", "Side plank · s".
  var pickerName: String { manual ? "\(spokenName) · \(measure.unit)" : spokenName }
}
