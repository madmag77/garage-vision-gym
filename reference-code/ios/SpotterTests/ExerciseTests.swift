import AppIntents
import XCTest

/// The app's exercises are core's: the slugs in vision's exercises.yaml, the single source of the catalogue, with
/// each one's category, measure, sides and whether vision counts it.
final class ExerciseTests: XCTestCase {
  /// ios/SpotterTests/ExerciseTests.swift → vision/src/gymvision/exercises.yaml in the same checkout.
  static let catalogue = URL(fileURLWithPath: #filePath)
    .deletingLastPathComponent()
    .deletingLastPathComponent()
    .deletingLastPathComponent()
    .appendingPathComponent("vision/src/gymvision/exercises.yaml")

  struct Entry: Equatable {
    var category: String?
    var measure: String?
    var sides: String?
    var counted = false
  }

  /// The entries under `exercises:`: keys indented by exactly two spaces, either a block (its own keys indented by
  /// four) or one line in braces (`farmers_walk: {name: "Farmer's walk", category: dumbbell, measure: distance}`).
  static func entries(inYAML text: String) -> [String: Entry] {
    var out: [String: Entry] = [:]
    var inside = false
    var current: String?
    for line in text.components(separatedBy: "\n") {
      if line.hasPrefix("exercises:") { inside = true; continue }
      guard inside else { continue }
      if let first = line.first, first != " ", first != "#" { break }
      let code = line.range(of: " #").map { String(line[..<$0.lowerBound]) } ?? line
      let trimmed = code.trimmingCharacters(in: .whitespaces)
      guard !trimmed.isEmpty, !trimmed.hasPrefix("#"), let colon = trimmed.firstIndex(of: ":") else { continue }
      let key = String(trimmed[..<colon])
      let value = trimmed[trimmed.index(after: colon)...].trimmingCharacters(in: .whitespaces)
      let indent = code.prefix(while: { $0 == " " }).count
      if indent == 2 {
        current = key
        out[key] = value.hasPrefix("{") ? flow(value) : Entry()
      } else if indent == 4, let slug = current {
        switch key {
        case "category": out[slug]?.category = value
        case "measure": out[slug]?.measure = value
        case "sides": out[slug]?.sides = value
        case "counter": out[slug]?.counted = true
        default: break
        }
      }
    }
    return out
  }

  /// `{name: "Farmer's walk", category: dumbbell, measure: distance}`: the keys this test reads.
  private static func flow(_ text: String) -> Entry {
    var entry = Entry(counted: text.contains("counter:"))
    let body = text.trimmingCharacters(in: CharacterSet(charactersIn: "{}"))
    for pair in body.components(separatedBy: ",") {
      let parts = pair.components(separatedBy: ":")
      guard parts.count == 2 else { continue }
      let key = parts[0].trimmingCharacters(in: .whitespaces)
      let value = parts[1].trimmingCharacters(in: CharacterSet.whitespaces.union(CharacterSet(charactersIn: "\"")))
      switch key {
      case "category": entry.category = value
      case "measure": entry.measure = value
      case "sides": entry.sides = value
      default: break
      }
    }
    return entry
  }

  func testTheEnumHasExactlyCoresExercisesWithTheirFacts() throws {
    let yaml = try String(contentsOf: Self.catalogue, encoding: .utf8)
    let entries = Self.entries(inYAML: yaml)
    XCTAssertEqual(entries.count, 13, "parsed \(entries.keys.sorted()) from \(Self.catalogue.path)")
    XCTAssertEqual(Set(Exercise.allCases.map(\.rawValue)), Set(entries.keys))
    for exercise in Exercise.allCases {
      let entry = try XCTUnwrap(entries[exercise.rawValue], exercise.rawValue)
      XCTAssertEqual(exercise.category, entry.category, exercise.rawValue)
      XCTAssertEqual(exercise.measure.rawValue, entry.measure ?? "reps", exercise.rawValue)
      XCTAssertEqual(exercise.perSide, entry.sides == "each", exercise.rawValue)
      XCTAssertEqual(exercise.manual, !entry.counted, exercise.rawValue)
    }
  }

  func testTheParserReadsBlocksAndOneLineEntries() {
    let yaml = """
    defaults:
      min_conf: 0.3
    exercises:
      squat:
        name: Squat
        category: barbell  # a comment
        counter: {rest_threshold: 155}
        checks:
          depth: {measure: {of: knee_angle}}
      # a comment
      curl:
        category: dumbbell
        sides: each
        counter: {rest_threshold: 140}
      side_plank: {name: Side plank, category: bodyweight, measure: time}  # one set per side
    other:
      ignored:
    """
    XCTAssertEqual(Self.entries(inYAML: yaml), [
      "squat": Entry(category: "barbell", measure: nil, sides: nil, counted: true),
      "curl": Entry(category: "dumbbell", measure: nil, sides: "each", counted: true),
      "side_plank": Entry(category: "bodyweight", measure: "time", sides: nil, counted: false),
    ])
  }

  func testSpokenNames() {
    XCTAssertEqual(Exercise.squat.spokenName, "Squats")
    XCTAssertEqual(Exercise.romanianDeadlift.spokenName, "Romanian deadlifts")
    XCTAssertEqual(Exercise.benchPress.spokenName, "Bench press")
    XCTAssertEqual(Exercise.curl.spokenName, "Curls")
    XCTAssertEqual(Exercise.chestFly.spokenName, "Chest flys")
    XCTAssertEqual(Exercise.farmersWalk.spokenName, "Farmer's walk")
  }

  /// Every exercise picker names a manual exercise's measure (spec 2026-12-08 §1).
  func testPickersNameAManualExercisesMeasure() {
    XCTAssertEqual(Exercise.farmersWalk.pickerName, "Farmer's walk · m")
    XCTAssertEqual(Exercise.sidePlank.pickerName, "Side plank · s")
    XCTAssertEqual(Exercise.pullup.pickerName, "Pull-ups · reps")
    XCTAssertEqual(Exercise.squat.pickerName, "Squats")
  }

  /// What Siri hears (ExerciseAppEnum.swift, literals read at build time) must not drift from `spokenName`.
  func testEveryExerciseHasASiriNameEqualToItsSpokenName() {
    let reps = Exercise.caseDisplayRepresentations
    XCTAssertEqual(reps.count, Exercise.allCases.count)
    for exercise in Exercise.allCases {
      guard let rep = reps[exercise] else { return XCTFail("no display representation for \(exercise)") }
      XCTAssertEqual(String(localized: rep.title), exercise.spokenName)
    }
  }
}
