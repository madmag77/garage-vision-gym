import ComposableArchitecture
import Foundation

enum HealthWorkoutError: Error, Equatable, Sendable {
  /// Access to save workouts is off.
  case denied
  /// The platform refused or failed; the text is for the log.
  case failed(String)
  /// `finish` with no workout running.
  case notRunning
}

/// A heart-rate reading from the running health workout: beats per minute at `at` (the Watch's clock).
struct HeartRate: Equatable, Sendable {
  var bpm: Int
  var at: Date
}

/// The health platform's workout on the Watch: at most one at a time. `WatchFeature` knows only this interface; Apple
/// Health is its one implementation (`AppleHealthWorkouts.swift`), and a port to another platform replaces that file.
/// It never depends on the network (spec 2026-12-03 §3).
@DependencyClient
struct HealthWorkoutClient: Sendable {
  /// Asks for access the first time, then starts a strength workout dated `at`. A start while one is running does
  /// nothing (the reducer never starts two at once).
  var start: @Sendable (_ at: Date) async throws -> Void
  /// Ends the running workout at `at` and saves it, tagged with the server session's id when there is one. Returns
  /// the saved workout's reference for core.
  var finish: @Sendable (_ at: Date, _ sessionId: String?) async throws -> HealthWorkoutRef
  /// The whole heart-rate series of a workout `finish` saved, oldest first.
  var savedHeartRates: @Sendable (_ workout: HealthWorkoutRef) async throws -> [HeartRate]
  /// The running workout's heart-rate readings as the platform collects them (on Apple Watch about one every 5 s);
  /// nothing while no workout runs. Never finishes: the reducer listens from launch.
  var heartRates: @Sendable () -> AsyncStream<HeartRate> = { AsyncStream { $0.finish() } }
}

extension HealthWorkoutClient: TestDependencyKey {
  static let testValue = HealthWorkoutClient()
}

extension DependencyValues {
  var healthWorkouts: HealthWorkoutClient {
    get { self[HealthWorkoutClient.self] }
    set { self[HealthWorkoutClient.self] = newValue }
  }
}
