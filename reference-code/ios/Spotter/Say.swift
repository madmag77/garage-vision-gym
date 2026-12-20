import Foundation

/// Every sentence Siri speaks (spec §2), and the error table. The app's buttons reuse the error sentences.
enum Say {
  static let workoutStarted = "Workout started."
  static let noSetInProgress = "No set is in progress."
  static let weightOutOfRange = "That weight is out of range."
  static let noWorkout = "No workout is running. Say 'Spotter start a workout' first."
  static let unreachable = "I can't reach the gym server."
  static let notConnected = "Spotter isn't connected. Open the app to set it up."
  static let serverProblem = "The gym server has a problem right now."
  static let didntWork = "That didn't work."
  static let chooseExerciseFirst = "Choose an exercise first."
  /// Start set for an exercise the cameras count.
  static let setStartsItself = "No need: the set starts with your first rep."
  /// Core's `detail` is spoken when it is at most this long.
  static let maxDetailLength = 120

  /// "1 kilo", "100 kilos", "102.5 kilos".
  static func kilos(_ kg: Double) -> String {
    let text = Kilos.text(kg)
    return "\(text) \(text == "1" ? "kilo" : "kilos")"
  }

  /// With no minutes yet, or none known, it "just started".
  static func alreadyRunning(minutes: Int?) -> String {
    guard let minutes, minutes > 0 else { return "Your workout is already running; it just started." }
    return "Your workout is already running, \(Plural.count(minutes, "minute", "minutes")) in."
  }

  /// "Squats. Set 3 at 100 kilos.", or "Squats." when there is no next set or it has no weight.
  static func exerciseChosen(_ exercise: Exercise, next: NextSet?) -> String {
    guard let next, let kg = next.weightKg else { return "\(exercise.spokenName)." }
    return "\(exercise.spokenName). Set \(next.position) at \(kilos(kg))."
  }

  static func setSaved(position: Int, reps: Int, kg: Double?) -> String {
    let reps = Plural.count(reps, "rep", "reps")
    guard let kg else { return "Set \(position) saved: \(reps)." }
    return "Set \(position) saved: \(reps) at \(kilos(kg))."
  }

  /// Core drops a set with no full reps when it ends (workout.py `_close_set`).
  static func setNotSaved(position: Int) -> String {
    "Set \(position) had no full reps, so it wasn't saved."
  }

  /// "Farmer's walk, set 2 started."
  static func setStarted(_ name: String, position: Int) -> String {
    "\(name), set \(position) started."
  }

  static func setAlreadyRunning(position: Int) -> String {
    "Set \(position) is already running."
  }

  /// A manual set as core saved it at End: "Set 2 saved: 40 metres at 60 kilos.", "Set 1 saved: 45 seconds.",
  /// "Set 3 saved: 8 reps with 10 kilos added." (a bodyweight exercise's weight is added weight).
  static func manualSetSaved(position: Int, measure: Measure, set: SetView, bodyweight: Bool) -> String {
    let number: String
    switch measure {
    case .reps: number = Plural.count(set.reps, "rep", "reps")
    case .distance:
      let metres = set.distanceM ?? 0
      number = "\(Kilos.text(metres)) \(metres == 1 ? "metre" : "metres")"
    case .time: number = Plural.count(Int((set.durationS ?? 0).rounded()), "second", "seconds")
    }
    guard let kg = set.weightKg, !(bodyweight && kg == 0) else { return "Set \(position) saved: \(number)." }
    return bodyweight ? "Set \(position) saved: \(number) with \(kilos(kg)) added."
      : "Set \(position) saved: \(number) at \(kilos(kg))."
  }

  static func weightSet(kg: Double, position: Int?) -> String {
    guard let position else { return "\(kilos(kg))." }
    return "\(kilos(kg)) for set \(position)."
  }

  static func workoutDone(exercises: Int, sets: Int, minutes: Int) -> String {
    "Workout done: \(Plural.count(exercises, "exercise", "exercises")), \(Plural.count(sets, "set", "sets")), "
      + "\(Plural.count(minutes, "minute", "minutes"))."
  }

  static func workoutDone(minutes: Int) -> String {
    "Workout done after \(Plural.count(minutes, "minute", "minutes"))."
  }

  /// The error table: what to say for a failed call.
  static func failure(_ error: Error) -> String {
    guard let error = error as? CoreError else { return didntWork }
    switch error {
    case .unreachable: return unreachable
    case .unauthorized: return notConnected
    case .unavailable: return serverProblem
    case let .conflict(detail): return sentence(fromDetail: detail) ?? didntWork
    case let .rejected(_, detail): return detail.flatMap(sentence(fromDetail:)) ?? didntWork
    case .malformed: return didntWork
    }
  }

  /// Core's detail as a sentence: capitalised, ending in a full stop. nil when empty or too long to speak.
  static func sentence(fromDetail detail: String) -> String? {
    let text = detail.trimmingCharacters(in: .whitespacesAndNewlines)
    guard let last = text.last, text.count <= maxDetailLength else { return nil }
    let capitalised = text.prefix(1).uppercased() + text.dropFirst()
    return ".!?".contains(last) ? capitalised : capitalised + "."
  }
}
