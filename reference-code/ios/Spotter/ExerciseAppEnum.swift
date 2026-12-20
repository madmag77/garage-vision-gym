import AppIntents

/// What Siri hears for each exercise (spec §2's table). App Intents reads these at build time, so they must stay
/// literals; each title is `Exercise.spokenName`.
extension Exercise: AppEnum {
  static let typeDisplayRepresentation: TypeDisplayRepresentation = "Exercise"

  static let caseDisplayRepresentations: [Exercise: DisplayRepresentation] = [
    .squat: DisplayRepresentation(title: "Squats", synonyms: ["squat"]),
    .deadlift: DisplayRepresentation(title: "Deadlifts", synonyms: ["deadlift"]),
    .romanianDeadlift: DisplayRepresentation(title: "Romanian deadlifts", synonyms: ["RDL", "RDLs"]),
    .benchPress: DisplayRepresentation(title: "Bench press", synonyms: ["bench"]),
    .overheadPress: DisplayRepresentation(title: "Overhead press", synonyms: ["OHP", "shoulder press"]),
    .dumbbellRow: DisplayRepresentation(title: "Dumbbell rows", synonyms: ["rows"]),
    .chestFly: DisplayRepresentation(title: "Chest flys", synonyms: ["chest fly", "flys", "flyes"]),
    .curl: DisplayRepresentation(title: "Curls", synonyms: ["bicep curls"]),
    .farmersWalk: DisplayRepresentation(title: "Farmer's walk", synonyms: ["farmer's carry", "farmers walk"]),
    .deadBug: DisplayRepresentation(title: "Dead bugs", synonyms: ["dead bug"]),
    .dragonFlag: DisplayRepresentation(title: "Dragon flags", synonyms: ["dragon flag"]),
    .sidePlank: DisplayRepresentation(title: "Side plank", synonyms: ["side planks"]),
    .pullup: DisplayRepresentation(title: "Pull-ups", synonyms: ["pull-up", "pullups"]),
  ]
}
